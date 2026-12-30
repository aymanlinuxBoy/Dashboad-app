"""Loki log searches and insights with a smaller sample on timeout."""
from fastapi import APIRouter

from api.cache import logs_cache_key
from api.http import cluster_view, error_response, json_response
from api.loki import LogUnavailable, SMALL_SAMPLE
from api.state import State
from dashboard_core.kube_types import K8S_NAME, KubeError


def _log_query(state: State, kind, namespace, q, exact, limit, cluster, pod, minutes=60):
    # namespace=__all__ means every namespace in the selected cluster.
    ns_prefix = namespace or 'runai'
    all_ns = ns_prefix == '__all__'
    text = (q or '')[:200]
    exact_flag = exact == '1'
    try:
        limit_n = min(1000, max(50, int(limit or '300')))
    except ValueError:
        limit_n = 300
    try:
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        if view not in state.loki_cluster:
            return error_response(503, 'Loki is disabled for this cluster.')
        pod_name = pod or None
        if pod_name is not None and not K8S_NAME.fullmatch(pod_name):
            return error_response(400, 'Invalid pod name.')
        if pod_name and all_ns:
            return error_response(400, 'Choose a namespace to view one pod.')
        loki_cluster = state.loki_cluster[view]
        scope = None if all_ns else ns_prefix

        def fetch(size):
            if kind == 'insights':
                return state.insights.report(view, loki_cluster, scope, text, exact_flag, size)
            key = logs_cache_key(view, loki_cluster, scope, text, exact_flag, size, pod_name, minutes)
            return state.log_cache.get_or_compute(key, state.log_ttl, lambda: state.loki.query(
                scope, text, limit=size, exact=exact_flag,
                pod=pod_name, cluster=loki_cluster, minutes=minutes))

        try:
            return json_response(200, fetch(limit_n))
        except LogUnavailable:
            if limit_n <= SMALL_SAMPLE:
                raise
            # Do not mutate the cached sample or store it under the full-size key.
            data = fetch(SMALL_SAMPLE)
            return json_response(200, {**data, 'warning': (
                f'Loki could not return the full sample. Results use up to {SMALL_SAMPLE} recent lines '
                'before filtering. Retry for the full sample.')})
    except ValueError:
        return error_response(400, 'Namespace must be lowercase letters, digits and dashes.')
    except KubeError as e:
        return error_response(502, str(e))
    except Exception:
        return error_response(502, 'Log data unavailable. Check kubectl access to the logging stack.')


def logs_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/logs')
    def logs(namespace: str = '', q: str = '', exact: str = '', limit: str = '',
             pod: str = '', cluster: str = '', minutes: int = 60):
        if not 1 <= minutes <= 60:
            return error_response(400, 'minutes must be between 1 and 60.')
        return _log_query(state, 'logs', namespace, q, exact, limit, cluster, pod, minutes)

    @router.get('/log-insights')
    def log_insights(namespace: str = '', q: str = '', exact: str = '', limit: str = '',
                     pod: str = '', cluster: str = ''):
        return _log_query(state, 'insights', namespace, q, exact, limit, cluster, pod)

    return router
