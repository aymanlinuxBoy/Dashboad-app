"""Compose the dashboard API. Feature routes share one process-local State."""
import os
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from api import REPO_ROOT
from api.auth import COOKIE
from api.http import SECURITY_HEADERS
from api.routes.alert_rules import alert_rules_router
from api.routes.alerts import alerts_router
from api.routes.auth import PUBLIC_API, auth_router
from api.routes.datasources import datasources_router
from api.routes.kubernetes import kubernetes_router
from api.routes.logs import logs_router
from api.routes.monitoring import monitoring_router
from api.routes.node_alerts import node_alerts_router
from api.routes.runai import runai_router
from api.routes.terminal import terminal_router
from api.state import State

# Local fallback for developers running the API without a built React frontend.
LEGACY_PAGE = REPO_ROOT / 'index.html'


def create_app(state: State) -> FastAPI:
    # Docs are off: this app is reachable on the network, and the schema is not needed yet.
    app = FastAPI(title='Run:ai dashboard API', docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def guard(request, call_next):
        # Reject other hostnames, including DNS rebinding to loopback.
        if request.headers.get('host') not in state.allowed_hosts:
            return PlainTextResponse('Forbidden', status_code=403, headers=SECURITY_HEADERS)
        path = request.url.path
        # Every API route needs a session except sign-in and the session check. The page itself and its
        # scripts are public: they hold no data, and the page shows the sign-in form.
        if (state.auth is not None and path.startswith('/api/') and path not in PUBLIC_API
                and not state.auth.valid(request.cookies.get(COOKIE))):
            return JSONResponse({'error': 'Sign in required.'}, status_code=401, headers=SECURITY_HEADERS)
        # Page requests keep the background collector active. Checking its status does not.
        if state.collector is not None and path.startswith('/api/') and path != '/api/collector':
            state.collector.note_request()
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    # FRONTEND_DIST is the React build (Vite's dist/). Unset, the root serves the legacy page.
    dist = os.environ.get('FRONTEND_DIST')
    page = Path(dist) / 'index.html' if dist else LEGACY_PAGE

    @app.get('/')
    def index():
        return Response(content=page.read_bytes(), media_type='text/html; charset=utf-8')

    app.include_router(auth_router(state))
    app.include_router(datasources_router(state))
    app.include_router(kubernetes_router(state))
    app.include_router(logs_router(state))
    app.include_router(monitoring_router(state))
    app.include_router(runai_router(state))
    app.include_router(alerts_router(state))
    app.include_router(alert_rules_router(state))
    app.include_router(node_alerts_router(state))
    app.include_router(terminal_router(state))

    if dist:
        # Mounted last, so every route above wins. Serves /assets and the icons.
        app.mount('/', StaticFiles(directory=dist), name='frontend')

    return app
