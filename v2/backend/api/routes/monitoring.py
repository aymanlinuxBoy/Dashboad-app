"""GPU devices, storage, network, disk health, availability and collector status."""
from fastapi import APIRouter

from api.disk_health import build_disk_health
from api.http import cluster_view, error_response, json_response
from api.network import build_network
from api.state import State


def monitoring_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    providers = state.providers

    @router.get('/gpu')
    def gpu(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        provider = providers.gpu if view == state.registry.default else None
        if state.dynamic and view in state.gpu_clusters:
            provider = state.kube_views[view]
        if provider is None:
            return error_response(503, 'GPU inventory is disabled for this dashboard.')
        try:
            return json_response(200, provider.gpu_devices())
        except Exception:
            return error_response(502, 'GPU data unavailable. Check kubectl access to the gpu-operator namespace.')

    @router.get('/storage')
    def storage(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, state.kube_views[view].storage())
        except Exception:
            return error_response(502, 'Storage data unavailable. Check kubectl access to the monitoring namespace.')

    @router.get('/node-network')
    def node_network(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        # NIC state, bonds, throughput, errors and ICMP latency per node, from Prometheus only.
        try:
            return json_response(200, state.network_cache.get_or_compute(
                ('node-network', view), 25, lambda: build_network(state.kube_views[view]._prom)))
        except Exception:
            return error_response(502, 'Node network data unavailable. Check Prometheus access from the monitoring namespace.')

    @router.get('/disk-health')
    def disk_health(cluster: str = ''):
        # Filesystem space, inodes, read/write latency, queue depth and iowait for the chosen cluster.
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, state.disk_cache.get_or_compute(
                'disk-health:' + view, 25, lambda: build_disk_health(state.kube_views[view]._prom)))
        except Exception:
            return error_response(502, 'Disk health data unavailable. Check Prometheus access from the monitoring namespace.')

    @router.get('/availability')
    def availability(cluster: str = '', days: str = '', level: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            days_n = int(days or '35')
        except ValueError:
            return error_response(400, 'days must be a whole number from 1 to 365.')
        level_name = level or 'vm'
        if level_name not in ('vm', 'kubernetes'):
            return error_response(400, 'level must be vm or kubernetes.')
        provider = providers.availability.get(view)
        if provider is None:
            return error_response(503, 'Availability is disabled for this cluster.')
        try:
            return json_response(200, provider.availability(days_n, level_name))
        except Exception:
            return error_response(502, 'Availability data unavailable. Check kubectl access to the monitoring namespace.')

    @router.get('/collector')
    def collector_status():
        if state.collector is None:
            return json_response(200, {'enabled': False})
        return json_response(200, {'enabled': True, **state.collector.status()})

    return router
