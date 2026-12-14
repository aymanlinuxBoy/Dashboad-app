"""Tests for the pod shell WebSocket. No cluster needed: exec_argv is replaced with /bin/cat, so the
real pseudo-terminal and WebSocket path runs and echoes what the client types.
Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from api import pod_shell  # noqa: E402
from api.app import create_app  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'
ORIGIN = 'http://127.0.0.1:8088'


def make_client():
    kube = SimpleNamespace(kubectl='/bin/cat', context='downstream')
    state = State(api=None, projects=None, kube=kube,
                  kube_views={'downstream': kube, 'upstream': kube},
                  dash_config=None, loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=None, insights=None, allowed_hosts={HOST})
    return TestClient(create_app(state))


ORIGINAL_ARGV = pod_shell.exec_argv


def cat_argv(kubectl, context, namespace, pod, container):
    return [kubectl]  # cat echoes stdin through the pseudo-terminal


class PodShell(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        pod_shell.exec_argv = cat_argv

    def tearDown(self):
        pod_shell.exec_argv = ORIGINAL_ARGV

    def url(self, pod='my-pod', namespace='runai', cluster='downstream', container=''):
        return '/ws/pod-shell?cluster=%s&namespace=%s&pod=%s&container=%s' % (cluster, namespace, pod, container)

    def headers(self, origin=ORIGIN, host=HOST):
        return {'origin': origin, 'host': host}

    def test_typed_input_is_echoed_through_the_terminal(self):
        with self.client.websocket_connect(self.url(), headers=self.headers()) as ws:
            ws.send_text(json.dumps({'type': 'input', 'data': 'hello-pod\n'}))
            seen = ''
            for _ in range(20):
                seen += ws.receive_text()
                if 'hello-pod' in seen:
                    break
            self.assertIn('hello-pod', seen)

    def test_resize_message_is_accepted(self):
        with self.client.websocket_connect(self.url(), headers=self.headers()) as ws:
            ws.send_text(json.dumps({'type': 'resize', 'cols': 120, 'rows': 40}))
            ws.send_text(json.dumps({'type': 'input', 'data': 'ok-after-resize\n'}))
            seen = ''
            for _ in range(20):
                seen += ws.receive_text()
                if 'ok-after-resize' in seen:
                    break
            self.assertIn('ok-after-resize', seen)

    def test_wrong_origin_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(), headers=self.headers(origin='http://evil.example')):
                pass

    def test_missing_origin_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(), headers={'host': HOST}):
                pass

    def test_wrong_host_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(), headers=self.headers(host='evil.example', origin='http://evil.example')):
                pass

    def test_invalid_pod_name_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(pod='Bad_Name'), headers=self.headers()):
                pass

    def test_invalid_container_name_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(container='x;rm'), headers=self.headers()):
                pass

    def test_unknown_cluster_is_refused(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(self.url(cluster='nowhere'), headers=self.headers()):
                pass

    def test_exec_argv_has_no_shell_string_and_checked_values(self):
        argv = ORIGINAL_ARGV('kubectl', 'downstream', 'runai', 'my-pod', 'main')
        self.assertEqual(argv, ['kubectl', '--context', 'downstream', '-n', 'runai', 'exec', '-it', 'my-pod',
                                '-c', 'main', '--', '/bin/sh'])


if __name__ == '__main__':
    unittest.main()
