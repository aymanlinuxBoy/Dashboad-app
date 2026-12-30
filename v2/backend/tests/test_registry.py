"""Dynamic cluster acceptance tests. No network or real AWS identity required."""
import json
from subprocess import CompletedProcess
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import yaml
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api import REPO_ROOT
from api.app import create_app
from test_environment_config import EXAMPLES, startup


AWS = EXAMPLES / 'aws-prod.yaml'
HOST = 'http://127.0.0.1:8088'


def signed_in(state):
    client = TestClient(create_app(state), base_url=HOST)
    response = client.post('/api/login', json={'username': 'admin', 'password': 'offline-test-password'})
    assert response.status_code == 200
    return client


class RegistryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'site.yaml'
        self.profile = yaml.safe_load(AWS.read_text())
        self.profile.pop('workloadConfig')

    def load(self, *args, env=None):
        self.path.write_text(yaml.safe_dump(self.profile))
        return startup('--environment-config', str(self.path), *args, env=env)

    def test_ai_production_preserves_existing_connections_and_rule_scope(self):
        credentials = {'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture',
                       'RUNAI_BASE_URL': 'https://runai.example.invalid'}
        old = startup(env=credentials)
        state = startup('--environment-config', str(EXAMPLES / 'ai-production.yaml'), env=credentials)
        self.assertEqual(state.registry.default, 'downstream')
        self.assertEqual(state.registry.labels, {'downstream': 'GPU workers', 'upstream': 'Management'})
        for key, kube in old.kube_views.items():
            self.assertEqual(state.kube_views[key].context, kube.context)
        self.assertCountEqual(state.dash_config.namespaces('downstream'), ['runai', 'gpu-operator', 'monitoring'])
        self.assertCountEqual(state.dash_config.namespaces('upstream'), ['monitoring', 'logging', 'longhorn-system'])
        self.assertEqual(state.dash_config.thresholds(), old.dash_config.thresholds())
        self.assertEqual(state.api.base, old.api.base)
        self.assertEqual(state.loki.context, old.loki.context)
        self.assertEqual(state.loki_cluster, old.loki_cluster)
        self.assertTrue(state.availability_enabled and state.alertmanager_enabled and state.terminal_enabled)
        client = signed_in(state)
        info = client.get('/api/session').json()
        self.assertEqual(info['gpuClusters'], ['downstream'])
        self.assertEqual(info['ruleClusters'], ['downstream'])
        with patch('api.routes.alert_rules.list_with_health', return_value={}) as read:
            self.assertEqual(client.get('/api/alert-rules').status_code, 200)
            self.assertEqual(client.get('/api/alert-rules?cluster=upstream').status_code, 403)
            self.assertEqual(client.post('/api/node-alerts?cluster=upstream', json={}).status_code, 403)
            read.assert_called_once_with(state.kube_views['downstream'])

    def test_deployed_profile_loads_from_the_required_configmap_without_local_overrides(self):
        manifest = yaml.safe_load((REPO_ROOT / 'deploy/k8s/v2/11-deployment.yaml').read_text())
        pod = manifest['spec']['template']['spec']
        dashboard = next(c for c in pod['containers'] if c['name'] == 'dashboard')
        env = {v['name']: v['value'] for v in dashboard['env'] if 'value' in v}
        self.assertNotIn('WORKLOAD_CONFIG_PATH', env)
        mount = next(m for m in dashboard['volumeMounts'] if m['mountPath'] == '/config')
        self.assertTrue(mount['readOnly'])
        config = next(v['configMap'] for v in pod['volumes'] if v['name'] == mount['name'])
        self.assertFalse(config.get('optional', False))
        folder = self.path.parent
        for item in config['items']:
            (folder / item['path']).write_bytes((EXAMPLES / item['key']).read_bytes())
        profile = Path(env['ENVIRONMENT_CONFIG_PATH']).relative_to(mount['mountPath'])
        state = startup(env={'ENVIRONMENT_CONFIG_PATH': str(folder / profile),
                             'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture'})
        self.assertTrue(state.dynamic)
        self.assertEqual(state.registry.default, 'downstream')
        self.assertEqual(state.api.base, startup(env={'RUNAI_CLIENT_ID': 'fixture',
                                                       'RUNAI_CLIENT_SECRET': 'fixture'}).api.base)
        self.assertCountEqual(state.dash_config.namespaces('downstream'), ['runai', 'gpu-operator', 'monitoring'])

    def test_aws_inventory_uses_the_configured_context_and_reuses_only_its_own_cache(self):
        state = startup('--environment-config', str(AWS))
        client = signed_in(state)
        sizes = {'aws-prod-1': (30, 10), 'aws-prod-2': (30, 0), 'aws-prod-3': (20, 0)}

        def kubectl(argv, **kwargs):
            count, gpus = sizes[argv[2]]
            items = []
            if argv[5] == 'nodes':
                items = [{'metadata': {'name': 'worker'}, 'status': {
                    'allocatable': {'nvidia.com/gpu': str(gpus)},
                    'conditions': [{'type': 'Ready', 'status': 'True'}]}}]
            if argv[5] == 'pods':
                items = [{'metadata': {'name': f'pod-{n}', 'namespace': 'default'},
                          'spec': {'nodeName': 'worker'}, 'status': {'phase': 'Running'}} for n in range(count)]
            return CompletedProcess(argv, 0, json.dumps({'items': items}), '')

        with patch('dashboard_core.kubernetes.subprocess.run', side_effect=kubectl) as run:
            for _ in range(2):
                totals = []
                for key in ('eks-ai', 'eks-apps', 'eks-infra'):
                    data = client.get('/api/kubernetes', params={'cluster': key}).json()
                    self.assertEqual(data['context'], key)
                    totals.append((len(data['allPods']), data['nodes'][0]['gpus']))
                self.assertEqual(totals, [(30, 10), (30, 0), (20, 0)])
            # Nodes, pods, both metrics lists and namespaces, once per cluster.
            self.assertEqual(run.call_count, 15)

    def test_aws_registry_is_private_and_does_not_wake_collectors(self):
        state = startup('--environment-config', str(AWS))
        self.assertEqual(state.dash_config.namespaces('eks-infra'), ['kube-system'])
        self.assertEqual(state.dash_config.namespaces('eks-ai'), ['default', 'gpu-operator'])
        self.assertEqual(set(state.promql.clusters), {'cluster-eks-ai', 'cluster-eks-apps', 'cluster-eks-infra'})
        with patch('api.state.Kube.snapshot') as snapshot:
            client = TestClient(create_app(state), base_url=HOST)
            self.assertEqual(client.get('/api/environments').status_code, 401)
            self.assertNotIn('environment', client.get('/api/session').json())
            client = signed_in(state)
            data = client.get('/api/environments').json()
            self.assertEqual(data, {'id': 'aws-prod', 'name': 'AWS Production', 'defaultCluster': 'eks-ai',
                                    'clusters': {'eks-ai': 'AI Production', 'eks-apps': 'Applications',
                                                 'eks-infra': 'Infrastructure'}})
            info = client.get('/api/session').json()
            self.assertEqual(info['environment'], data)
            self.assertEqual(info['gpuClusters'], ['eks-ai'])
            self.assertNotIn('aws-prod-1', json.dumps(info))
            self.assertFalse(state.collector.active())
            snapshot.assert_not_called()

    def test_one_and_many_nonfirst_defaults(self):
        for count in (1, 3, 25):
            with self.subTest(count=count):
                self.profile['clusters'] = [{'id': f'c{i}', 'context': f'private-{i}'} for i in range(count)]
                default = self.profile['defaultCluster'] = f'c{count-1}'
                state = self.load()
                self.assertEqual(len(state.kube_views), count)
                self.assertIs(state.kube_views[default], state.kube)
                self.assertEqual(state.dash_config.namespaces(default), [])
                self.assertEqual(state.registry.labels[default], default)
                client = signed_in(state)
                with patch.object(state.kube, 'snapshot', return_value={'context': state.kube.context}):
                    self.assertEqual(client.get('/api/kubernetes').json(), {'context': default})
                jobs = {job['name'] for job in state.collector.status()['jobs'] if job['active']}
                self.assertEqual(jobs, {default + '-snapshot'})

    def test_no_default_fallback_on_invalid_ids_or_disabled_integrations(self):
        state = self.load()
        client = signed_in(state)
        with patch('api.state.Kube.snapshot') as snapshot, patch('api.state.Kube.gpu_devices') as devices:
            for target in ('upstream', 'aws-prod-1', 'missing', '', 'eks-ai&cluster=eks-apps'):
                self.assertEqual(client.get('/api/kubernetes?cluster=' + target).status_code, 400)
            self.assertEqual(client.get('/api/gpu?cluster=eks-infra').status_code, 503)
            self.assertEqual(client.get('/api/gpu?cluster=unknown').status_code, 400)
            snapshot.assert_not_called()
            devices.assert_not_called()
        self.assertEqual(client.post('/api/terminal', json={'command': 'get pods'}).status_code, 403)
        self.assertEqual(client.delete('/api/alert-rules/x?cluster=eks-infra').status_code, 403)
        with self.assertRaises(WebSocketDisconnect) as refused:
            with client.websocket_connect('/ws/kubectl?cluster=eks-apps&namespace=default', headers={'origin': HOST}):
                self.fail('Unexpected terminal connection')
        self.assertEqual(refused.exception.code, 1008)

    def test_inspection_and_resource_routes_keep_the_target(self):
        state = self.load()
        client = signed_in(state)
        for key, kube in state.kube_views.items():
            for path, function in [('resources', 'list_resources'), ('resource-yaml', 'resource_yaml'),
                                   ('deployment-events', 'deployment_events'), ('pod-inspect', 'pod_inspection.inspect')]:
                with patch('api.routes.kubernetes.' + function, return_value={}) as read:
                    response = client.get('/api/' + path, params={'cluster': key, 'namespace': 'training',
                                                                  'resource': 'pods', 'name': 'job'})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIs(read.call_args.args[0], kube)

    def test_isolated_provider_caches_and_repeated_node_names(self):
        with patch('api.routes.monitoring.build_network', side_effect=lambda prom: {'node': 'same', 'call': len(calls)}) as read:
            calls = []
            for site in ('aws-prod', 'beta'):
                self.profile['environment']['id'] = site
                state = self.load()
                client = signed_in(state)
                for key, kube in state.kube_views.items():
                    calls.append((site, key))
                    for _ in range(2):
                        data = client.get('/api/node-network', params={'cluster': key}).json()
                        self.assertEqual(data, {'node': 'same', 'call': len(calls)})
                    self.assertIs(read.call_args.args[0].__self__, kube)
            self.assertEqual(read.call_count, 6)

    def test_gpu_is_targeted_even_when_default_has_no_exporter(self):
        self.profile['defaultCluster'] = 'eks-apps'
        state = self.load()
        client = signed_in(state)
        with patch.object(state.kube_views['eks-ai'], 'gpu_devices', return_value={'devices': []}) as devices:
            self.assertEqual(client.get('/api/gpu').status_code, 503)
            self.assertEqual(client.get('/api/gpu?cluster=eks-ai').json(), {'devices': []})
            devices.assert_called_once()

    def test_loki_and_global_integrations(self):
        self.profile['integrations'] = {'lokiContext': 'gateway', 'runai': {'enabled': True,
                                        'baseUrl': 'https://private.invalid'}, 'alertmanager': True}
        for i, cluster in enumerate(self.profile['clusters']):
            cluster['lokiStream'] = f'stream{i}'
        state = self.load(env={'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture', 'LOG_PREWARM_SECONDS': '15'})
        client = signed_in(state)
        with patch.object(state.loki, 'query', return_value={}) as read:
            client.get('/api/logs?cluster=eks-infra')
            self.assertEqual(read.call_args.kwargs['cluster'], 'stream2')
            jobs = {job['name'] for job in state.collector.status()['jobs'] if job['active']}
            self.assertEqual(jobs, {'eks-infra-logs'})
        for path in ('metrics', 'workloads', 'alerts'):
            self.assertEqual(client.get('/api/' + path + '?cluster=eks-apps').status_code, 503)

    def test_opt_in_terminal_and_rules_accept_long_registered_ids(self):
        key = 'a' * 63
        self.profile['clusters'][2]['id'] = key
        self.profile.update(allowTerminal=True, allowRuleChanges=True)
        state = self.load()
        client = signed_in(state)
        with patch('api.routes.terminal.run_command', return_value={}) as run:
            self.assertEqual(client.post('/api/terminal', json={'cluster': key, 'command': 'get pods'}).status_code, 200)
            self.assertEqual(run.call_args.args[1], 'aws-prod-3')
        with patch('api.routes.alert_rules.list_with_health', return_value={}) as read:
            self.assertEqual(client.get('/api/alert-rules?cluster=' + key).status_code, 200)
            self.assertIs(read.call_args.args[0], state.kube_views[key])
        with patch.object(state.promql, 'query_range', return_value={}) as query:
            self.assertEqual(client.post('/api/query', json={'datasource': 'cluster-' + key, 'expr': 'up'}).status_code, 200)
            query.assert_called_once()

    def test_invalid_registry_and_workload_references_fail_offline(self):
        valid = self.profile.copy()
        one = valid['clusters'][0]
        for updates in [{'clusters': []}, {'clusters': [one, one]}, {'clusters': [one, dict(one, id='other')]},
                        {'defaultCluster': 'missing'}, {'defaultCluster': None},
                        {'clusters': [dict(one, role='compute')]}, {'integrations': {'lokiContext': 'gateway'}},
                        {'workloadConfig': str(EXAMPLES / 'kubernetes-workloads.json')}]:
            self.profile = {**valid, **updates}
            with self.subTest(updates=updates), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.load('--check-config')
        self.profile = valid
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.load('--check-config', env={'KUBE_CONTEXT': 'other-site'})
