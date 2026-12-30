"""Startup contracts for the React dashboard. No cluster or credentials required."""
import os
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.__main__ import main
from api.app import create_app
from dashboard_core.config import BASE, DASHBOARD_CONFIG_DEFAULT


def startup(*args, env=None):
    settings = {'DASHBOARD_PASSWORD': 'offline-test-password', **(env or {})}
    with patch.dict(os.environ, settings, clear=True), patch('sys.argv', ['api', *args]), \
            patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
            patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')), \
            patch('api.__main__.create_app') as create, patch('api.__main__.uvicorn.run'), \
            redirect_stdout(StringIO()):
        main()
    return create.call_args.args[0] if create.called else None


class LegacyStartup(unittest.TestCase):
    def test_default_clients_and_providers(self):
        state = startup(env={'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture'})
        self.assertEqual(state.api.base, BASE)
        self.assertIs(state.kube, state.kube_views['downstream'])
        self.assertEqual({k: v.context for k, v in state.kube_views.items()},
                         {'downstream': 'downstream', 'upstream': 'upstream'})
        self.assertEqual(state.loki.context, 'upstream')
        self.assertEqual(state.loki_cluster, {'downstream': 'downstream', 'upstream': 'local'})
        self.assertEqual(state.dash_config.path, DASHBOARD_CONFIG_DEFAULT)
        self.assertEqual(state.providers.session_flags(), {})
        self.assertTrue(state.alertmanager_enabled)
        self.assertFalse(state.collector.active())

    def test_contexts_gateway_labels_and_project_overrides(self):
        state = startup('--kube-context', 'cli', '--project', 'new', '--no-collector', env={
            'KUBE_CONTEXT': 'previous', 'CONTROL_CONTEXT': 'control', 'LOKI_CONTEXT': 'gateway',
            'LOKI_CLUSTER': 'workers', 'CONTROL_LOKI_CLUSTER': 'controllers',
            'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture', 'RUNAI_PROJECTS': 'old',
        })
        self.assertEqual(state.kube.context, 'cli')
        self.assertEqual(state.kube_views['upstream'].context, 'control')
        self.assertEqual(state.loki.context, 'gateway')
        self.assertEqual(state.loki_cluster, {'downstream': 'workers', 'upstream': 'controllers'})
        self.assertEqual(state.projects, {'old', 'new'})
        self.assertIsNone(state.collector)

    def test_invalid_legacy_mode_still_rejected(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            startup(env={'DASHBOARD_MODE': 'unsupported'})
        self.assertEqual(error.exception.code, 2)


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
SINGLE = str(EXAMPLES / 'kubernetes-only.yaml')
GPU = str(EXAMPLES / 'kubernetes-gpu.yaml')
DUAL = str(EXAMPLES / 'environments.yaml')
MINIMAL = """version: 1
environment: {id: lab, name: Lab}
clusters:
  - id: primary
    role: compute
    context: lab-context
"""


class Profiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'profile.yaml'

    def test_offline_check_skips_login_and_clients(self):
        with patch('api.__main__.build_state') as build:
            for example in (DUAL, SINGLE, GPU):
                self.assertIsNone(startup('--check-config', '--environment-config', example))
            build.assert_not_called()

    def test_two_roles_separate_routing_from_public_labels(self):
        state = startup('--environment-config', DUAL, env={
            'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture',
            'CONTROL_CONTEXT': 'secret-management-context', 'LOKI_CONTEXT': 'log-gateway',
        })
        self.assertEqual(state.api.base, 'https://runai.example.invalid')
        self.assertIs(state.providers.gpu, state.kube)
        self.assertEqual(state.kube_views['upstream'].context, 'secret-management-context')
        self.assertEqual(state.loki.context, 'log-gateway')
        self.assertEqual(state.loki_cluster, {'downstream': 'downstream', 'upstream': 'local'})
        client = TestClient(create_app(state), base_url='http://127.0.0.1:8088')
        self.assertNotIn('environment', client.get('/api/session').json())
        login = client.post('/api/login', json={'username': 'admin', 'password': 'offline-test-password'})
        restored = client.get('/api/session')
        for response in (login, restored):
            self.assertEqual(response.json()['environment'], {
                'id': 'ai-production', 'name': 'AI Production',
                'clusters': {'downstream': 'GPU workers', 'upstream': 'Management'}})
            self.assertTrue(response.json()['logsEnabled'])
            self.assertTrue(response.json()['alertmanagerEnabled'])
            for private in ('secret-management-context', 'log-gateway', 'fixture', 'example.invalid'):
                self.assertNotIn(private, response.text)

    def test_single_cluster_never_falls_back_to_management_or_loki(self):
        state = startup(env={'ENVIRONMENT_CONFIG_PATH': SINGLE})
        self.assertEqual(state.kube.context, 'lab-context')
        self.assertEqual(list(state.kube_views), ['downstream'])
        self.assertEqual(list(state.promql.clusters), ['cluster-downstream'])
        self.assertIsNone(state.api)
        self.assertIsNone(state.loki)
        self.assertEqual(state.dash_config.namespaces('downstream'), ['default', 'kube-system'])
        self.assertFalse(any(j.name.startswith(('upstream', 'runai')) or 'availability' in j.name
                             or 'logs' in j.name for j in state.collector.jobs))
        client = TestClient(create_app(state), base_url='http://127.0.0.1:8088')
        info = client.post('/api/login', json={'username': 'admin', 'password': 'offline-test-password'}).json()
        self.assertEqual(info['environment']['clusters'], {'downstream': 'Lab cluster'})
        for key in ('gpuEnabled', 'availabilityEnabled', 'logsEnabled', 'runaiEnabled', 'alertmanagerEnabled'):
            self.assertFalse(info[key])
        with patch.object(state.kube, 'snapshot', return_value={'nodes': []}) as snapshot:
            self.assertEqual(client.get('/api/kubernetes?cluster=upstream').status_code, 400)
            snapshot.assert_not_called()
            self.assertEqual(client.get('/api/kubernetes').status_code, 200)
            snapshot.assert_called_once()
        for path in ('logs', 'log-insights', 'gpu', 'availability', 'metrics', 'workloads'):
            self.assertEqual(client.get('/api/' + path).status_code, 503, path)
        with patch('api.routes.alerts.fetch_alerts') as fetch:
            self.assertEqual(client.get('/api/alerts').status_code, 503)
            fetch.assert_not_called()

    def test_provider_and_context_overrides(self):
        state = startup('--environment-config', DUAL, '--kube-context', 'cli', '--no-runai', env={
            'ENVIRONMENT_CONFIG_PATH': SINGLE, 'KUBE_CONTEXT': 'env',
            'GPU_PROVIDER': 'disabled', 'AVAILABILITY_PROVIDER': 'disabled'})
        self.assertIsNone(state.api)
        self.assertIsNone(state.providers.gpu)
        self.assertFalse(state.providers.availability)
        self.assertEqual(state.kube.context, 'cli')
        self.assertIn('upstream', state.kube_views)

    def test_profile_relative_workload_file(self):
        self.path.write_text(MINIMAL + 'workloadConfig: namespaces.json\n')
        (self.path.parent / 'namespaces.json').write_text(
            '{"clusters":{"downstream":{"namespaces":{"training":true}}}}')
        state = startup('--environment-config', str(self.path))
        self.assertEqual(state.dash_config.namespaces('downstream'), ['training'])

    def test_gpu_only_customer_without_runai(self):
        state = startup('--environment-config', GPU)
        self.assertIs(state.kube, state.providers.gpu)
        self.assertEqual(list(state.providers.availability), ['downstream'])
        self.assertIsNone(state.api)
        self.assertIsNone(state.loki)

    def test_cli_and_environment_cannot_bypass_validation(self):
        for flags, env in [
            (['--kube-context', '  '], {}),
            (['--loki-context', 'gateway', '--loki-cluster', 'bad"stream'], {}),
            ([], {'CONTROL_LOKI_CLUSTER': 'unconfigured'}),
            ([], {'COLLECTOR_IDLE_SECONDS': 'nan'}),
            (['--log-ttl', '-1'], {}),
            (['--port', '65536'], {}),
            ([], {'PORT': 'bad'}),
            ([], {'DASHBOARD_MODE': 'runai', 'RUNAI_BASE_URL': 'http://insecure.example'}),
        ]:
            with self.subTest(flags=flags, env=env), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                startup('--environment-config', SINGLE, '--check-config', *flags, env=env)
            self.assertEqual(error.exception.code, 2)

    def test_explicit_workload_config_must_exist(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            startup('--check-config', '--workload-config', str(self.path))
        self.assertEqual(error.exception.code, 2)

    def test_order_independent_roles_and_project_filter(self):
        self.path.write_text("""version: 1
environment: {id: lab, name: Lab}
clusters:
  - {id: control, role: management, context: lab-control}
  - {id: workers, role: compute, context: lab-workers}
integrations:
  runai: {enabled: true, baseUrl: "https://runai.example.invalid/", projects: [ml, dev]}
""")
        state = startup('--environment-config', str(self.path), env={
            'RUNAI_CLIENT_ID': 'fixture', 'RUNAI_CLIENT_SECRET': 'fixture',
        })
        self.assertEqual(state.kube.context, 'lab-workers')
        self.assertEqual(state.kube_views['upstream'].context, 'lab-control')
        self.assertEqual(state.projects, {'ml', 'dev'})
        self.assertEqual(state.api.base, 'https://runai.example.invalid')

    def test_bad_configuration_fails_before_credentials_and_redacts_values(self):
        invalid = [
            '', 'invalid: [sensitive', '!!python/object:sensitive {}', 'version: 1\nversion: 1',
            MINIMAL.replace('version: 1', 'version: 2'), MINIMAL.replace('version: 1', 'version: true'),
            MINIMAL.replace('role: compute', 'role: management'),
            MINIMAL.replace('lab-context', '"   "'),
            MINIMAL + 'defaultCluster: unknown',
            MINIMAL + '  - {id: primary, context: other, role: management}',
            MINIMAL + '  - {id: other, context: other, role: compute}',
            MINIMAL + 'workloadConfig: non-existent.json',
            MINIMAL + 'integrations: {runai: {enabled: true}}',
            MINIMAL + 'integrations: {gpu: auto}',
            MINIMAL + 'integrations: {lokiContext: gateway}',
            MINIMAL + 'integrations: {runai: {baseUrl: "https://user:sensitive@host"}}',
            MINIMAL + 'integrations: {runai: {baseUrl: "http://sensitive"}}',
            MINIMAL + 'integrations: {runai: {clientSecret: sensitive}}',
            MINIMAL + 'unexpected: sensitive',
        ]
        for i, yaml_text in enumerate(invalid):
            self.path.write_text(yaml_text)
            with self.subTest(case=i), redirect_stderr(StringIO()) as stderr, self.assertRaises(SystemExit) as error:
                startup('--environment-config', str(self.path))
            self.assertEqual(error.exception.code, 2)
            self.assertNotIn('sensitive', stderr.getvalue())

    def test_missing_profile_never_silently_selects_legacy_site(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            startup('--environment-config', str(self.path), '--check-config')
        self.assertEqual(error.exception.code, 2)
