"""Parity check: the FastAPI app must answer exactly like the stdlib Handler in app-v2.py.

Both servers get the same fake clients, so no Run:ai, kubectl or Loki is needed. Requires
requirements-dev.txt (FastAPI's TestClient uses httpx).

Run from v2/backend:  python3 -m unittest discover -s tests -v
"""
import json
import runpy
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from api import REPO_ROOT
from dashboard_core.kube_types import KubeError  # noqa: E402
from api.state import State  # noqa: E402

# Only the parity suite needs the standalone HTTP handler.
Handler = runpy.run_path(str(REPO_ROOT / 'app-v2.py'))['Handler']
HOST = '127.0.0.1:8088'


class FakeKube:
    def __init__(self, tag):
        self.tag = tag

    def snapshot(self):
        return {'cluster': self.tag, 'pods': 3}

    def namespace_names(self):
        return ['runai', 'monitoring']

    def pod_detail(self, namespace, name):
        if name == 'missing':
            raise KubeError('pod not found')
        return {'namespace': namespace, 'name': name}

    def gpu_devices(self):
        return [{'gpu': 0, 'util': 42}]

    def workloads_health(self, namespaces, thresholds):
        return {'namespaces': list(namespaces), 'thresholds': thresholds}

    def storage(self):
        return {'disks': []}

    def availability(self, days, level):
        return {'days': days, 'level': level}


class FakeRunai:
    def __init__(self, fail=False):
        self.fail = fail

    def metrics(self, projects):
        return {'projects': sorted(projects) if projects else None}

    def workloads(self, projects):
        if self.fail:
            raise URLError('connection refused')
        return [{'name': 'w1', 'projects': sorted(projects) if projects else None}]


class FakeLoki:
    def query(self, ns_prefix, text='', minutes=60, limit=300, exact=False, pod=None, cluster=None):
        if ns_prefix and ns_prefix.startswith('bad'):
            raise ValueError('invalid namespace')
        return {'namespace': ns_prefix or '*', 'text': text, 'limit': limit, 'exact': exact,
                'pod': pod, 'cluster': cluster, 'windowMinutes': minutes}


class FakeInsights:
    def report(self, view, loki_cluster, ns_prefix, text, exact, limit):
        return {'view': view, 'cluster': loki_cluster, 'namespace': ns_prefix, 'text': text,
                'exact': exact, 'limit': limit}


class FakeConfig:
    error = None

    def namespaces(self, view):
        return ['runai', 'monitoring'] if view == 'downstream' else []

    def thresholds(self):
        return {'restartWarnAt': 3}


def make_state(allowed=None, fail_runai=False):
    down, up = FakeKube('downstream'), FakeKube('upstream')
    return State(
        api=FakeRunai(fail=fail_runai),
        projects=None,
        kube=down,
        kube_views={'downstream': down, 'upstream': up},
        dash_config=FakeConfig(),
        loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
        loki=FakeLoki(),
        insights=FakeInsights(),
        allowed_hosts=allowed or {HOST},
    )


def legacy_server(state):
    """Runs the stdlib Handler with the same attributes app-v2.py's main() sets on its server."""
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    for key, value in vars(state).items():
        setattr(server, key, value)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def legacy_get(server, path, host=HOST):
    url = 'http://127.0.0.1:%d%s' % (server.server_address[1], path)
    try:
        with urlopen(Request(url, headers={'Host': host}), timeout=10) as r:
            return r.status, r.read()
    except HTTPError as e:
        try:
            return e.code, e.read()
        finally:
            e.close()


def body_of(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


PATHS = [
    '/',
    '/api/gpu',
    '/api/pod?cluster=downstream&namespace=runai&name=p1',
    '/api/pod?cluster=downstream&namespace=runai&name=missing',
    '/api/pod?cluster=nowhere&namespace=runai&name=p1',
    '/api/pod?namespace=Bad_Name&name=p1',
    '/api/logs?namespace=runai&q=error&exact=1&limit=500&cluster=downstream',
    '/api/logs?namespace=__all__&cluster=upstream',
    '/api/logs?namespace=runai&pod=BAD!',
    '/api/logs?namespace=runai&pod=p1',
    '/api/logs?namespace=__all__&pod=p1',
    '/api/logs?namespace=runai&limit=abc',
    '/api/logs?namespace=',
    '/api/logs?namespace=bad-ns',
    '/api/log-insights?namespace=runai&q=err&exact=1&limit=500&cluster=upstream',
    '/api/log-insights?namespace=__all__&cluster=nowhere',
    '/api/kubernetes',
    '/api/kubernetes?cluster=upstream',
    '/api/kubernetes?cluster=nowhere',
    '/api/namespaces?cluster=upstream',
    '/api/workloads-health',
    '/api/workloads-health?cluster=upstream',
    '/api/storage?cluster=downstream',
    '/api/metrics',
    '/api/availability?cluster=downstream&days=35&level=vm',
    '/api/availability?days=abc',
    '/api/availability?level=bogus',
    '/api/availability?days=7&level=kubernetes',
    '/api/workloads',
    '/api/does-not-exist',
]


class Parity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        state = make_state()
        cls.server = legacy_server(state)
        cls.client = TestClient(create_app(state))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_log_windows_are_forwarded_and_cached_separately(self):
        for minutes in (5, 15, 60, 5):
            response = self.client.get('/api/logs', params={'minutes': minutes}, headers={'host': HOST})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['windowMinutes'], minutes)

    def test_every_route_matches_the_legacy_handler(self):
        for path in PATHS:
            with self.subTest(path=path):
                legacy_status, legacy_raw = legacy_get(self.server, path)
                response = self.client.get(path, headers={'Host': HOST})
                self.assertEqual(response.status_code, legacy_status)
                if path == '/api/does-not-exist':
                    continue  # both return 404; the bodies differ by design (HTML vs JSON)
                if path == '/':
                    self.assertEqual(response.text.encode(), legacy_raw)
                else:
                    self.assertEqual(response.json(), body_of(legacy_raw))

    def test_foreign_host_is_refused_by_both(self):
        legacy_status, _ = legacy_get(self.server, '/api/gpu', host='evil.example.com')
        response = self.client.get('/api/gpu', headers={'Host': 'evil.example.com'})
        self.assertEqual(legacy_status, 403)
        self.assertEqual(response.status_code, 403)

    def test_security_headers_are_sent(self):
        response = self.client.get('/api/gpu', headers={'Host': HOST})
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
        self.assertIn("frame-ancestors 'none'", response.headers['content-security-policy'])


class RunaiDown(unittest.TestCase):
    def test_workloads_error_message_matches_legacy(self):
        state = make_state(fail_runai=True)
        server = legacy_server(state)
        try:
            legacy_status, legacy_raw = legacy_get(server, '/api/workloads')
        finally:
            server.shutdown()
            server.server_close()
        response = TestClient(create_app(state)).get('/api/workloads', headers={'Host': HOST})
        self.assertEqual(response.status_code, legacy_status)
        self.assertEqual(response.json(), body_of(legacy_raw))
        self.assertIn('Cannot reach Run:ai', response.json()['error'])


if __name__ == '__main__':
    unittest.main()
