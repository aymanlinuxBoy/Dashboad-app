"""Dashboard accounts can only read and modify their assigned registered targets."""
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import COOKIE
from api.environments.access import AccessCatalog
from api.keycloak import DirectoryError, Keycloak
from test_environment_config import EXAMPLES, startup


class EnvironmentAccess(unittest.TestCase):
    def setUp(self):
        self.state = startup('--environment-config', str(EXAMPLES / 'hybrid.yaml'))
        self.directory = self.state.auth.keycloak = Mock()
        self.directory.users.return_value = []
        self.client = TestClient(create_app(self.state), base_url='http://127.0.0.1:8088')

    def sign_in(self, grants=None):
        role = 'admin' if grants is None else 'write' if 'write' in grants.values() else 'read'
        token = self.state.auth.issue('fixture', role, str(uuid4()), grants=grants)
        self.client.cookies.set(COOKIE, token)

    def test_admin_lists_real_targets_and_requires_explicit_grants(self):
        self.sign_in()
        info = self.client.get('/api/admin/users').json()
        self.assertEqual([site['location'] for site in info['environments']], ['on-premises', 'AWS', 'Azure'])
        self.assertEqual(info['writable'], ['gpu-workers'])
        self.assertNotIn('aws-prod-1', str(info))
        base = dict(username='tester', password='temporary-offline', role='read')
        for grants in (None, {}, {'aws-prod-1': 'read'}, {'eks-apps': 'write'}):
            self.assertEqual(self.client.post('/api/admin/users', json={**base, 'grants': grants}).status_code, 400)
        self.directory.create.assert_not_called()
        grants = {'eks-apps': 'read', 'gpu-workers': 'write'}
        response = self.client.post('/api/admin/users', json={**base, 'role': 'write', 'grants': grants})
        self.assertEqual(response.status_code, 201)
        self.directory.create.assert_called_once_with('tester', 'write', 'temporary-offline', grants=grants)

    def test_read_scope_hides_other_clusters_and_default_services(self):
        self.sign_in({'eks-apps': 'read'})
        session = self.client.get('/api/session').json()
        self.assertEqual(session['environment']['defaultCluster'], 'eks-apps')
        self.assertEqual(session['environment']['clusters'], {'eks-apps': 'Applications'})
        self.assertEqual(self.client.get('/api/environments').json(), session['environment'])
        self.assertEqual(session['gpuClusters'], [])
        self.assertFalse(session['terminalEnabled'] or session['alertmanagerEnabled'] or session['runaiEnabled'])
        self.assertEqual(self.client.get('/api/datasources').json(), {'sources': []})
        with patch('api.state.Kube.snapshot',return_value={'nodes': []}) as snapshot:
            for path in ('kubernetes', 'kubernetes?cluster=gpu-workers', 'metrics', 'workloads', 'alerts',
                         'collector', 'admin/users', 'gpu?cluster=eks-ai', 'logs?cluster=aks-tools'):
                self.assertEqual(self.client.get('/api/' + path).status_code, 403, path)
            snapshot.assert_not_called()
            self.assertEqual(self.client.get('/api/kubernetes?cluster=eks-apps').status_code, 200)
            snapshot.assert_called_once()

    def test_promql_checks_body_not_query_string(self):
        self.sign_in({'eks-apps': 'read'})
        with patch.object(self.state.promql, 'query_range', return_value={}) as query:
            for source in ('cluster-gpu-workers', 'ds-12345678', 'cluster-eks-apps'):
                result = self.client.post('/api/query?cluster=eks-apps', json={'datasource':source, 'expr':'up'})
                self.assertEqual(result.status_code, 200 if source == 'cluster-eks-apps' else 403)
            query.assert_called_once_with('cluster-eks-apps','up',60,60)

    def test_write_is_checked_per_cluster(self):
        self.state.profile.allowRuleChanges = True
        self.sign_in({'gpu-workers':'write', 'eks-apps':'read'})
        self.assertEqual(self.client.get('/api/session').json()['ruleClusters'], ['gpu-workers'])
        for key, expected in [('gpu-workers',422), ('eks-apps',403), ('aks-tools',403)]:
            self.assertEqual(self.client.post('/api/alert-rules?cluster='+key,json={}).status_code, expected)

    def test_no_access_after_environment_changes_or_conflicting_group_membership(self):
        directory = object.__new__(Keycloak)
        directory.catalog = AccessCatalog.from_profile(self.state.profile)
        user = dict(id='sample', username='alice', enabled=True)
        path = '/' + directory.catalog.groups['eks-apps','read']
        self.assertEqual(directory.account(user, {path})['grants'], {'eks-apps':'read'})
        for paths in ({path.replace('aws-prod','other')}, {path,'/clusterpulse-admin'}, {path,path[:-4]+'write'}):
            with self.assertRaises(DirectoryError):
                directory.account(user, paths)
