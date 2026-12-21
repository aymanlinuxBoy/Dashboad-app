import json
import subprocess
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.app import create_app
from api.cache import TTLCache
from dashboard_core.kube_types import KubeError
from dashboard_core.loki import LOKI_SERVICE_PATH
from api.loki import LogInsights, Loki, SMALL_SAMPLE
from tests.test_api_datasources import HOST, make_state


def sample(*messages):
    stream = {'values': []}
    for i, message in enumerate(messages):
        obj = {'message': message, 'kubernetes': {'namespace_name': 'demo', 'pod_name': 'pod-1'}}
        stream['values'].append([str(10**18 - i), json.dumps(obj)])
    result = [stream] if messages else []
    payload = {'status': 'success', 'data': {'resultType': 'streams', 'result': result}}
    return subprocess.CompletedProcess([], 0, json.dumps(payload).encode(), b'')


class LogQueries(unittest.TestCase):
    def setUp(self):
        self.client = Loki('kubectl', 'upstream', 'downstream', TTLCache(), 20)
        self.run = self.enterContext(patch('api.loki.subprocess.run'))
        self.enterContext(patch('api.loki.time.sleep'))

    def requests(self):
        queries = []
        for call in self.run.call_args_list:
            cmd = call.args[0]
            self.assertEqual(cmd[:3], ['kubectl', '--context', 'upstream'])
            url = urlsplit(cmd[-1])
            self.assertEqual(url.path, LOKI_SERVICE_PATH + '/loki/api/v1/query_range')
            queries.append({k: v[0] for k, v in parse_qs(url.query).items()})
        return queries

    def test_busy_cluster_uses_newest_minute_before_text_filtering(self):
        self.run.return_value = sample('ok', 'ERROR here')
        data = self.client.query(None, 'error', limit=2, minutes=60, cluster='local')
        self.assertEqual(data['windowMinutes'], 60)
        self.assertEqual([line['message'] for line in data['lines']], ['ERROR here'])
        query, = self.requests()
        self.assertEqual(query['query'], '{cluster="local"}')
        self.assertEqual(query['direction'], 'backward')
        self.assertEqual(int(query['end']) - int(query['start']), 60 * 10**9)
        self.client.query(None, 'ok', limit=2, minutes=60, cluster='local')
        self.assertEqual(self.run.call_count, 1)

    def test_sparse_cluster_refetches_original_window_without_duplicates(self):
        self.run.side_effect = [sample('new'), sample('new', 'old')]
        data = self.client.query(None, minutes=15, limit=2)
        self.assertEqual([line['message'] for line in data['lines']], ['new', 'old'])
        recent, full = self.requests()
        self.assertEqual(recent['end'], full['end'])
        self.assertEqual(int(full['end']) - int(full['start']), 900 * 10**9)

    def test_namespace_and_pod_queries_keep_full_range(self):
        self.run.return_value = sample()
        for pod in (None, 'pod-1'):
            self.assertEqual(self.client.query('demo', minutes=60, pod=pod)['lines'], [])
        namespace, pod = self.requests()
        self.assertEqual(namespace['query'], '{cluster="downstream"} |= "demo"')
        self.assertEqual(pod['query'], '{cluster="downstream"} |= "pod-1"')
        for q in (namespace, pod):
            self.assertEqual(int(q['end']) - int(q['start']), 3600 * 10**9)

    def test_timeout_then_full_result(self):
        self.run.side_effect = [
            subprocess.TimeoutExpired([], 10),
            sample('recovered'),
        ]
        self.assertEqual(self.client.query(None, minutes=5)['lines'][0]['message'], 'recovered')
        queries = self.requests()
        self.assertEqual(len({q['end'] for q in queries}), 1)
        self.assertEqual(int(queries[-1]['end']) - int(queries[-1]['start']), 300 * 10**9)
        self.assertLess(sum(c.kwargs['timeout'] for c in self.run.call_args_list), 50)

    def test_sparse_sample_cannot_hide_an_outage(self):
        self.run.side_effect = [sample('one line'), subprocess.TimeoutExpired([], 15), sample('later', 'ok')]
        with self.assertRaisesRegex(KubeError, 'timed out'):
            self.client.query(None, minutes=5, limit=2)
        self.assertEqual(len(self.client.sample_cache), 0)
        self.assertEqual(self.client.query(None, minutes=5, limit=2)['lines'][0]['message'], 'later')

    def test_permissions_and_rate_limits_are_not_retried_or_leaked(self):
        for message in (b'Forbidden', b'Unauthorized', b'(BadRequest)', b'(TooManyRequests)'):
            with self.subTest(message=message):
                self.run.reset_mock()
                self.run.return_value = subprocess.CompletedProcess([], 1, b'', message + b' PRIVATE')
                with self.assertRaises(KubeError) as err:
                    self.client.query(None)
                self.assertNotIn('PRIVATE', str(err.exception))
                self.assertEqual(self.run.call_count, 1)

    def test_truncated_response_is_not_treated_as_empty(self):
        self.run.side_effect = [subprocess.CompletedProcess([], 0, b'{"status":', b''), sample('valid')]
        self.assertEqual(self.client.query('demo')['lines'][0]['message'], 'valid')

    def api(self):
        state = make_state()
        state.loki = self.client
        state.insights = LogInsights(self.client, SimpleNamespace(enabled=False))
        return self.enterContext(TestClient(create_app(state), headers={'Host': HOST}))

    def test_partial_sample_preserves_scope_and_never_poison_full_cache(self):
        api = self.api()
        url = '/api/logs?cluster=upstream&namespace=demo&pod=pod-1&exact=1&minutes=15&limit=300&q=error'
        self.run.side_effect = [subprocess.TimeoutExpired([], 9),
                                subprocess.CompletedProcess([], 1, b'', b'connection reset by peer'),
                                sample('error partial', 'other'), sample('error full')]
        partial = api.get(url).json()
        self.assertIn(str(SMALL_SAMPLE), partial['warning'])
        self.assertEqual([r['message'] for r in partial['lines']], ['error partial'])
        full = api.get(url).json()
        self.assertNotIn('warning', full)
        self.assertEqual(full['lines'][0]['message'], 'error full')
        queries = self.requests()
        self.assertEqual([int(q['limit']) for q in queries], [300, 300, SMALL_SAMPLE, 300])
        for q in queries:
            self.assertEqual(q['query'], '{cluster="local"} |= "pod-1"')
            self.assertEqual(int(q['end']) - int(q['start']), 900 * 10**9)

    def test_analysis_recovers_after_small_sample(self):
        api = self.api()
        url = '/api/log-insights?namespace=demo&exact=1&limit=500'
        self.run.side_effect = [subprocess.TimeoutExpired([], 9), subprocess.TimeoutExpired([], 15),
                                sample('ERROR'), sample('ERROR', 'ok')]
        partial = api.get(url).json()
        self.assertIn('warning', partial)
        self.assertEqual(partial['sampleLines'], 1)
        full = api.get(url).json()
        self.assertNotIn('warning', full)
        self.assertEqual(full['sampleLines'], 2)

    def test_total_failure_is_an_error_with_a_bounded_budget(self):
        api = self.api()
        self.run.side_effect = subprocess.TimeoutExpired([], 10)
        response = api.get('/api/logs?namespace=__all__')
        self.assertEqual(response.status_code, 502)
        self.assertIn('timed out', response.json()['error'])
        self.assertEqual(self.run.call_count, 4)
        self.assertLess(sum(c.kwargs['timeout'] for c in self.run.call_args_list), 50)

    def test_forbidden_is_never_retried_with_a_smaller_limit(self):
        api = self.api()
        self.run.return_value = subprocess.CompletedProcess([], 1, b'', b'Forbidden PRIVATE')
        response = api.get('/api/logs?namespace=__all__')
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('PRIVATE', response.text)
        self.assertEqual(self.run.call_count, 1)
