"""Offline provider contracts for the React API and collector."""
import os
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api.__main__ import main
from api.app import create_app
from api.collector import build_jobs
from api.providers import Providers
from tests.test_api_collector import HOST, make_state


class ProviderContracts(unittest.TestCase):
    def test_routes_and_jobs_use_injected_clients_and_keep_partial_results(self):
        state = make_state()
        state.projects = {'training'}
        gpu, workloads, metrics, up, down = (Mock() for _ in range(5))
        gpu.gpu_devices.return_value = {'devices': [{'gpu': '0'}], 'errors': {'node2': 'offline'}}
        workloads.workloads.return_value = [{'name': 'job'}]
        metrics.metrics.return_value = {'sections': {'nodes': {}}, 'errors': {'projectQuota': 'stale'}}
        up.availability.return_value = {'warning': 'short retention', 'errors': ['missing samples']}
        down.availability.return_value = {'error': 'query failed'}
        state.provider_override = Providers(gpu=gpu, workloads=workloads, metrics=metrics,
                                            availability={'upstream': up, 'downstream': down})
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            for path, expected in [
                ('gpu', gpu.gpu_devices.return_value), ('metrics', metrics.metrics.return_value),
                ('availability', down.availability.return_value),
                ('availability?cluster=upstream&days=7&level=kubernetes', up.availability.return_value),
            ]:
                response = client.get('/api/' + path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), expected)
            payload = client.get('/api/workloads').json()
            self.assertEqual(payload['scope'], ['training'])
            self.assertEqual(payload['workloads'], workloads.workloads.return_value)
        up.availability.assert_called_once_with(7, 'kubernetes')
        down.availability.assert_called_once_with(35, 'vm')
        jobs = {job.name: job for job in build_jobs(state)}
        for name in ('runai-workloads', 'runai-metrics', 'upstream-availability-vm',
                     'downstream-availability-kubernetes'):
            jobs[name].run()
        up.availability.assert_called_with(30, 'vm')
        down.availability.assert_called_with(30, 'kubernetes')
        for method in (metrics.metrics, workloads.workloads):
            self.assertEqual(method.call_count, 2)
            method.assert_called_with({'training'})

    def test_missing_capabilities_do_not_fall_back_to_another_cluster(self):
        state = make_state()
        state.provider_override = Providers(availability={'downstream': state.kube})
        with TestClient(create_app(state), headers={'Host': HOST}) as client:
            for path in ('metrics', 'workloads', 'gpu', 'availability?cluster=upstream'):
                self.assertEqual(client.get('/api/' + path).status_code, 503)
            self.assertEqual(client.get('/api/availability?cluster=other').status_code, 400)
            self.assertFalse(client.get('/api/session').json()['runaiEnabled'])
            self.assertEqual(client.get('/api/kubernetes?cluster=upstream').status_code, 200)
        self.assertEqual(state.kube.calls, [])
        names = {job.name for job in build_jobs(state)}
        self.assertIn('downstream-availability-vm', names)
        self.assertFalse(any(name.startswith(('upstream-availability', 'runai-')) for name in names))

    @patch.dict(os.environ, {'DASHBOARD_MODE': 'kubernetes', 'GPU_PROVIDER': 'disabled',
                             'AVAILABILITY_PROVIDER': 'disabled'}, clear=True)
    @patch('sys.argv', ['api', '--no-collector'])
    def test_environment_disables_queries_without_prompting_for_runai(self):
        with patch('builtins.input', side_effect=AssertionError('unexpected credential prompt')), \
                patch('getpass.getpass', return_value='offline-test-password'), \
                patch('sys.stdin.isatty', return_value=True), patch('api.__main__.create_app') as create, \
                patch('api.__main__.uvicorn.run'):
            main()
        state = create.call_args.args[0]
        self.assertEqual(state.providers, Providers())
        self.assertIsNotNone(state.auth)
        self.assertEqual(set(state.kube_views), {'upstream', 'downstream'})

    @patch.dict(os.environ, {'GPU_PROVIDER': 'unknown'}, clear=True)
    @patch('sys.argv', ['api'])
    def test_unknown_provider_fails_before_credentials(self):
        with redirect_stderr(StringIO()) as stderr, self.assertRaises(SystemExit) as error:
            main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn('GPU_PROVIDER', stderr.getvalue())
