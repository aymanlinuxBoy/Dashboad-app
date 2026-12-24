"""Run:ai cluster metrics and project-scoped workload inventory."""
import time
from urllib.error import HTTPError, URLError

from fastapi import APIRouter

from api.http import error_response, json_response
from api.state import State


def runai_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/metrics')
    def metrics():
        if state.api is None:
            return error_response(503, 'Run:ai is disabled for this dashboard.')
        try:
            return json_response(200, state.api.metrics(state.projects))
        except Exception:
            return error_response(502, 'Metrics unavailable. Check Run:ai connectivity and permissions.')

    @router.get('/workloads')
    def workloads():
        if state.api is None:
            return error_response(503, 'Run:ai is disabled for this dashboard.')
        try:
            rows = state.api.workloads(state.projects)
            return json_response(200, {
                'workloads': rows,
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'scope': 'all' if state.projects is None else sorted(state.projects),
            })
        except HTTPError as e:  # HTTPError is a URLError, so it must be caught first
            return error_response(502, 'Run:ai returned HTTP %s. Check credentials and project permissions.' % e.code)
        except (URLError, TimeoutError):
            return error_response(502, 'Cannot reach Run:ai. Check network, DNS and trusted TLS certificates.')
        except Exception:
            return error_response(502, 'Unexpected Run:ai response. Check the API response format.')

    return router
