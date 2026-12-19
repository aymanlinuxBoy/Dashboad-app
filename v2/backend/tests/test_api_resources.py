"""Offline checks for read-only Kubernetes resource browsing."""
import json
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient

from api import resources as app
from api.app import create_app
from api.legacy import app_v2
from tests.test_api_datasources import HOST, make_state

DISCOVERY = """pods po v1 true Pod
pods/log v1 true Pod
nodes no v1 false Node
deployments deploy apps/v1 true Deployment
widgets example.org/v1beta1 true Widget
secrets v1 true Secret
configmaps cm v1 true ConfigMap
clusterroles rbac.authorization.k8s.io/v1 false ClusterRole
"""


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.kube = app_v2.Kube('kubectl', 'upstream')
        patcher = patch.object(app.subprocess, 'run')
        self.run = patcher.start()
        self.addCleanup(patcher.stop)
        self.run.return_value = CompletedProcess([], 0, DISCOVERY, '')
        self.catalog = app.resources(self.kube)
        self.run.return_value = CompletedProcess([], 0, '{"items":[],"metadata":{"continue":"abc"}}', '')

    def test_discovery_and_page(self):
        self.assertEqual([t['id'] for t in self.catalog['resources']],
                         ['pods', 'nodes', 'deployments.apps', 'widgets.example.org', 'secrets', 'configmaps',
                          'clusterroles.rbac.authorization.k8s.io'])
        page = app.resources(self.kube, 'widgets.example.org', 'lab', 'a&b')
        self.assertEqual(page['next'], 'abc')
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args.args[0], [
            'kubectl', '--context', 'upstream', '--request-timeout=15s', 'get', '--raw',
            '/apis/example.org/v1beta1/namespaces/lab/widgets?limit=500&continue=a%26b'])
        app.resources(self.kube, 'nodes')
        self.assertEqual(self.run.call_args.args[0][-1], '/api/v1/nodes?limit=500')

    def test_only_discovered_collections_and_valid_scopes(self):
        for resource, ns in [('nodes', 'lab'), ('pods/log', ''), ('--help', ''),
                             ('pods', '../other'), ('pods', 'lab?watch=true')]:
            with self.assertRaises(ValueError):
                app.resources(self.kube, resource, ns)
        self.assertEqual(self.run.call_count, 1)

    def test_partial_discovery(self):
        self.run.return_value = CompletedProcess([], 1, DISCOVERY, 'unavailable group')
        self.assertTrue(app.resources(app_v2.Kube('kubectl', 'other'))['partial'])

    def test_sensitive_fields_omitted(self):
        obj = {'metadata': {'name': 'one', 'annotations': {'raw': 'private'}},
               'data': {'value': 'private'}, 'spec': {'env': 'private'},
               'status': {'conditions': [{'type': 'Ready', 'message': 'private'}]}}
        for resource in ('secrets', 'configmaps', 'widgets.example.org'):
            self.assertNotIn('private', json.dumps(app.resource_summary(resource, obj)))

    def test_pod_and_controller_readiness(self):
        obj = {'metadata': {'name': 'one'}, 'spec': {'containers': [{'name': 'worker'}]},
               'status': {'phase': 'Running', 'containerStatuses': [
                   {'state': {'waiting': {'reason': 'CrashLoopBackOff'}}, 'restartCount': 4}]}}
        row = app.resource_summary('pods', obj)
        self.assertEqual((row['status'], row['ready'], row['details']['Restarts']),
                         ('CrashLoopBackOff', '0/1', 4))
        obj.update(spec={'replicas': 3}, status={'readyReplicas': 2})
        row = app.resource_summary('deployments.apps', obj)
        self.assertEqual((row['status'], row['ready']), ('Not ready', '2/3'))

    def test_fastapi_scope(self):
        state = make_state()
        state.kube_views = {'upstream': self.kube}
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            self.assertEqual(client.get('/api/resources?cluster=unknown').status_code, 400)
            self.assertEqual(client.get('/api/resources?cluster=upstream').json(), self.catalog)
            self.assertEqual(client.get('/api/resources?cluster=upstream&resource=pods').json()['next'], 'abc')

    def manifest(self, resource, kind, namespace='lab', name='app', **fields):
        meta = {'name': name, 'uid': 'one', 'annotations': {'last-applied': 'private'},
                'managedFields': [{'manager': 'private'}]}
        if namespace:
            meta['namespace'] = namespace
        data = dict(apiVersion='v1', kind=kind, metadata=meta, **fields)
        self.run.return_value = CompletedProcess([], 0, json.dumps(data), '')
        result = app.resource_yaml(self.kube, resource, namespace, name, 'one')
        self.assertNotIn('private', result['yaml'])
        return yaml.safe_load(result['yaml'])

    def test_deployment_keeps_references_and_masks_literals(self):
        container = {'name': 'worker', 'image': 'example:v2', 'args': ['private'],
                     'env': [{'name': 'USER', 'value': 'private'},
                             {'name': 'PASS', 'valueFrom': {'secretKeyRef': {'name': 'auth', 'key': 'pass'}}}]}
        template = {'metadata': {'annotations': {'debug': 'private'}}, 'spec': {'containers': [container]}}
        obj = self.manifest('deployments.apps', 'Deployment', spec={'replicas': 0, 'template': template})
        self.assertEqual(self.run.call_args.args[0][-1], '/apis/apps/v1/namespaces/lab/deployments/app')
        self.assertEqual(obj['spec']['replicas'], 0)
        self.assertEqual(obj['spec']['template']['spec']['containers'][0]['env'][1], container['env'][1])

    def test_secret_and_configmap_values_never_returned(self):
        for resource, kind in [('secrets', 'Secret'), ('configmaps', 'ConfigMap')]:
            obj = self.manifest(resource, kind, data={'key': 'cHJpdmF0ZQ=='},
                                stringData={'a': 'private'}, binaryData={'b': 'private'},
                                extra='private', immutable=False)
            self.assertEqual(obj['data'], {'key': '[REDACTED]'})
            self.assertFalse(obj['immutable'])
            self.assertNotIn('annotations', obj['metadata'])

    def test_cluster_scoped_and_custom_objects(self):
        self.manifest('clusterroles.rbac.authorization.k8s.io', 'ClusterRole', '', 'system:reader')
        self.assertEqual(self.run.call_args.args[0][-1],
                         '/apis/rbac.authorization.k8s.io/v1/clusterroles/system:reader')
        obj = self.manifest('widgets.example.org', 'Widget', spec={'apiKey': 'private', 'size': 3})
        self.assertEqual(obj['spec']['size'], 3)

    def test_invalid_manifest_paths_do_not_call_kubectl(self):
        for resource, ns, name in [('secrets', '', 'test'), ('nodes', 'lab', 'test'),
                                   ('pods/log', 'lab', 'test'), ('pods', 'lab', '../api'),
                                   ('pods', 'lab', 'test?watch=1'), ('pods', 'lab', '%2e%2e')]:
            with self.assertRaises(ValueError):
                app.resource_yaml(self.kube, resource, ns, name)
        self.assertEqual(self.run.call_count, 1)

    def test_manifest_endpoint_checks_cluster_uid_and_cache(self):
        state = make_state()
        state.kube_views = {'upstream': self.kube}
        self.manifest('secrets', 'Secret', data={'password': 'private'})
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            path = '/api/resource-yaml?resource=secrets&namespace=lab&name=app'
            self.assertEqual(client.get(path + '&cluster=other').status_code, 400)
            path += '&cluster=upstream'
            self.assertEqual(client.get(path + '&uid=replaced').status_code, 502)
            response = client.get(path + '&uid=one')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertNotIn('private', response.text)
            self.assertIn('[REDACTED]', response.text)
