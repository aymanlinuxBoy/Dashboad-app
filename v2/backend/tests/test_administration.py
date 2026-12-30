"""Exercise RBAC and the local identity provider boundary without live services."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api.app import create_app
from api.auth import Auth, COOKIE
from api.keycloak import DirectoryError, Keycloak, ORIGIN
from tests.test_api_datasources import make_state


class Administration(unittest.TestCase):
    def setUp(self):
        self.directory = Mock()
        self.directory.users.return_value = []
        self.state = make_state()
        self.state.allowed_hosts = {urlsplit(ORIGIN).netloc}
        self.auth = self.state.auth = Auth('admin', 'offline-password', keycloak=self.directory)
        self.client = TestClient(create_app(self.state), base_url=ORIGIN)

    def login(self, role):
        subject = str(uuid4())
        token = self.auth.issue('alice', role, subject)
        self.client.cookies.set(COOKIE, token)
        return subject, token

    def test_read_cannot_write_and_write_cannot_administer(self):
        self.assertEqual(self.client.get('/api/admin/users').status_code, 401)
        for role in ('read', 'write'):
            self.login(role)
            with self.subTest(role=role):
                self.assertEqual(self.client.get('/api/session').json()['role'], role)
                self.assertEqual(self.client.get('/api/environments').status_code, 200)
                self.assertEqual(self.client.get('/api/admin/users').status_code, 403)
                for url in ('admin/users', 'terminal', 'datasources'):
                    self.assertEqual(self.client.post('/api/' + url, json={}).status_code, 403)
                self.assertEqual(self.client.delete('/api/datasources/ds-98765432').status_code, 403)
                self.assertEqual(self.client.post('/api/query', json={}).status_code, 422)
                for url in ('alert-rules', 'node-alerts', 'node-alerts/parse'):
                    self.assertEqual(self.client.post('/api/' + url, json={}).status_code,
                                     403 if role == 'read' else 422)
                self.assertEqual(self.client.post('/api/node-alerts?cluster=upstream', json={}).status_code, 403)
                for route in ('kubectl', 'pod-shell'):
                    with self.assertRaises(WebSocketDisconnect) as closed:
                        with self.client.websocket_connect('/ws/' + route + '?namespace=default&pod=foo',
                                                           headers={'origin': ORIGIN}):
                            pass
                    self.assertEqual(closed.exception.code, 1008)
        self.directory.create.assert_not_called()

    def test_bootstrap_admin_and_account_creation(self):
        r = self.client.post('/api/login', json={'username': 'admin', 'password': 'offline-password'})
        self.assertEqual(r.json()['role'], 'admin')
        self.assertTrue(self.client.get('/api/session').json()['keycloakEnabled'])
        roster = self.client.get('/api/admin/users').json()
        self.assertIsNone(roster['users'][0]['id'])
        body = {'username': 'alice', 'password': 'temporary-offline', 'role': 'read'}
        for changes, expected in (({'username': 'ADMIN'}, 409), ({'role': 'owner'}, 422),
                                  ({'password': 'short'}, 422), ({'username': 'bad/name'}, 422)):
            self.assertEqual(self.client.post('/api/admin/users', json={**body, **changes}).status_code, expected)
        self.assertEqual(self.client.post('/api/admin/users', json=body,
                                          headers={'origin': 'https://example.invalid'}).status_code, 403)
        result = self.client.post('/api/admin/users', json=body)
        self.assertEqual(result.status_code, 201)
        self.assertNotIn(body['password'], result.text)
        self.directory.create.assert_called_once_with('alice', 'read', body['password'])

    def test_disable_revokes_all_sessions_but_cannot_disable_yourself(self):
        person, first = self.login('write')
        second = self.auth.issue('alice', 'write', person)
        owner, admin = self.login('admin')
        self.assertEqual(self.client.put('/api/admin/users/' + owner, json={'enabled': False}).status_code, 403)
        self.assertEqual(self.client.put('/api/admin/users/' + person, json={'enabled': False}).status_code, 200)
        self.directory.set_enabled.assert_called_once_with(person, False)
        self.assertFalse(self.auth.valid(first))
        self.assertFalse(self.auth.valid(second))
        self.assertTrue(self.auth.valid(admin))

    def test_invalid_callback_cannot_issue_session(self):
        self.directory.finish.side_effect = DirectoryError()
        response = self.client.get('/api/keycloak/callback?state=wrong&code=test', follow_redirects=False)
        self.assertEqual(response.headers['location'], '/?signin=failed')
        self.assertNotIn(COOKIE, response.cookies)

    def test_callback_requires_browser_binding_and_single_use(self):
        with TemporaryDirectory() as tmp:
            key = Path(tmp) / 'keycloak-client'
            key.write_text('fixture')
            key.with_name('keycloak-directory').write_text('fixture')
            directory = Keycloak(key)
            self.addCleanup(directory.http.close)
        url, browser = directory.begin()
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query['code_challenge_method'], ['S256'])
        with patch.object(directory, 'token') as token:
            for cookie in ('another-browser', browser):
                with self.assertRaises(DirectoryError):
                    directory.finish(query['state'][0], cookie, 'code')
            token.assert_not_called()
