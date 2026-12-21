import json
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import pod_inspection as pi
from api.app import create_app
from dashboard_core.kube_types import KubeError
from api.resources import resource_summary
from tests.test_api_datasources import HOST, make_state


def fixture():
    container = {
        'name': 'web', 'image': 'web:1', 'args': ['sensitive'], 'command': ['sensitive'],
        'env': [{'name': 'EXAMPLE', 'value': 'sensitive'},
                {'name': 'TOKEN', 'valueFrom': {'secretKeyRef': {'name': 'auth', 'key': 'access'}}},
                {'name': 'POD', 'valueFrom': {'fieldRef': {'fieldPath': 'metadata.name'}}}],
        'envFrom': [{'prefix': 'SET_', 'configMapRef': {'name': 'settings'}}],
        'resources': {'requests': {'cpu': '1'}, 'limits': {'memory': '100Mi'}},
        'readinessProbe': {'httpGet': {'port': 8080, 'path': 'sensitive', 'httpHeaders': [{'value': 'sensitive'}]}},
        'livenessProbe': {'exec': {'command': ['sensitive']}},
        'volumeMounts': [{'name': 'state', 'mountPath': '/data'}],
    }
    return {'metadata': {'name': 'web', 'namespace': 'lab', 'uid': 'pod1',
                         'creationTimestamp': '2026-01-01T00:00:00Z', 'annotations': {'example': 'sensitive'},
                         'ownerReferences': [{'kind': 'ReplicaSet', 'uid': 'wrong', 'name': 'other'},
                                             {'kind': 'ReplicaSet', 'uid': 'set1', 'controller': True, 'name': 'app'}]},
            'spec': {'containers': [container], 'initContainers': [dict(container, name='init')],
                     'ephemeralContainers': [dict(container, name='debug')],
                     'volumes': [{'name': 'state', 'persistentVolumeClaim': {'claimName': 'disk'}}]},
            'status': {'phase': 'Running', 'containerStatuses': [{'name': 'web', 'ready': True, 'restartCount': 2,
                       'lastState': {'terminated': {'exitCode': 137, 'reason': 'OOMKilled', 'message': 'sensitive'}}}]}}


class PodInspector(unittest.TestCase):
    def setUp(self):
        self.kube = Mock()
        self.kube._run.return_value = fixture()

    def test_safe_projection_and_ownership(self):
        result = pi.inspect(self.kube, 'lab', 'web', 'pod1', 'details')
        self.assertNotIn('sensitive', json.dumps(result))
        self.assertEqual([c['role'] for c in result['containers']], ['Application', 'Init', 'Ephemeral'])
        web = result['containers'][0]
        self.assertEqual(web['last']['exitCode'], 137)
        self.assertEqual(web['probes'][0]['port'], 8080)
        self.assertEqual(web['resources']['requests'], {'cpu': '1'})
        self.assertEqual(web['environment'][1]['reference'], 'auth')
        self.assertEqual(web['environment'][2]['fieldPath'], 'metadata.name')
        self.assertEqual(web['environment'][3]['name'], 'SET_*')
        self.assertEqual(result['volumes'][0]['reference'], 'disk')
        self.assertEqual(resource_summary('pods', fixture())['controllerUid'], 'set1')
        self.kube._run.assert_called_once()

    def test_pod_identity_and_validation(self):
        for ns, name, section in [('lab', 'pod"}', 'metrics'), ('..', 'web', 'details'), ('lab','web','exec')]:
            with self.assertRaises(ValueError):
                pi.inspect(self.kube, ns, name, '', section)
        self.kube._run.assert_not_called()
        with self.assertRaises(KubeError):
            pi.inspect(self.kube, 'lab', 'web', 'stale', 'metrics')
        self.kube._prom_range.assert_not_called()

    def test_events_scoped_to_uid(self):
        self.kube._run.side_effect = [fixture(), {'items': [{'reason': 'Scheduled', 'series': {'count': 3}}]}]
        data = pi.inspect(self.kube, 'lab', 'web', '', 'events')
        self.assertEqual(data['events'][0]['count'], 3)
        self.assertIn('involvedObject.uid=pod1', self.kube._run.call_args.args[0])

    @patch.object(pi.time, 'time', return_value=1767225900)
    def test_metrics_gaps_and_partial_failure(self, _):
        self.kube._run.side_effect = [fixture(), {'timestamp': '2026-01-01T00:05:00Z', 'containers': [
            {'name': 'web', 'usage': {'cpu': '52000u', 'memory': '65536Ki'}}]}]
        def prom(expr, start, end, step):
            if 'receive' in expr:
                raise KubeError('missing')
            return [{'values': [[start-30,'9'], [start,'NaN'], [end,'0']]}]
        self.kube._prom_range.side_effect = prom
        result = pi.inspect(self.kube, 'lab', 'web', '', 'metrics')
        self.assertEqual(result['usage']['containers']['web'], {'cpu': 52, 'memory': 64})
        self.assertEqual(result['errors'], ['receive'])
        self.assertEqual(result['memory'], [[1767225900, 0]])
        for call in self.kube._prom_range.call_args_list:
            self.assertIn('namespace="lab",pod="web"', call.args[0])
            self.assertGreaterEqual(call.args[1], 1767225600)

    def test_cluster_route(self):
        state = make_state()
        state.kube_views['upstream'] = self.kube
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            url = '/api/pod-inspect?namespace=lab&name=web&cluster='
            self.assertEqual(client.get(url+'upstream').json()['uid'], 'pod1')
            self.assertEqual(client.get(url+'other').status_code, 400)
            self.assertEqual(client.get(url+'upstream&section=other').status_code, 400)
            self.assertEqual(client.get(url+'upstream&uid=wrong').status_code, 502)
