"""Tests for the namespace-scoped kubectl terminal. No cluster needed: the session tests use a fake
kubectl (/bin/echo, or a script that sleeps), so the real pseudo-terminal and WebSocket path runs.
Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from api.app import create_app  # noqa: E402
from api.auth import Auth  # noqa: E402
from api.kubectl_session import build_argv  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'
ORIGIN = 'http://127.0.0.1:8088'
BASE = ['kubectl', '--context', 'downstream', '-n', 'runai']

ALLOWED = [
    'get pods', 'get pods -o wide', 'get pods -o yaml -l app=runai', 'get pods/my-pod-1 -o json',
    'get nodes', 'get deployments', 'get pods -w', 'get pods --sort-by=.metadata.creationTimestamp',
    'describe pod my-pod', 'describe pods/my-pod', 'describe node vmi1',
    'events', 'events -w',
    'logs my-pod', 'logs pod/my-pod --tail 50 -f', 'logs my-pod -c main --since 10m --previous', 'logs -l app=runai',
    'top pods', 'top nodes', 'exec my-pod -- sh', 'exec my-pod -c main -- ls -la /tmp', 'exec my-pod',
    'exec -it my-pod -- bash', 'kubectl get pods',
]
REFUSED = [
    'get pods -n other', 'get pods --namespace other', 'get pods -A', 'get pods --all-namespaces',
    'get pods --context other', 'get pods --kubeconfig /tmp/x', 'get pods --token abc', 'get pods --raw /api',
    'get pods -f /etc/passwd', 'get pods --as admin',
    'delete pod my-pod', 'apply -f x.yaml', 'edit deploy x', 'scale deploy x --replicas=0', 'patch pod x',
    'port-forward pod/x 80:80', 'proxy', 'cp a b', 'rollout restart deploy x',
    'get secrets', 'get secret x', 'describe secret x', 'get configmaps', 'get namespaces', 'get ns',
    'get', 'logs', 'logs a b', 'events pods', 'top services', 'top',
    'exec', 'exec a b -- sh', 'exec -- sh', 'get pods -- sh',
    'get pods -o go-template={{.}}', 'get pods -n', 'logs my-pod --tail abc',
    'get pods "unbalanced', '', '   ', 'get pods ' + 'a' * 700,
]


class Parse(unittest.TestCase):
    def build(self, text):
        return build_argv('kubectl', 'downstream', 'runai', text)

    def test_allowed_commands_are_built(self):
        for text in ALLOWED:
            with self.subTest(text=text):
                argv, _, _ = self.build(text)
                self.assertEqual(argv[:5], BASE)

    def test_refused_commands_raise(self):
        for text in REFUSED:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    self.build(text)

    def test_server_fixes_the_context_and_namespace(self):
        argv, _, _ = build_argv('kubectl', 'upstream', 'monitoring', 'get pods')
        self.assertEqual(argv[:5], ['kubectl', '--context', 'upstream', '-n', 'monitoring'])

    def test_exec_is_interactive_and_the_remote_command_is_not_parsed_for_flags(self):
        argv, interactive, shown = self.build('exec my-pod -c main -- ls -n other -A')
        self.assertTrue(interactive)
        self.assertEqual(argv[5:], ['exec', 'my-pod', '-c', 'main', '-it', '--', 'ls', '-n', 'other', '-A'])
        self.assertNotIn('ls', shown)  # the remote command is not logged

    def test_exec_without_a_command_opens_sh(self):
        argv, _, _ = self.build('exec my-pod')
        self.assertEqual(argv[-3:], ['-it', '--', 'sh'])

    def test_non_streaming_commands_get_a_timeout_and_streams_do_not(self):
        self.assertIn('--request-timeout=20s', self.build('get pods')[0])
        for streaming in ('logs my-pod -f', 'get pods -w', 'exec my-pod'):
            with self.subTest(text=streaming):
                self.assertNotIn('--request-timeout=20s', self.build(streaming)[0])

    def test_secrets_message_is_clear(self):
        with self.assertRaises(ValueError) as cm:
            self.build('get secrets')
        self.assertIn('Secrets and configmaps are never shown', str(cm.exception))


def make_client(kubectl, auth=None):
    kube = SimpleNamespace(kubectl=kubectl, context='downstream')
    state = State(api=None, projects=None, kube=kube, kube_views={'downstream': kube, 'upstream': kube},
                  dash_config=None, loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=None, insights=None, allowed_hosts={HOST}, auth=auth)
    return TestClient(create_app(state))


def collect(ws, until='done', limit=50):
    """Read messages until one of the given type arrives. Returns all messages."""
    seen = []
    for _ in range(limit):
        message = json.loads(ws.receive_text())
        seen.append(message)
        if message['type'] == until:
            break
    return seen


class Session(unittest.TestCase):
    URL = '/ws/kubectl?cluster=downstream&namespace=runai'
    HEADERS = {'origin': ORIGIN, 'host': HOST}

    def test_a_command_runs_with_the_fixed_context_and_namespace(self):
        client = make_client('/bin/echo')
        with client.websocket_connect(self.URL, headers=self.HEADERS) as ws:
            ws.send_text(json.dumps({'type': 'run', 'command': 'get pods'}))
            messages = collect(ws)
        text = ''.join(m.get('data', '') for m in messages if m['type'] == 'output')
        self.assertIn('--context downstream -n runai', text)
        self.assertIn('get pods', text)
        self.assertEqual(messages[-1], {'type': 'done', 'exitCode': 0})

    def test_a_refused_command_reports_an_error_and_never_runs(self):
        client = make_client('/bin/echo')
        with client.websocket_connect(self.URL, headers=self.HEADERS) as ws:
            ws.send_text(json.dumps({'type': 'run', 'command': 'get pods -n kube-system'}))
            messages = collect(ws)
        self.assertEqual(messages[0]['type'], 'error')
        self.assertEqual(messages[-1], {'type': 'done', 'exitCode': 2})
        self.assertFalse(any(m['type'] == 'output' for m in messages))

    def test_several_commands_run_one_after_another(self):
        client = make_client('/bin/echo')
        with client.websocket_connect(self.URL, headers=self.HEADERS) as ws:
            for command in ('get pods', 'events', 'top nodes'):
                ws.send_text(json.dumps({'type': 'run', 'command': command}))
                messages = collect(ws)
                self.assertEqual(messages[-1]['exitCode'], 0)

    def test_interrupt_stops_a_long_running_command(self):
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, 'fake-kubectl')
            Path(script).write_text('#!/bin/sh\nexec sleep 30\n')
            os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
            client = make_client(script)
            with client.websocket_connect(self.URL, headers=self.HEADERS) as ws:
                ws.send_text(json.dumps({'type': 'run', 'command': 'logs my-pod -f'}))
                time.sleep(0.5)
                started = time.time()
                ws.send_text(json.dumps({'type': 'input', 'data': '\x03'}))  # Ctrl+C on a non-terminal command
                messages = collect(ws)
                self.assertLess(time.time() - started, 10)
                self.assertNotEqual(messages[-1]['exitCode'], 0)

    def test_a_second_command_while_one_runs_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, 'fake-kubectl')
            Path(script).write_text('#!/bin/sh\nexec sleep 30\n')
            os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
            client = make_client(script)
            with client.websocket_connect(self.URL, headers=self.HEADERS) as ws:
                ws.send_text(json.dumps({'type': 'run', 'command': 'logs my-pod -f'}))
                time.sleep(0.3)
                ws.send_text(json.dumps({'type': 'run', 'command': 'get pods'}))
                message = json.loads(ws.receive_text())
                self.assertEqual(message['type'], 'error')
                self.assertIn('already running', message['message'])
                ws.send_text(json.dumps({'type': 'interrupt'}))
                collect(ws)

    def test_wrong_origin_is_refused(self):
        client = make_client('/bin/echo')
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect(self.URL, headers={'origin': 'http://evil.example', 'host': HOST}):
                pass

    def test_invalid_namespace_is_refused(self):
        client = make_client('/bin/echo')
        for namespace in ('Bad_Name', '', 'a;b'):
            with self.subTest(namespace=namespace):
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect('/ws/kubectl?cluster=downstream&namespace=' + namespace,
                                                  headers=self.HEADERS):
                        pass

    def test_unknown_cluster_is_refused(self):
        client = make_client('/bin/echo')
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect('/ws/kubectl?cluster=nowhere&namespace=runai', headers=self.HEADERS):
                pass

    def test_sign_in_is_required_when_enabled(self):
        client = make_client('/bin/echo', auth=Auth('admin', 'a-long-test-password'))
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect(self.URL, headers=self.HEADERS):
                pass


if __name__ == '__main__':
    unittest.main()
