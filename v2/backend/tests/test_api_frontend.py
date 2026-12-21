"""Tests for serving the React build when FRONTEND_DIST is set. No cluster or Run:ai needed.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from tests.test_api_datasources import HOST, make_state  # noqa: E402


class Frontend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        dist = Path(self.tmp.name)
        (dist / 'assets').mkdir()
        (dist / 'index.html').write_text('<!doctype html><title>react build</title>', encoding='utf-8')
        (dist / 'assets' / 'app.js').write_text('console.log(1)', encoding='utf-8')
        (dist / 'favicon.svg').write_text('<svg/>', encoding='utf-8')
        os.environ['FRONTEND_DIST'] = self.tmp.name
        self.client = TestClient(create_app(make_state()))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.environ.pop, 'FRONTEND_DIST', None)

    def get(self, path, host=HOST):
        return self.client.get(path, headers={'Host': host})

    def test_root_serves_the_react_build(self):
        response = self.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('react build', response.text)

    def test_assets_and_icons_are_served(self):
        self.assertEqual(self.get('/assets/app.js').text, 'console.log(1)')
        self.assertEqual(self.get('/favicon.svg').status_code, 200)

    def test_api_routes_still_win_over_the_static_mount(self):
        response = self.get('/api/datasources')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'sources': []})

    def test_kubernetes_routes_are_registered_before_static_files(self):
        for path in ('pod', 'pod-inspect', 'resources', 'resource-yaml', 'deployment-events',
                     'kubernetes', 'namespaces', 'workloads-health'):
            with self.subTest(path=path):
                response = self.get(f'/api/{path}?cluster=unknown&namespace=lab&name=web')
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'error': 'Unknown cluster.'})
                self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_static_files_get_the_host_check_and_security_headers(self):
        self.assertEqual(self.get('/assets/app.js', host='evil.example').status_code, 403)
        self.assertEqual(self.get('/', host='evil.example').status_code, 403)
        headers = self.get('/assets/app.js').headers
        self.assertEqual(headers['cache-control'], 'no-store')
        self.assertIn("frame-ancestors 'none'", headers['content-security-policy'])

    def test_paths_cannot_leave_the_build_folder(self):
        secret = Path(self.tmp.name).parent / 'outside-secret.txt'
        secret.write_text('nope', encoding='utf-8')
        self.addCleanup(secret.unlink)
        for path in ('/../outside-secret.txt', '/assets/../../outside-secret.txt', '/%2e%2e/outside-secret.txt'):
            with self.subTest(path=path):
                self.assertNotIn('nope', self.get(path).text)

    def test_unknown_file_is_404(self):
        self.assertEqual(self.get('/assets/missing.js').status_code, 404)


class WithoutFrontendDist(unittest.TestCase):
    def test_root_falls_back_to_the_legacy_page(self):
        os.environ.pop('FRONTEND_DIST', None)
        response = TestClient(create_app(make_state())).get('/', headers={'Host': HOST})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('react build', response.text)


if __name__ == '__main__':
    unittest.main()
