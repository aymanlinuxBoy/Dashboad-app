"""Production and loopback identity settings have distinct transport requirements."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from fastapi.testclient import TestClient
import yaml

from api import REPO_ROOT
from api.app import create_app
from api.auth import Auth
from api.keycloak import Keycloak, sso_settings
from tests.test_api_datasources import make_state


APP = 'https://dashboard.example.org'
PUBLIC = 'https://login.example.org'
PRIVATE = 'https://identity.svc:8443'


class ProductionLogin(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        key = Path(folder.name) / 'keycloak-client'
        key.write_text('fixture')
        key.with_name('keycloak-directory').write_text('fixture-directory')
        self.env = dict(KEYCLOAK_SECRET_FILE=str(key), DASHBOARD_PUBLIC_ORIGIN=APP,
                        KEYCLOAK_PUBLIC_ORIGIN=PUBLIC, KEYCLOAK_BACKEND_ORIGIN=PRIVATE)
        self.directory = Keycloak(**sso_settings(self.env, '0.0.0.0', 8088))
        self.addCleanup(self.directory.http.close)
        state = make_state()
        state.auth = Auth('admin', 'offline-password', keycloak=self.directory, public_origin=APP)
        state.allowed_hosts = {urlsplit(APP).netloc, 'old.example.org'}
        self.client = TestClient(create_app(state), base_url=APP)

    def test_external_login_uses_pinned_urls_and_secure_browser_cookies(self):
        self.assertTrue(self.client.get('/api/session').json()['keycloakEnabled'])
        r = self.client.get('/api/keycloak/login', follow_redirects=False)
        url = urlsplit(r.headers['location'])
        self.assertEqual(url.netloc, 'login.example.org')
        self.assertEqual(url.path, '/realms/clusterpulse/protocol/openid-connect/auth')
        self.assertEqual(parse_qs(url.query)['redirect_uri'], [APP + '/api/keycloak/callback'])
        self.assertIn('__Host-clusterpulse_login=', r.headers['set-cookie'])
        self.assertIn('Secure', r.headers['set-cookie'])
        self.assertNotIn(PRIVATE, r.headers['location'])
        with patch.object(self.directory, 'finish', return_value=dict(username='analyst', id='abc', role='read')):
            callback = self.client.get('/api/keycloak/callback?state=s&code=c', follow_redirects=False)
        self.assertIn('__Host-dashboard_session=', callback.headers['set-cookie'])
        self.assertIn('Secure', callback.headers['set-cookie'])
        self.assertEqual(self.client.get('/api/session').json()['role'], 'read')
        self.assertEqual(self.client.get('/api/admin/users').status_code, 403)
        self.client.post('/api/logout', headers={'Origin': APP})
        self.assertFalse(self.client.get('/api/session').json()['authenticated'])

    def test_private_endpoints_and_public_issuer(self):
        self.assertEqual(self.directory.issuer, PUBLIC + '/realms/clusterpulse')
        with patch.object(self.directory, 'request', return_value={'access_token': 'fixture'}) as send:
            self.directory.admin_headers()
            self.directory.token(grant_type='authorization_code')
            for call in send.call_args_list:
                self.assertEqual(call.args[1], PRIVATE + '/realms/clusterpulse/protocol/openid-connect/token')
        self.assertEqual(self.directory.admin, PRIVATE + '/admin/realms/clusterpulse')

    def test_emergency_login_survives_provider_outage_and_rejects_foreign_origin(self):
        data = dict(username='admin', password='offline-password')
        self.assertEqual(self.client.post('/api/login', json=data, headers={'Origin': PUBLIC}).status_code, 403)
        self.assertEqual(self.client.get('/api/keycloak/login', headers={'Host':'old.example.org'}).status_code, 403)
        result = self.client.post('/api/login', json=data, headers={'Origin': APP})
        self.assertEqual(result.json()['role'], 'admin')
        self.assertIn('Secure', result.headers['set-cookie'])
        with patch.object(self.directory, 'users', return_value=[]):
            self.assertEqual(self.client.get('/api/admin/users').status_code, 200)
        with patch.object(self.directory, 'create') as create:
            result = self.client.post('/api/admin/users', headers={'Origin':APP},
                                      json=dict(username='example', role='read', password='temporary-offline'))
            self.assertEqual(result.status_code, 201)
            create.assert_called_once()

    def test_no_insecure_fallback_or_partial_production_config(self):
        for key in ('KEYCLOAK_PUBLIC_ORIGIN', 'DASHBOARD_PUBLIC_ORIGIN', 'KEYCLOAK_BACKEND_ORIGIN'):
            for value in ('http://example.org', 'https://name@host', 'https://host/path', 'https://host?query'):
                with self.assertRaises(ValueError):
                    sso_settings({**self.env, key:value}, '0.0.0.0', 8088)
        for absent in ('DASHBOARD_PUBLIC_ORIGIN', 'KEYCLOAK_SECRET_FILE', 'KEYCLOAK_PUBLIC_ORIGIN'):
            with self.assertRaises(ValueError):
                sso_settings({**self.env, absent:''}, '0.0.0.0', 8088)
        only_key = {'KEYCLOAK_SECRET_FILE':'fixture'}
        with self.assertRaises(ValueError):
            sso_settings(only_key, '0.0.0.0', 8088)
        self.assertEqual(sso_settings(only_key, '127.0.0.1', 8094), {'secret_file':'fixture'})
        self.assertIsNone(sso_settings({}, '0.0.0.0', 8088))

    def test_deployment_routes_match_settings(self):
        root = REPO_ROOT / 'deploy/k8s/v2'
        spec = yaml.safe_load((root / '11-deployment.yaml').read_text())['spec']['template']['spec']
        env = {v['name']: v['value'] for v in spec['containers'][0]['env']}
        config = sso_settings(env, '0.0.0.0', 8088)
        dashboard = next(yaml.safe_load_all((root / '13-ingress.yaml').read_text()))
        kc = list(yaml.safe_load_all((root / 'sso/01-keycloak.yaml').read_text()))[-1]
        for ingress, field in [(dashboard, 'origin'), (kc, 'public')]:
            self.assertEqual('https://' + ingress['spec']['rules'][0]['host'], config[field])
            self.assertEqual(ingress['metadata']['annotations']['traefik.ingress.kubernetes.io/router.tls'], 'true')
        paths = kc['spec']['rules'][0]['http']['paths']
        self.assertEqual({p['path'] for p in paths}, {'/realms/clusterpulse', '/resources'})
