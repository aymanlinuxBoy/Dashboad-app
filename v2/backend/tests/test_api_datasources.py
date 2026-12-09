"""Tests for data sources added in the UI and the read-only PromQL proxy. No real Prometheus needed.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api import datasources as ds  # noqa: E402
from api.app import create_app  # noqa: E402
from api.cache import TTLCache  # noqa: E402
from api.datasources import DataSourceError, DataSourceStore, PromQL  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'
GOOD_BODY = {
    'status': 'success',
    'data': {'resultType': 'matrix', 'result': [
        {'metric': {'instance': 'node-a'}, 'values': [[1700000000, '0.5'], [1700000060, '0.6']]},
        {'metric': {'instance': 'node-b'}, 'values': [[1700000000, '1']]},
    ]},
}


def quiet_store(path=None, probe=None):
    """A store whose readiness check always passes, so tests make no network calls."""
    return DataSourceStore(path, probe=probe or (lambda url: None))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Stands in for urllib: records each request and returns a canned body or raises."""

    def __init__(self, body=None, error=None):
        self.body = GOOD_BODY if body is None else body
        self.error = error
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        if self.error is not None:
            raise self.error
        return FakeResponse(json.dumps(self.body).encode('utf-8'))


def make_state(opener=None, path=None):
    down = SimpleNamespace()
    store = quiet_store(path)
    state = State(api=None, projects=None, kube=down,
                  kube_views={'downstream': down, 'upstream': down},
                  dash_config=None,
                  loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=None, insights=None, allowed_hosts={HOST},
                  datasources=store,
                  promql=PromQL(store, cache=TTLCache(max_entries=16), opener=opener or FakeOpener()))
    return state


class Validation(unittest.TestCase):
    def test_accepts_http_and_https_and_strips_trailing_slash(self):
        self.assertEqual(ds.validate_url(' https://thanos.monitoring.svc:10902/ '), 'https://thanos.monitoring.svc:10902')

    def test_rejects_other_schemes_and_missing_host(self):
        for bad in ['file:///etc/passwd', 'ftp://x', 'thanos:9090', 'http://', '']:
            with self.subTest(bad=bad), self.assertRaises(DataSourceError):
                ds.validate_url(bad)

    def test_rejects_credentials_query_and_fragment(self):
        for bad in ['http://user:pw@host:9090', 'http://host:9090?x=1', 'http://host:9090#frag']:
            with self.subTest(bad=bad), self.assertRaises(DataSourceError):
                ds.validate_url(bad)

    def test_name_length(self):
        self.assertEqual(ds.validate_name('  Thanos  '), 'Thanos')
        with self.assertRaises(DataSourceError):
            ds.validate_name('   ')
        with self.assertRaises(DataSourceError):
            ds.validate_name('x' * (ds.NAME_MAX + 1))

    def test_redirects_are_refused(self):
        with self.assertRaises(DataSourceError):
            ds._NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'http://169.254.169.254/')


class AllowList(unittest.TestCase):
    def test_in_cluster_monitoring_addresses_are_accepted(self):
        for good in ['http://kube-prometheus-stack-prometheus.monitoring.svc:9090',
                     'https://thanos.monitoring.svc.cluster.local:10902']:
            with self.subTest(good=good):
                self.assertEqual(ds.validate_url(good), good)

    def test_other_hosts_are_refused(self):
        for bad in ['http://169.254.169.254/latest/meta-data/',  # cloud metadata
                    'http://10.0.0.5:9090', 'http://127.0.0.1:9090', 'http://localhost:9090',
                    'http://thanos:9090', 'https://example.com',
                    'http://secret.kube-system.svc:8080',  # other namespace
                    'http://evil-monitoring.svc:9090',      # no dot before 'monitoring'
                    'http://kube-prometheus-stack-prometheus.monitoring.svc.evil.com:9090']:
            with self.subTest(bad=bad), self.assertRaises(DataSourceError):
                ds.validate_url(bad)

    def test_malformed_port_is_refused(self):
        with self.assertRaises(DataSourceError):
            ds.validate_url('http://thanos.monitoring.svc:99999')

    def test_suffixes_can_be_changed_for_another_namespace(self):
        original = ds.ALLOWED_SUFFIXES
        try:
            ds.ALLOWED_SUFFIXES = ('.logging.svc',)
            self.assertEqual(ds.validate_url('http://loki.logging.svc:3100'), 'http://loki.logging.svc:3100')
            with self.assertRaises(DataSourceError):
                ds.validate_url('http://thanos.monitoring.svc:9090')
        finally:
            ds.ALLOWED_SUFFIXES = original


class Probe(unittest.TestCase):
    def test_source_must_answer_its_readiness_check_before_it_is_saved(self):
        calls = []

        def probe(url):
            calls.append(url)
            raise DataSourceError('The data source did not answer.')

        store = DataSourceStore(probe=probe)
        with self.assertRaises(DataSourceError):
            store.add('Thanos', 'http://thanos.monitoring.svc:9090')
        self.assertEqual(calls, ['http://thanos.monitoring.svc:9090'])
        self.assertEqual(store.list(), [])

    def test_probe_is_called_with_the_base_url_and_saved_on_success(self):
        calls = []
        store = DataSourceStore(probe=lambda url: calls.append(url))
        store.add('Thanos', 'http://thanos.monitoring.svc:9090/')
        self.assertEqual(calls, ['http://thanos.monitoring.svc:9090'])
        self.assertEqual(len(store.list()), 1)


class Store(unittest.TestCase):
    def test_add_list_remove(self):
        store = quiet_store()
        item = store.add('Thanos', 'http://thanos.monitoring.svc:9090')
        self.assertTrue(item['id'].startswith('ds-'))
        self.assertEqual([i['name'] for i in store.list()], ['Thanos'])
        self.assertTrue(store.remove(item['id']))
        self.assertEqual(store.list(), [])
        self.assertFalse(store.remove(item['id']))

    def test_duplicate_url_is_rejected(self):
        store = quiet_store()
        store.add('A', 'http://thanos.monitoring.svc:9090')
        with self.assertRaises(DataSourceError):
            store.add('B', 'http://thanos.monitoring.svc:9090/')

    def test_limit_on_sources(self):
        store = quiet_store()
        for n in range(ds.SOURCE_LIMIT):
            store.add('S%d' % n, 'http://host%d.monitoring.svc:9090' % n)
        with self.assertRaises(DataSourceError):
            store.add('one more', 'http://extra.monitoring.svc:9090')

    def test_saved_to_file_and_loaded_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sources.json'
            quiet_store(path).add('Thanos', 'http://thanos.monitoring.svc:9090')
            reloaded = quiet_store(path).list()
            self.assertEqual([(i['name'], i['url']) for i in reloaded], [('Thanos', 'http://thanos.monitoring.svc:9090')])

    def test_bad_entries_in_file_are_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sources.json'
            path.write_text(json.dumps([
                {'id': 'ds-00000001', 'name': 'ok', 'url': 'http://ok.monitoring.svc:9090'},
                {'id': 'bad-id', 'name': 'x', 'url': 'http://x:9090'},
                {'id': 'ds-00000002', 'name': 'ftp', 'url': 'ftp://x'},
            ]), encoding='utf-8')
            self.assertEqual([i['name'] for i in quiet_store(path).list()], ['ok'])


class Api(unittest.TestCase):
    def setUp(self):
        self.opener = FakeOpener()
        self.state = make_state(self.opener)
        self.client = TestClient(create_app(self.state))

    def call(self, method, path, **kwargs):
        return self.client.request(method, path, headers={'Host': HOST}, **kwargs)

    def test_add_list_and_remove_over_http(self):
        created = self.call('POST', '/api/datasources', json={'name': 'Thanos', 'url': 'http://thanos.monitoring.svc:9090'})
        self.assertEqual(created.status_code, 201)
        source_id = created.json()['id']
        listed = self.call('GET', '/api/datasources').json()['sources']
        self.assertEqual([s['id'] for s in listed], [source_id])
        self.assertEqual(self.call('DELETE', '/api/datasources/' + source_id).status_code, 200)
        self.assertEqual(self.call('DELETE', '/api/datasources/' + source_id).status_code, 404)

    def test_invalid_source_gives_400_with_message(self):
        response = self.call('POST', '/api/datasources', json={'name': 'x', 'url': 'file:///etc/passwd'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('http', response.json()['error'])

    def test_bad_id_on_delete_is_rejected(self):
        self.assertEqual(self.call('DELETE', '/api/datasources/not-an-id').status_code, 400)

    def test_wrong_host_is_forbidden(self):
        response = self.client.get('/api/datasources', headers={'Host': 'evil.example'})
        self.assertEqual(response.status_code, 403)

    def test_query_returns_series_and_is_cached(self):
        source = self.state.datasources.add('Thanos', 'http://thanos.monitoring.svc:9090')
        body = {'datasource': source['id'], 'expr': 'up', 'minutes': 60, 'step': 60}
        first = self.call('POST', '/api/query', json=body)
        second = self.call('POST', '/api/query', json=body)
        self.assertEqual(first.status_code, 200)
        data = first.json()
        self.assertEqual(data['source'], 'Thanos')
        self.assertEqual(len(data['series']), 2)
        self.assertEqual(data['series'][0]['labels'], {'instance': 'node-a'})
        self.assertEqual(data['series'][0]['points'], [[1700000000, 0.5], [1700000060, 0.6]])
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(self.opener.urls), 1)  # second answer came from the cache
        self.assertIn('/api/v1/query_range?', self.opener.urls[0])
        self.assertTrue(self.opener.urls[0].startswith('http://thanos.monitoring.svc:9090/'))

    def test_unknown_source_is_400(self):
        response = self.call('POST', '/api/query', json={'datasource': 'ds-00000000', 'expr': 'up'})
        self.assertEqual(response.status_code, 400)

    def test_limits_are_enforced(self):
        source = self.state.datasources.add('Thanos', 'http://thanos.monitoring.svc:9090')
        too_long = {'datasource': source['id'], 'expr': 'x' * (ds.EXPR_MAX + 1)}
        self.assertEqual(self.call('POST', '/api/query', json=too_long).status_code, 400)
        too_far = {'datasource': source['id'], 'expr': 'up', 'minutes': ds.MAX_MINUTES + 1}
        self.assertEqual(self.call('POST', '/api/query', json=too_far).status_code, 400)
        empty = {'datasource': source['id'], 'expr': '   '}
        self.assertEqual(self.call('POST', '/api/query', json=empty).status_code, 400)


class Proxy(unittest.TestCase):
    def proxy(self, opener, minutes=60, step=60):
        store = quiet_store()
        source = store.add('Thanos', 'http://thanos.monitoring.svc:9090')
        return PromQL(store, cache=TTLCache(max_entries=4), opener=opener).query_range(
            source['id'], 'up', minutes, step), opener

    def test_step_is_raised_to_keep_points_under_the_cap(self):
        result, opener = self.proxy(FakeOpener(), minutes=7 * 24 * 60, step=15)
        self.assertGreaterEqual(result['step'], 7 * 24 * 60 * 60 // ds.MAX_POINTS)
        self.assertIn('step=%d' % result['step'], opener.urls[0])

    def test_error_status_from_source_is_reported(self):
        with self.assertRaises(DataSourceError) as caught:
            self.proxy(FakeOpener(body={'status': 'error', 'error': 'parse error'}))
        self.assertEqual(str(caught.exception), 'parse error')

    def test_http_error_is_reported_with_status(self):
        error = urllib.error.HTTPError('http://thanos.monitoring.svc:9090', 503, 'down', {}, None)
        with self.assertRaises(DataSourceError) as caught:
            self.proxy(FakeOpener(error=error))
        self.assertIn('503', str(caught.exception))

    def test_unreachable_source_is_reported(self):
        with self.assertRaises(DataSourceError) as caught:
            self.proxy(FakeOpener(error=urllib.error.URLError('refused')))
        self.assertIn('did not answer', str(caught.exception))

    def test_redirect_error_is_not_masked(self):
        with self.assertRaises(DataSourceError) as caught:
            self.proxy(FakeOpener(error=DataSourceError('The data source redirected the request.')))
        self.assertIn('redirected', str(caught.exception))

    def test_nan_samples_are_dropped_so_the_json_is_valid(self):
        body = {'status': 'success', 'data': {'result': [
            {'metric': {}, 'values': [[1, 'NaN'], [2, '3.5'], [3, '+Inf']]}]}}
        result, _ = self.proxy(FakeOpener(body=body))
        self.assertEqual(result['series'][0]['points'], [[2, 3.5]])
        json.dumps(result, allow_nan=False)  # raises if any NaN or Infinity is left

    def test_extra_series_are_truncated(self):
        many = {'status': 'success', 'data': {'result': [
            {'metric': {'i': str(n)}, 'values': [[1, '1']]} for n in range(ds.MAX_SERIES + 5)]}}
        result, _ = self.proxy(FakeOpener(body=many))
        self.assertEqual(len(result['series']), ds.MAX_SERIES)
        self.assertTrue(result['truncated'])


if __name__ == '__main__':
    unittest.main()
