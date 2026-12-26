"""Tests for dashboard sign-in. No cluster needed.
Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from anyio import to_thread  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from api import auth as auth_module  # noqa: E402
from api.app import create_app  # noqa: E402
from api.auth import Auth, Locked  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'
ORIGIN = 'http://127.0.0.1:8088'
USER = 'admin'
PASSWORD = 'a-long-test-password'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class AuthUnit(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.auth = Auth(USER, PASSWORD, clock=self.clock)

    def test_correct_credentials_give_a_session(self):
        token = self.auth.login(USER, PASSWORD)
        self.assertTrue(token)
        self.assertTrue(self.auth.valid(token))

    def test_wrong_password_or_user_gives_nothing(self):
        self.assertIsNone(self.auth.login(USER, 'wrong-password-here'))
        self.assertIsNone(self.auth.login('someone', PASSWORD))

    def test_unknown_or_empty_token_is_invalid(self):
        self.assertFalse(self.auth.valid('nope'))
        self.assertFalse(self.auth.valid(None))
        self.assertFalse(self.auth.valid(''))

    def test_logout_ends_the_session(self):
        token = self.auth.login(USER, PASSWORD)
        self.auth.logout(token)
        self.assertFalse(self.auth.valid(token))

    def test_idle_session_expires(self):
        token = self.auth.login(USER, PASSWORD)
        self.clock.now += auth_module.IDLE_SECONDS + 1
        self.assertFalse(self.auth.valid(token))

    def test_activity_keeps_a_session_alive_until_the_total_limit(self):
        token = self.auth.login(USER, PASSWORD)
        for _ in range(11):
            self.clock.now += auth_module.IDLE_SECONDS - 60
            self.assertTrue(self.auth.valid(token))
        self.clock.now += auth_module.MAX_SECONDS
        self.assertFalse(self.auth.valid(token))

    def test_repeated_failures_lock_sign_in_then_release(self):
        for _ in range(auth_module.MAX_FAILURES):
            self.assertIsNone(self.auth.login(USER, 'wrong-password-here'))
        with self.assertRaises(Locked):
            self.auth.login(USER, PASSWORD)  # even the right password is refused while locked
        self.clock.now += auth_module.LOCK_SECONDS + 1
        self.assertTrue(self.auth.login(USER, PASSWORD))

    def test_short_password_is_refused(self):
        with self.assertRaises(ValueError):
            Auth(USER, 'short')

    def test_bad_user_name_is_refused(self):
        with self.assertRaises(ValueError):
            Auth('', PASSWORD)


def make_client(enabled=True, runai=True, **options):
    kube = SimpleNamespace(kubectl='/bin/echo', context='downstream')
    state = State(api=SimpleNamespace() if runai else None, projects=None, kube=kube, kube_views={'downstream': kube, 'upstream': kube},
                  dash_config=None, loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=None, insights=None, allowed_hosts={HOST},
                  auth=Auth(USER, PASSWORD) if enabled else None, **options)
    return TestClient(create_app(state))


def sign_in(client):
    return client.post('/api/login', json={'username': USER, 'password': PASSWORD}, headers={'host': HOST})


class Routes(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def get(self, path):
        return self.client.get(path, headers={'host': HOST})

    def test_api_routes_need_a_session(self):
        for path in ('/api/datasources', '/api/kubernetes', '/api/metrics', '/api/collector', '/api/alerts'):
            with self.subTest(path=path):
                response = self.get(path)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {'error': 'Sign in required.'})

    def test_post_routes_need_a_session(self):
        response = self.client.post('/api/terminal', json={'cluster': 'downstream', 'command': 'get pods'},
                                    headers={'host': HOST})
        self.assertEqual(response.status_code, 401)

    def test_session_check_is_public_and_reports_signed_out(self):
        body = self.get('/api/session').json()
        self.assertEqual(body, {'enabled': True, 'authenticated': False, 'user': None})

    def test_wrong_password_is_401_and_sets_no_cookie(self):
        response = self.client.post('/api/login', json={'username': USER, 'password': 'wrong-password-here'},
                                    headers={'host': HOST})
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('set-cookie', response.headers)

    def test_sign_in_sets_a_strict_http_only_cookie_and_unlocks_the_api(self):
        response = sign_in(self.client)
        self.assertEqual(response.status_code, 200)
        cookie = response.headers['set-cookie'].lower()
        self.assertIn('httponly', cookie)
        self.assertIn('samesite=strict', cookie)
        self.assertEqual(self.get('/api/datasources').status_code, 200)
        self.assertEqual(self.get('/api/session').json(), {'enabled': True, 'authenticated': True, 'user': USER})

    def test_sign_out_locks_the_api_again(self):
        sign_in(self.client)
        self.assertEqual(self.client.post('/api/logout', headers={'host': HOST}).status_code, 200)
        self.assertEqual(self.get('/api/datasources').status_code, 401)

    def test_no_runai_requires_sign_in_and_reports_disabled_provider(self):
        client = make_client(runai=False)
        headers = {'host': HOST}
        self.assertNotIn('runaiEnabled', client.get('/api/session', headers=headers).json())
        self.assertEqual(client.get('/api/metrics', headers=headers).status_code, 401)
        self.assertIs(sign_in(client).json()['runaiEnabled'], False)
        self.assertIs(client.get('/api/session', headers=headers).json()['runaiEnabled'], False)
        for path in ('/api/metrics', '/api/workloads'):
            response = client.get(path, headers=headers)
            self.assertEqual(response.status_code, 503)
            self.assertIn('disabled', response.json()['error'])

    def test_disabled_panels_are_reported_only_after_authentication(self):
        client = make_client(gpu_enabled=False, availability_enabled=False)
        headers = {'host': HOST}
        public = client.get('/api/session', headers=headers).json()
        login = sign_in(client).json()
        session = client.get('/api/session', headers=headers).json()
        for flag in ('gpuEnabled', 'availabilityEnabled'):
            self.assertNotIn(flag, public)
            self.assertIs(login[flag], False)
            self.assertIs(session[flag], False)
        self.assertNotIn('runaiEnabled', session)

    def test_a_forged_cookie_does_not_work(self):
        self.client.cookies.set(auth_module.COOKIE, 'forged-token')
        self.assertEqual(self.get('/api/datasources').status_code, 401)

    def test_repeated_failures_return_429(self):
        statuses = [self.client.post('/api/login', json={'username': USER, 'password': 'wrong-password-here'},
                                     headers={'host': HOST}).status_code for _ in range(auth_module.MAX_FAILURES + 1)]
        self.assertEqual(statuses[:auth_module.MAX_FAILURES], [401] * auth_module.MAX_FAILURES)
        self.assertEqual(statuses[-1], 429)

    def test_wrong_host_is_still_forbidden_before_any_auth(self):
        self.assertEqual(self.client.get('/api/session', headers={'host': 'evil.example'}).status_code, 403)

    def test_pod_shell_socket_needs_a_session(self):
        url = '/ws/pod-shell?cluster=downstream&namespace=runai&pod=my-pod'
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(url, headers={'origin': ORIGIN, 'host': HOST}):
                pass


class Startup(unittest.IsolatedAsyncioTestCase):
    async def test_busy_default_worker_pool_does_not_block_login_or_session(self):
        app = make_client().app
        limiter = to_thread.current_default_thread_limiter()
        limiter.total_tokens = 1
        async with limiter, AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN) as client:
            login = client.post('/api/login', json={'username': USER, 'password': PASSWORD})
            self.assertEqual((await asyncio.wait_for(login, 3)).status_code, 200)
            session = await asyncio.wait_for(client.get('/api/session'), 3)
            self.assertTrue(session.json()['authenticated'])

    async def test_compressed_assets_are_cacheable_but_session_and_html_are_private(self):
        with tempfile.TemporaryDirectory() as dist, patch.dict(os.environ, {'FRONTEND_DIST': dist}):
            assets = Path(dist) / 'assets'
            assets.mkdir()
            (assets / 'index-abcdefgh.js').write_text('x' * 4096)
            (Path(dist) / 'index.html').write_text('index')
            async with AsyncClient(transport=ASGITransport(app=make_client().app), base_url=ORIGIN) as client:
                asset = await client.get('/assets/index-abcdefgh.js', headers={'Accept-Encoding': 'gzip'})
                self.assertEqual(asset.headers['content-encoding'], 'gzip')
                self.assertIn('immutable', asset.headers['cache-control'])
                for path in ('/', '/api/session', '/assets/missing.js'):
                    self.assertEqual((await client.get(path)).headers['cache-control'], 'no-store')


class AuthDisabled(unittest.TestCase):
    """State without sign-in (the existing tests build it this way) keeps working unchanged."""

    def test_api_is_open_and_session_says_so(self):
        client = make_client(enabled=False)
        self.assertEqual(client.get('/api/datasources', headers={'host': HOST}).status_code, 200)
        body = client.get('/api/session', headers={'host': HOST}).json()
        self.assertEqual(body, {'enabled': False, 'authenticated': True, 'user': None})
        self.assertEqual(client.post('/api/login', json={'username': USER, 'password': PASSWORD},
                                     headers={'host': HOST}).status_code, 400)


if __name__ == '__main__':
    unittest.main()
