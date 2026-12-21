"""Offline smoke test for the files used by the React application's Python runtime."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from api import REPO_ROOT


class Runtime(unittest.TestCase):
    def test_api_starts_without_legacy_server_or_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ('v2/backend/api', 'dashboard_core'):
                shutil.copytree(REPO_ROOT / folder, root / folder, ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(REPO_ROOT / 'config', root / 'config')
            dist = root / 'v2/frontend/dist'
            dist.mkdir(parents=True)
            (dist / 'index.html').write_text('React build')
            # Use a fresh interpreter to prevent already-imported modules from hiding missing files.
            result = subprocess.run(
                [sys.executable, '-c', """
from pathlib import Path
from fastapi.testclient import TestClient
from api.__main__ import build_state, create_app
from dashboard_core.config import DASHBOARD_CONFIG_DEFAULT
from dashboard_core.kube_types import qty
assert Path(DASHBOARD_CONFIG_DEFAULT) == Path.cwd().parents[1] / 'config/dashboard.json'
assert qty('1000000u') == 1.0
state = build_state(client='test', secret='test', runai_base_url='https://test.invalid', projects=None,
                    kube_context='downstream', kubectl='kubectl', control_context='upstream',
                    loki_context='upstream', loki_cluster='downstream', control_loki_cluster='local',
                    workload_config=DASHBOARD_CONFIG_DEFAULT, allowed_hosts={'testserver'}, collector_enabled=False)
state.dash_config.get()
assert not state.dash_config.error
with TestClient(create_app(state)) as client:
    assert client.get('/').text == 'React build'
    assert client.get('/api/resources?cluster=unknown').status_code == 400
"""],
                cwd=root / 'v2/backend', env={**os.environ, 'PYTHONPATH': '', 'FRONTEND_DIST': str(dist)},
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
