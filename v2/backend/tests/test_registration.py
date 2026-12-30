"""End-to-end registration against simulated kubeconfig and Prometheus responses."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import COOKIE
from test_environment_config import EXAMPLES, startup

URL = '/api/admin/environments'
AWS = dict(site=dict(id='cloud', name='Production', location='AWS'),
           id='training', name='Training', platform='EKS', target='aws-ctx')


def kubectl(argv, **kwargs):
    if argv[1] == 'config':
        return subprocess.CompletedProcess(argv, 0, 'local-gpu\naws-ctx\nazure-ctx\n')
    assert argv[1:3] == ['--context', 'aws-ctx'] and '--raw' in argv
    body = {'status': 'success', 'data': {'result': [{}]}} if '/proxy/' in argv[-1] else {'items': [{}]}
    return subprocess.CompletedProcess(argv, 0, json.dumps(body))


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sources = Path(folder.name) / 'datasources.json'
        self.sources.write_text(json.dumps([dict(id='ds-11111111', name='HPC',
                                                url='http://hpc.monitoring.svc:9090')]))
        self.start()
        self.run = patch('api.environments.probes.subprocess.run', side_effect=kubectl)
        self.run.start()
        self.addCleanup(self.run.stop)

    def start(self):
        self.state = startup('--environment-config', str(EXAMPLES / 'hybrid.yaml'),
                             '--datasources-file', str(self.sources))
        self.directory = self.state.auth.keycloak = Mock()
        self.directory.users.return_value = []
        self.client = TestClient(create_app(self.state), base_url='http://127.0.0.1:8088')
        self.sign_in('admin')

    def sign_in(self, role, grants=None):
        self.client.cookies.clear()
        self.client.cookies.set(COOKIE, self.state.auth.issue('fixture', role, grants=grants))

    def test_save_enables_queries_and_user_assignment_without_restart(self):
        self.assertEqual(self.client.get(URL).json()['contexts'], ['aws-ctx', 'azure-ctx'])
        test = self.client.post(URL + '/test', json=AWS)
        self.assertEqual(test.json()['capabilities'], ['Nodes', 'Pods', 'Prometheus', 'DCGM'])
        self.assertNotIn('training', self.state.registry.labels)
        result = self.client.post(URL, json=AWS)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(self.client.get(URL).json()['contexts'], ['azure-ctx'])
        session = self.client.get('/api/session').json()
        self.assertIn('training', session['gpuClusters'])
        self.assertNotIn('aws-ctx', str(session))
        self.assertEqual(session['targets']['training']['platform'], 'EKS')
        self.assertEqual(self.client.get('/api/admin/users').json()['environments'][-1]['clusters'],
                         {'training': 'Training'})
        self.assertEqual(self.directory.catalog.groups['training', 'read'], 'cp-access.hybrid.cloud.training.read')
        self.assertIn('training-snapshot', {job.name for job in self.state.collector.jobs})
        client = self.state.kube_views['training']
        self.assertIs(client, self.state.promql.clusters['cluster-training'])
        with patch.object(client, 'snapshot', return_value={'nodes': []}) as snapshot:
            self.assertEqual(self.client.get('/api/kubernetes?cluster=training').status_code, 200)
            snapshot.assert_called_once()
        self.assertEqual(self.client.get('/api/logs?cluster=training').status_code, 503)
        self.assertEqual(self.client.post('/api/terminal', json={'cluster':'training', 'command':'get pods'}).status_code, 403)
        self.assertEqual(self.client.post(URL, json=AWS).status_code, 400)
        self.assertEqual(self.client.post(URL, json={**AWS, 'id':'second'}).status_code, 400)
        self.assertEqual(self.client.post(URL, json={**AWS, 'id':'second', 'target':'azure-ctx',
                                                      'site': {**AWS['site'], 'name':'Conflict'}}).status_code, 400)

    def test_persistent_registration_and_yaml_roundtrip(self):
        imported = self.client.post(URL + '/import', json={'yaml': yaml.safe_dump(AWS)})
        self.assertEqual(imported.json(), AWS)
        self.assertNotIn('training', self.state.registry.labels)
        self.assertEqual(self.client.post(URL, json=AWS).status_code, 201)
        self.start()
        self.assertEqual(self.state.kube_views['training'].context, 'aws-ctx')
        self.assertEqual(yaml.safe_load(self.client.get(URL + '/training/export').json()['yaml']), AWS)
        self.assertEqual(self.client.get(URL + '/gpu-workers/export').status_code, 404)
        for doc in ('site: &a foo\nid: *a', 'id: a\nid: b', yaml.safe_dump({**AWS, 'password': 'private'})):
            result = self.client.post(URL + '/import', json={'yaml':doc})
            self.assertEqual(result.status_code, 400)
            self.assertNotIn('private', result.text)

    def test_recheck_updates_discovered_integrations_without_replacing_client(self):
        self.assertEqual(self.client.post(URL, json=AWS).status_code, 201)
        before = self.state.kube_views['training']
        with patch('api.environments.registration.check_kubernetes', return_value=['Nodes', 'Pods']):
            self.assertEqual(self.client.post(URL + '/training/recheck').status_code, 200)
        self.assertIs(before, self.state.kube_views['training'])
        self.assertNotIn('training', self.state.gpu_clusters)
        self.start()
        self.assertNotIn('training', self.state.gpu_clusters)

    def test_permissions_boundaries(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.sign_in('admin')
        self.assertEqual(self.client.post(URL, json=AWS, headers={'origin':'https://other.invalid'}).status_code, 403)
        self.assertEqual(self.client.post(URL, json=AWS).status_code, 201)
        for role in ('read', 'write'):
            self.sign_in(role, {'gpu-workers': role})
            self.assertEqual(self.client.get(URL).status_code, 403)
            self.assertEqual(self.client.post(URL + '/test', json=AWS).status_code, 403)
            self.assertEqual(self.client.post(URL, json=AWS).status_code, 403)
            self.assertEqual(self.client.get('/api/kubernetes?cluster=training').status_code, 403)
            self.assertNotIn('training', self.client.get('/api/session').text)

    def test_unknown_context_failed_probes_and_database_errors_do_not_publish(self):
        for invalid in (dict(target='https://untrusted.invalid'), dict(id='gpu-workers'), dict(secret='private')):
            result = self.client.post(URL, json={**AWS, **invalid})
            self.assertEqual(result.status_code, 400)
            self.assertNotIn('private', result.text)
        with patch('api.environments.probes.subprocess.run', side_effect=subprocess.TimeoutExpired('cmd', 1)):
            self.assertEqual(self.client.post(URL, json=AWS).status_code, 400)
        with patch('api.environments.registration.sqlite3.connect', side_effect=OSError('private')):
            self.assertEqual(self.client.post(URL, json=AWS).status_code, 503)
        self.assertNotIn('training', self.state.registry.labels)
        self.assertNotIn('training', self.state.kube_views)

    def test_slurm_scope_live_queries_and_source_integrity(self):
        item = {**AWS, 'platform':'Slurm', 'target':'ds-11111111'}
        fixture = dict(end=100, truncated=False, series=[dict(labels={'__name__':'slurm_jobs_running'},
                                                            points=[[100, 8]])])
        with patch.object(self.state.promql, 'query_range', return_value=fixture) as query:
            self.assertEqual(self.client.post(URL, json=item).status_code, 201)
            self.assertEqual(self.client.delete('/api/datasources/ds-11111111').status_code, 409)
            self.sign_in('read', {'gpu-workers':'read'})
            self.assertEqual(self.client.get('/api/platform-metrics?cluster=training').status_code, 403)
            self.sign_in('read', {'training':'read'})
            self.assertEqual(self.client.get('/api/kubernetes?cluster=training').status_code, 400)
            data = self.client.get('/api/platform-metrics?cluster=training').json()
            self.assertIn('Jobs', data['capabilities'])
            self.assertEqual(data['metrics'][0]['metric'], 'slurm_jobs_running')
            self.assertEqual(data['metrics'][0]['value'], 8)
            self.assertEqual(self.client.post('/api/query', json=dict(datasource='cluster-training', expr='up')).status_code, 200)
            query.assert_called_with('ds-11111111', 'up', 60, 60)
            self.assertEqual(self.client.post('/api/query', json=dict(datasource='ds-11111111', expr='up')).status_code, 403)

    def test_bare_metal_needs_current_node_samples(self):
        item = {**AWS, 'platform':'Bare metal', 'target':'ds-11111111'}
        fixture = dict(end=100, truncated=False, series=[dict(labels={'instance':'host'}, points=[[70, 1]])])
        with patch.object(self.state.promql, 'query_range', return_value=fixture):
            self.assertEqual(self.client.post(URL, json=item).status_code, 400)
            fixture['end'] = 70
            self.assertEqual(self.client.post(URL, json=item).status_code, 201)
            self.assertEqual(self.client.get('/api/platform-metrics?cluster=training').json()['metrics'][0]['target'], 'host')
