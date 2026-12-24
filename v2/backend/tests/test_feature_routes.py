"""Exercise router registration, app-local state and alert boundaries without live services."""
import json
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api.alert_rules import RuleError
from api.app import create_app
from tests.test_api_auth import make_client
from tests.test_api_datasources import HOST, make_state


class RouterBoundaries(unittest.TestCase):
    def test_only_login_and_session_are_public(self):
        with make_client() as client:
            paths = client.app.openapi()['paths']
            for path, operations in paths.items():
                if not path.startswith('/api/') or path in ('/api/login', '/api/session'):
                    continue
                for method in operations:
                    with self.subTest(path=path, method=method):
                        response = client.request(method, path, headers={'host': HOST})
                        self.assertEqual(response.status_code, 401)
                        self.assertEqual(response.json(), {'error': 'Sign in required.'})
                        self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_alerts_cache_belongs_to_one_application(self):
        with patch('api.routes.alerts.fetch_alerts') as fetch:
            for name in ('first', 'second'):
                state = make_state()
                fetch.return_value = {'alerts': [{'name': name}]}
                with TestClient(create_app(state), headers={'host': HOST}) as client:
                    for _ in range(2):
                        self.assertEqual(client.get('/api/alerts').json(), fetch.return_value)
            self.assertEqual(fetch.call_count, 2)


class RuleEndpoints(unittest.TestCase):
    def setUp(self):
        state = make_state()
        self.kube = state.kube
        self.kube.kubectl = 'kubectl'
        self.kube.context = 'test'
        self.kube._raw_text = Mock()
        self.writer = self.enterContext(patch('api.alert_rules.RuleWriter')).return_value
        self.client = self.enterContext(TestClient(create_app(state), headers={'host': HOST}))

    def test_rule_list_keeps_rows_when_prometheus_is_unavailable(self):
        self.writer.list.return_value = [{'alert': 'NodeCpu'}]
        self.kube._raw_text.side_effect = OSError()
        response = self.client.get('/api/alert-rules')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['rules'][0]['alert'], 'NodeCpu')
        self.assertEqual(response.json()['rules'][0]['health'], 'unknown')
        self.assertIn('health', response.json()['errors'])

    def test_rule_management_preserves_alias_and_errors(self):
        rule = {'alert': 'NodeCpu', 'expr': 'up == 0', 'for': '1m', 'severity': 'warning'}
        self.writer.create.return_value = rule
        response = self.client.post('/api/alert-rules', json=rule)
        self.assertEqual(response.status_code, 201)
        self.writer.create.assert_called_once_with('NodeCpu', 'up == 0', '1m', 'warning', '')
        self.writer.delete.side_effect = RuleError('Unmanaged rule')
        response = self.client.delete('/api/alert-rules/NodeCpu')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'error': 'Unmanaged rule'})

    def test_node_preview_does_not_write_and_matches_create(self):
        metric = {'nodename': 'gpu-1', 'instance': 'node.example:9100'}
        self.kube._raw_text.return_value = json.dumps({'data': {'result': [{'metric': metric}]}})
        body = {'node': 'gpu-1', 'metric': 'cpu', 'threshold': 70, 'for': '2m'}
        preview = self.client.post('/api/node-alerts', json={**body, 'preview': True})
        self.assertEqual(preview.status_code, 200)
        self.writer.create.assert_not_called()
        fields = preview.json()['preview']
        self.assertIn('node.example:9100', fields['expr'])
        result = self.client.post('/api/node-alerts', json=body)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json(), {'created': fields['alert']})
        self.writer.create.assert_called_once_with(fields['alert'], fields['expr'], '2m', 'warning', fields['summary'])
