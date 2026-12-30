"""Regression checks for the v2 monitoring queries."""
import os
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from api.app import create_app
from api.datasources import PromQL, DataSourceError
from dashboard_core.kube_types import qty
from dashboard_core.runai import Runai as BaseRunai
from api.runai_metrics import Runai
from tests.test_api_datasources import HOST, make_state


class Monitoring(unittest.TestCase):
    def test_workload_outage_does_not_suggest_rotating_credentials(self):
        state = make_state()
        state.api = Mock()
        client = TestClient(create_app(state), headers={'host': HOST})
        for code in (401, 403, 429, 500, 503):
            with self.subTest(code=code):
                state.api.workloads.side_effect = HTTPError('https://runai.invalid', code, 'error', {}, None)
                response = client.get('/api/workloads')
                self.assertEqual(response.status_code, 502)
                message = response.json()['error']
                self.assertIn(f'HTTP {code}', message)
                self.assertEqual('credentials' in message, code in (401, 403))

    def test_overview_skips_project_history_and_shares_cluster_telemetry(self):
        api = Runai('client', 'secret')
        api._paged = Mock(return_value=[{'id': 1, 'name': 'training'}, {'id': 2, 'name': 'other'}])
        api._get = Mock(return_value={'measurements': []})
        base = {'sections': {'nodes': {'TOTAL_GPUS': 4}, 'projectQuota': {}}, 'errors': {}, 'window': {}}
        state = make_state()
        state.api, state.projects = api, {'training'}
        client = TestClient(create_app(state), headers={'host': HOST})
        with patch.object(BaseRunai, '_metrics_now', return_value=base) as collect:
            overview = client.get('/api/metrics?scope=cluster').json()
            self.assertEqual(overview['sections']['nodes']['TOTAL_GPUS'], 4)
            api._get.assert_not_called()
            full = client.get('/api/metrics').json()
            self.assertEqual(list(full['sections']['projectQuota']), ['training'])
            api._get.assert_called_once()
            collect.assert_called_once_with(set())
            self.assertEqual(client.get('/api/metrics?scope=cluster').json(), overview)
            self.assertEqual(client.get('/api/metrics?scope=unknown').status_code, 400)

    def test_microcores(self):
        self.assertAlmostEqual(qty('1198125u'), 1.198125)
        self.assertAlmostEqual(qty('2m'), .002)

    def test_cluster_promql_uses_configured_client_and_preserves_zero(self):
        kube = Mock()
        kube._prom_range.return_value = [{'metric': {}, 'values': [[1, '0'], [2, 'NaN']]}]
        prom = PromQL(make_state().datasources, clusters={'cluster-downstream': kube})
        result = prom.query_range('cluster-downstream', 'up', 60, 1)
        self.assertEqual(result['series'][0]['points'], [[1, 0.0]])
        self.assertEqual(kube._prom_range.call_args.args[-1], 15)
        with self.assertRaises(DataSourceError):
            prom.query_range('cluster-unknown', 'up', 60, 15)

    @patch.dict(os.environ, {}, clear=True)
    @patch('api.alertmanager.urlopen', side_effect=URLError('DNS'))
    def test_default_alertmanager_proxy(self, _):
        state = make_state()
        state.kube._raw_text = Mock(return_value='[]')
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            self.assertEqual(client.get('/api/alerts').json(), {'alerts': []})
        state.kube._raw_text.assert_called_once_with(
            '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-alertmanager:9093/proxy/api/v2/alerts')

    @patch.dict(os.environ, {'ALERTMANAGER_URL': 'http://configured.invalid'})
    @patch('api.alertmanager.urlopen', side_effect=URLError('DNS'))
    def test_explicit_alertmanager_never_switches_to_another_service(self, _):
        state = make_state()
        state.kube._raw_text = Mock()
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            self.assertEqual(client.get('/api/alerts').status_code, 502)
        state.kube._raw_text.assert_not_called()

    def test_project_queries_and_partial_data(self):
        kube = Mock()
        kube._run.return_value = {'items': [{
            'metadata': {'labels': {'runai/project-id': '2'}},
            'spec': {'queues': [{'resources': {'gpu': {'deserved': 0}}}]},
            'status': {'quotaStatus': {'requested': {'nvidia.com/gpu': '1'}}},
        }]}
        api = Runai('client', 'secret', kube=kube)
        api._paged = Mock(return_value=[{'id': i, 'name': str(i)} for i in range(1, 5)])

        def get(path):
            self.assertEqual(parse_qs(urlsplit(path).query)['metricType'], ['GPU_QUOTA', 'GPU_ALLOCATION'])
            if '/1/' in path:
                raise HTTPError(path, 403, 'denied', {}, None)
            if '/2/' in path:
                return {'measurements': []}
            return {'measurements': [{'type': k, 'values': [{'value': '0'}]}
                                     for k in ('GPU_QUOTA', 'GPU_ALLOCATION')]}

        api._get = Mock(side_effect=get)
        base = {'sections': {'projectQuota': {}}, 'window': {}, 'errors': {}}
        with patch.object(BaseRunai, '_metrics_now', return_value=base):
            result = api._metrics_now({'1', '2', '3'})
        rows = result['sections']['projectQuota']
        self.assertEqual(api._get.call_count, 3)
        self.assertNotIn('4', rows)
        self.assertIn('403', rows['1']['error'])
        self.assertEqual(rows['2']['current'], {'GPU_QUOTA': 0})
        self.assertEqual(rows['3']['GPU_ALLOCATION'][0]['v'], 0)
        self.assertIn('projectHistory', result['errors'])
        self.assertIn('projectQuota', result['errors'])
