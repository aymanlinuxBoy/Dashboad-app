"""Kubernetes resource browsing, pod inspection and workload health."""
from fastapi import APIRouter

from api import pod_inspection
from api.http import cluster_view, error_response, json_response
from api.resources import deployment_events, resource_yaml, resources as list_resources
from api.state import State
from dashboard_core.kube_types import K8S_NAME, KubeError


def kubernetes_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/pod')
    def pod(namespace: str = '', name: str = '', cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        if not (K8S_NAME.fullmatch(namespace) and K8S_NAME.fullmatch(name)):
            return error_response(400, 'Pod and namespace names must be valid Kubernetes names.')
        try:
            return json_response(200, state.kube_views[view].pod_detail(namespace, name))
        except KubeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Pod details unavailable. Check kubectl access and that the pod exists.')

    @router.get('/pod-inspect')
    def inspect_pod(namespace: str, name: str, cluster: str = '', uid: str = '', section: str = 'details'):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, pod_inspection.inspect(state.kube_views[view], namespace, name, uid, section))
        except ValueError:
            return error_response(400, 'Invalid pod, namespace or section.')
        except KubeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Pod inspection unavailable. Check access and pod identity.')

    @router.get('/resources')
    def resources(cluster: str = '', resource: str = '', namespace: str = '', cursor: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, list_resources(state.kube_views[view], resource, namespace, cursor))
        except ValueError as e:
            return error_response(400, str(e))
        except KubeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Resource data unavailable.')

    @router.get('/deployment-events')
    def deployment_history(namespace: str, name: str, cluster: str = '', uid: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, deployment_events(state.kube_views[view], namespace, name, uid))
        except ValueError:
            return error_response(400, 'Invalid deployment, UID or namespace.')
        except KubeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Deployment events unavailable.')

    @router.get('/resource-yaml')
    def manifest(cluster: str = '', resource: str = '', namespace: str = '', name: str = '', uid: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, resource_yaml(state.kube_views[view], resource, namespace, name, uid))
        except ValueError:
            return error_response(400, 'Invalid resource, name or namespace.')
        except KubeError as e:
            return error_response(502, str(e))
        except Exception:
            return error_response(502, 'Resource YAML unavailable.')

    @router.get('/kubernetes')
    def kubernetes(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            data = state.kube_views[view].snapshot()
            if state.dynamic:
                data = {**data, 'context': view}
            return json_response(200, data)
        except Exception:
            return error_response(502, 'Kubernetes data unavailable. Check kubectl and the context.')

    @router.get('/namespaces')
    def namespaces(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, state.kube_views[view].namespace_names())
        except Exception:
            return error_response(502, 'Namespace list unavailable. Check kubectl access to the cluster.')

    @router.get('/workloads-health')
    def workloads_health(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            cfg = state.dash_config
            enabled = cfg.namespaces(view)  # reads the config first, so cfg.error is current
            data = state.kube_views[view].workloads_health(enabled, cfg.thresholds())
            data = dict(data)
            data['configError'] = cfg.error or (
                None if enabled else 'No namespaces are enabled for the %s cluster in the config file.' % view)
            return json_response(200, data)
        except Exception:
            return error_response(502, 'Workload health unavailable. Check kubectl access to the configured namespaces.')

    return router
