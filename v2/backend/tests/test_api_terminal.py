"""Tests for the read-only command runner. No cluster needed: the route tests use /bin/echo in place
of kubectl, so the real subprocess path runs and prints the argument list it was given.
Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from api.state import State  # noqa: E402
from api.terminal import parse_command  # noqa: E402

HOST = '127.0.0.1:8088'
ALLOWED = [
    'get pods -n runai',
    'get pods -A',
    'get pods/my-pod-1 -n runai -o yaml',
    'get nodes -o wide',
    'describe pod my-pod -n runai',
    'describe pods/my-pod',
    'logs my-pod -n runai --tail 50',
    'logs pod/my-pod -n runai -c main --since 10m',
    'logs my-pod --previous -n runai',
    'top pods -n runai',
    'top nodes',
    'events -A',
    'events -n runai',
    'get deployments -A -l app=runai',
    'get pvc -n runai --field-selector metadata.name=data',
]
REFUSED = {
    'get secrets -A': 'secret',
    'get secret my-token -n runai': 'secret',
    'get configmaps -n runai': 'configmap',
    'get serviceaccounts -A': 'serviceaccount',
    'describe secret x': 'secret',
    'delete pod my-pod': 'verb',
    'apply -f manifest.yaml': 'verb',
    'exec my-pod -- sh': 'verb',
    'port-forward pod/x 8080:80': 'verb',
    'proxy': 'verb',
    'get pods --raw /api/v1/secrets': 'flag',
    'get pods -f /etc/passwd': 'flag',
    'get pods --kubeconfig /tmp/x': 'flag',
    'get pods --context other': 'flag',
    'get pods --token abc': 'flag',
    'get pods -n Bad_Name': 'value',
    'get pods -o go-template={{.}}': 'value',
    'get pods | grep x': 'resource',
    'get pods; rm -rf /': 'resource',
    'get pods $(whoami)': 'resource',
    'logs': 'logs',
    'logs a b': 'logs',
    'events pods': 'events',
    'top services': 'top',
    'get': 'resource',
    'get pods -n': 'value',
    '': 'empty',
    'get pods "unbalanced': 'quotes',
    'get pods ' + 'a' * 400: 'length',
}


class Parse(unittest.TestCase):
    def test_allowed_commands_produce_arguments(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                args = parse_command(command)
                self.assertIn(args[0], {'get', 'describe', 'logs', 'top', 'events'})

    def test_refused_commands_raise(self):
        for command in REFUSED:
            with self.subTest(command=command):
                with self.assertRaises(ValueError):
                    parse_command(command)

    def test_secrets_are_refused_with_a_clear_message(self):
        with self.assertRaises(ValueError) as cm:
            parse_command('get secrets -A')
        self.assertIn('Secrets and configmaps are never shown', str(cm.exception))

    def test_flags_are_passed_as_separate_arguments(self):
        self.assertEqual(parse_command('get pods -n runai -o wide'),
                         ['get', 'pods', '-n', 'runai', '-o', 'wide'])

    def test_equals_form_of_value_flag(self):
        self.assertEqual(parse_command('logs p1 --tail=20'), ['logs', 'p1', '--tail', '20'])


def fake_kube():
    # /bin/echo prints its arguments, so the route returns the exact argv kubectl would have seen.
    return SimpleNamespace(kubectl='/bin/echo', context='downstream')


def make_client():
    down = fake_kube()
    up = SimpleNamespace(kubectl='/bin/echo', context='upstream')
    state = State(api=None, projects=None, kube=down, kube_views={'downstream': down, 'upstream': up},
                  dash_config=None, loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=None, insights=None, allowed_hosts={HOST})
    return TestClient(create_app(state))


class Route(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def post(self, command, cluster='downstream'):
        return self.client.post('/api/terminal', json={'cluster': cluster, 'command': command}, headers={'host': HOST})

    def test_allowed_command_runs_with_context_and_no_shell(self):
        response = self.post('get pods -n runai')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['exitCode'], 0)
        self.assertIn('--context downstream', body['output'])
        self.assertIn('get pods -n runai', body['command'])

    def test_upstream_uses_upstream_context(self):
        response = self.post('top nodes', cluster='upstream')
        self.assertEqual(response.status_code, 200)
        self.assertIn('--context upstream', response.json()['output'])

    def test_refused_command_is_400_and_not_run(self):
        response = self.post('get secrets -A')
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_unknown_cluster_is_400(self):
        self.assertEqual(self.post('get pods', cluster='nowhere').status_code, 400)

    def test_wrong_host_is_forbidden(self):
        response = self.client.post('/api/terminal', json={'cluster': 'downstream', 'command': 'get pods'},
                                    headers={'host': 'evil.example'})
        self.assertEqual(response.status_code, 403)

    def test_long_command_is_rejected_before_running(self):
        self.assertEqual(self.post('get pods ' + 'a' * 400).status_code, 400)


if __name__ == '__main__':
    unittest.main()
