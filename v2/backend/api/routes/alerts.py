"""Read active alerts through the application-scoped Alertmanager cache."""
import os

from fastapi import APIRouter

from api.alertmanager import fetch_alerts
from api.cache import TTLCache
from api.http import error_response, json_response
from api.state import State
from dashboard_core.kube_types import KubeError


def alerts_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    alertmanager = os.environ.get('ALERTMANAGER_URL', 'http://kube-prometheus-stack-alertmanager.monitoring.svc:9093').rstrip('/')
    alert_cache = TTLCache(max_entries=1)

    @router.get('/alerts')
    def alerts():
        if not state.alertmanager_enabled:
            return error_response(503, 'Alertmanager is disabled for this dashboard.')
        try:
            return json_response(200, alert_cache.get_or_compute('alerts', 15, lambda: fetch_alerts(state.kube, alertmanager)))
        except (OSError, ValueError, KeyError, TypeError, KubeError):
            return error_response(502, 'Alertmanager unavailable. Check the service address and readiness.')

    return router
