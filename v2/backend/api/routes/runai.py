"""Run:ai cluster metrics and project-scoped workload inventory."""
import time
from urllib.error import HTTPError, URLError

from fastapi import APIRouter

from api.http import error_response, json_response
from api.state import State


def runai_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    providers = state.providers

    @router.get('/metrics')
    def metrics(scope: str = 'all'):
        provider = providers.metrics
        if provider is None:
            return error_response(503, 'Run:ai is disabled for this dashboard.')
        if scope not in ('all', 'cluster'):
            return error_response(400, 'Unknown metrics scope.')
        try:
            # An empty selection preserves cluster telemetry and skips all project histories.
            return json_response(200, provider.metrics(set() if scope == 'cluster' else state.projects))
        except Exception:
            return error_response(502, 'Metrics unavailable. Check Run:ai connectivity and permissions.')

    @router.get('/workloads')
    def workloads():
        provider = providers.workloads
        if provider is None:
            return error_response(503, 'Run:ai is disabled for this dashboard.')
        try:
            rows = provider.workloads(state.projects)
            return json_response(200, {
                'workloads': rows,
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'scope': 'all' if state.projects is None else sorted(state.projects),
            })
        except HTTPError as e:  # HTTPError is a URLError, so it must be caught first
            message = 'Run:ai returned HTTP %s' % e.code
            if e.code in (401, 403):
                message += '. Check credentials and project permissions.'
            return error_response(502, message)
        except (URLError, TimeoutError):
            return error_response(502, 'Cannot reach Run:ai. Check network, DNS and trusted TLS certificates.')
        except Exception:
            return error_response(502, 'Unexpected Run:ai response. Check the API response format.')

    return router
