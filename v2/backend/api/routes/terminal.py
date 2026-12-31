"""Read-only terminal commands and authenticated interactive WebSockets."""
import asyncio

from fastapi import APIRouter, WebSocket
from pydantic import BaseModel, Field

from api import kubectl_session, pod_shell
from api.http import cluster_view, error_response, json_response
from api.state import State
from api.terminal import MAX_COMMAND, run as run_command
from dashboard_core.kube_types import K8S_NAME


class CommandIn(BaseModel):
    cluster: str = Field(default='', max_length=63)
    command: str = Field(default='', max_length=MAX_COMMAND * 4)  # parse_command checks the real length


def terminal_router(state: State) -> APIRouter:
    router = APIRouter()

    @router.post('/api/terminal')
    def terminal(body: CommandIn):
        # Read-only: the command is checked against an allow-list before kubectl runs (api/terminal.py).
        if not state.terminal_enabled:
            return error_response(403, 'Terminal is disabled.')
        view = cluster_view(state, body.cluster)
        if view not in state.kube_views or (state.registrations and view in state.registrations.items):
            return error_response(400, 'Unknown cluster.')
        kube = state.kube_views[view]
        try:
            return json_response(200, run_command(kube.kubectl, kube.context, body.command))
        except ValueError as e:
            return error_response(400, str(e))
        except RuntimeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Command failed. Check kubectl access for this cluster.')

    async def ws_view(websocket, cluster):
        """Checks shared by the WebSocket routes. Returns the cluster view, or None after closing the socket.
        The HTTP Host check does not run for WebSockets, so it is repeated here. Browsers send Origin on
        WebSocket requests, and CORS does not apply to them, so Origin must match too."""
        host = websocket.headers.get('host')
        origin = websocket.headers.get('origin') or ''
        allowed_origins = {'http://' + h for h in state.allowed_hosts} | {'https://' + h for h in state.allowed_hosts}
        if state.auth and state.auth.public_origin:
            allowed_origins = {state.auth.public_origin}
        if host not in state.allowed_hosts or origin not in allowed_origins:
            await websocket.close(code=1008, reason='Forbidden origin.')
            return None
        if state.auth is not None:
            identity = state.auth.identity(websocket.cookies.get(state.auth.cookie))
            if not identity or identity['role'] != 'admin':
                await websocket.close(code=1008, reason='Administrator sign-in required.')
                return None
        targets = websocket.query_params.getlist('cluster')
        if not state.terminal_enabled or len(targets) > 1 or (state.dynamic and targets and not cluster):
            await websocket.close(code=1008, reason='Terminal target unavailable.')
            return None
        view = cluster_view(state, cluster)
        if view not in state.kube_views or (state.registrations and view in state.registrations.items):
            await websocket.close(code=1008, reason='Unknown cluster.')
        return view

    async def serve(websocket, handler, *args):
        if state.auth is None:
            return await handler(websocket, *args)
        session = state.auth.identity(websocket.cookies.get(state.auth.cookie))
        if not session or session['role'] != 'admin':
            return await websocket.close(code=1008)
        task = asyncio.create_task(handler(websocket, *args))
        session['terminals'].add(task)
        try:
            await task
        finally:
            session['terminals'].discard(task)

    @router.websocket('/ws/kubectl')
    async def kubectl_socket(websocket: WebSocket, cluster: str = '', namespace: str = ''):
        view = await ws_view(websocket, cluster)
        if view not in state.kube_views or (state.registrations and view in state.registrations.items):
            return
        if not K8S_NAME.fullmatch(namespace):
            await websocket.close(code=1008, reason='Choose a valid namespace.')
            return
        kube = state.kube_views[view]
        label = 'cluster=%s namespace=%s' % (view, namespace)
        await serve(websocket, kubectl_session.serve, kube.kubectl, kube.context, namespace, label)

    @router.websocket('/ws/pod-shell')
    async def pod_shell_socket(websocket: WebSocket, cluster: str = '', namespace: str = '',
                               pod: str = '', container: str = ''):
        view = await ws_view(websocket, cluster)
        if view not in state.kube_views or (state.registrations and view in state.registrations.items):
            return
        if not (K8S_NAME.fullmatch(namespace) and K8S_NAME.fullmatch(pod)) or (container and not K8S_NAME.fullmatch(container)):
            await websocket.close(code=1008, reason='Namespace, pod and container must be valid Kubernetes names.')
            return
        kube = state.kube_views[view]
        argv = pod_shell.exec_argv(kube.kubectl, kube.context, namespace, pod, container)
        label = 'cluster=%s namespace=%s pod=%s container=%s' % (view, namespace, pod, container or '-')
        await serve(websocket, pod_shell.serve, argv, label)

    return router
