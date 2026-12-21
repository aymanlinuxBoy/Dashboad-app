"""FastAPI app. Each route mirrors Handler.do_GET in app-v2.py: same checks in the same order,
same error messages and status codes, and the same response headers.

Endpoints are plain `def`, not `async def`. The Run:ai and kubectl clients block, and FastAPI runs
`def` endpoints in a thread pool, so one slow call does not stall the others.
"""
import json
import os
import re
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.cache import TTLCache, logs_cache_key
from api.alert_rules import RULES_PATH, RuleError, RuleWriter, add_health
from api.node_alerts import build as build_node_alert, parse_phrase
from api.disk_health import build_disk_health
from api.network import build_network
from api.resources import deployment_events, resource_yaml, resources as list_resources
from api.datasources import DataSourceError, EXPR_MAX, NAME_MAX, URL_MAX
from api.legacy import REPO_ROOT, app_v2
from api.loki import LogUnavailable, SMALL_SAMPLE
from api.terminal import MAX_COMMAND, run as run_command
from api import auth as auth_module
from api import kubectl_session, pod_shell
from api import pod_inspection

# Until the React build replaces it, the root serves the existing page from the repository root.
LEGACY_PAGE = REPO_ROOT / 'index.html'
K8S_NAME = app_v2.K8S_NAME
KubeError = app_v2.KubeError

SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; connect-src 'self'",
}


DS_ID = re.compile(r'ds-[0-9a-f]{8}')


class DataSourceIn(BaseModel):
    name: str = Field(max_length=NAME_MAX * 4)  # the store checks the trimmed length
    url: str = Field(max_length=URL_MAX * 4)


class AlertRuleIn(BaseModel):
    alert: str = Field(max_length=80)
    expr: str = Field(max_length=600)
    for_: str = Field(alias='for', max_length=10)
    severity: str = Field(max_length=10)
    summary: str = Field(default='', max_length=300)


class NodeAlertIn(BaseModel):
    node: str = Field(max_length=80)
    metric: str = Field(max_length=10)
    operator: str = Field(default='>', max_length=1)
    threshold: int | None = None
    for_: str = Field(default='5m', alias='for', max_length=10)
    severity: str = Field(default='warning', max_length=10)
    preview: bool = False


class PhraseIn(BaseModel):
    text: str = Field(max_length=400)


PUBLIC_API = {'/api/login', '/api/session'}


class LoginIn(BaseModel):
    username: str = Field(default='', max_length=64)
    password: str = Field(default='', max_length=256)


class CommandIn(BaseModel):
    cluster: str = Field(default='downstream', max_length=16)
    command: str = Field(default='', max_length=MAX_COMMAND * 4)  # parse_command checks the real length


class QueryIn(BaseModel):
    datasource: str = Field(max_length=32)
    expr: str = Field(max_length=EXPR_MAX * 4)
    minutes: int = 60
    step: int = 60


def _json(status, data):
    return JSONResponse(status_code=status, content=data)


def _error(status, message):
    return JSONResponse(status_code=status, content={'error': message})


def _view(state, cluster):
    """Cluster view from ?cluster=, default downstream. None if unknown."""
    name = cluster or 'downstream'
    return name if name in state.kube_views else None


def _log_query(state, kind, namespace, q, exact, limit, cluster, pod, minutes=60):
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
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        pod_name = pod or None
        if pod_name is not None and not K8S_NAME.fullmatch(pod_name):
            return _error(400, 'Invalid pod name.')
        if pod_name and all_ns:
            return _error(400, 'Choose a namespace to view one pod.')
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
            return _json(200, fetch(limit_n))
        except LogUnavailable:
            if limit_n <= SMALL_SAMPLE:
                raise
            # Do not mutate the cached sample or store it under the full-size key.
            data = fetch(SMALL_SAMPLE)
            return _json(200, {**data, 'warning': (
                f'Loki could not return the full sample. Results use up to {SMALL_SAMPLE} recent lines '
                'before filtering. Retry for the full sample.')})
    except ValueError:
        return _error(400, 'Namespace must be lowercase letters, digits and dashes.')
    except KubeError as e:
        return _error(502, str(e))
    except Exception:
        return _error(502, 'Log data unavailable. Check kubectl access to the logging stack.')


def create_app(state):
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
                and not state.auth.valid(request.cookies.get(auth_module.COOKIE))):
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

    alertmanager = os.environ.get('ALERTMANAGER_URL', 'http://kube-prometheus-stack-alertmanager.monitoring.svc:9093').rstrip('/')
    alert_cache = TTLCache(max_entries=1)

    def fetch_alerts():
        try:
            with urlopen(alertmanager + '/api/v2/alerts', timeout=8) as response:
                entries = json.load(response)
        except URLError as exc:
            # The default service DNS name only resolves inside Kubernetes.
            if os.environ.get('ALERTMANAGER_URL') or isinstance(exc, HTTPError):
                raise
            entries = json.loads(state.kube._raw_text(
                '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-alertmanager:9093/proxy/api/v2/alerts'))
        if not isinstance(entries, list):
            raise ValueError('Unexpected alert response')
        rows = []
        for entry in entries:
            labels = entry['labels']
            resource = next((labels[k] for k in ('persistentvolumeclaim', 'pod', 'deployment', 'node', 'instance', 'job')
                             if labels.get(k)), '')
            rows.append({'id': entry['fingerprint'], 'name': labels['alertname'],
                         'severity': labels.get('severity', 'unknown'), 'state': entry['status']['state'],
                         'namespace': labels.get('namespace', ''), 'resource': resource,
                         'summary': entry.get('annotations', {}).get('summary', ''), 'startsAt': entry['startsAt']})
        rank = {'critical': 0, 'warning': 1, 'info': 2}
        rows.sort(key=lambda row: (row['state'] != 'active', rank.get(row['severity'], 3), row['name']))
        return {'alerts': rows}

    @app.get('/api/alerts')
    def alerts():
        try:
            return _json(200, alert_cache.get_or_compute('alerts', 15, fetch_alerts))
        except (OSError, ValueError, KeyError, TypeError, KubeError):
            return _error(502, 'Alertmanager unavailable. Check the service address and readiness.')

    @app.get('/api/datasources')
    def list_datasources():
        return _json(200, {'sources': state.datasources.list()})

    @app.post('/api/datasources')
    def add_datasource(body: DataSourceIn):
        try:
            return _json(201, state.datasources.add(body.name, body.url))
        except DataSourceError as e:
            return _error(400, str(e))

    @app.delete('/api/datasources/{source_id}')
    def remove_datasource(source_id: str):
        if not DS_ID.fullmatch(source_id):
            return _error(400, 'Unknown data source.')
        if not state.datasources.remove(source_id):
            return _error(404, 'Unknown data source.')
        return _json(200, {'removed': source_id})

    @app.post('/api/query')
    def promql_query(body: QueryIn):
        try:
            return _json(200, state.promql.query_range(body.datasource, body.expr, body.minutes, body.step))
        except DataSourceError as e:
            return _error(400, str(e))
        except Exception:
            return _error(502, 'Query failed. Check the data source and the expression.')

    @app.get('/api/gpu')
    def gpu():
        try:
            return _json(200, state.kube.gpu_devices())
        except Exception:
            return _error(502, 'GPU data unavailable. Check kubectl access to the gpu-operator namespace.')

    @app.get('/api/pod')
    def pod(namespace: str = '', name: str = '', cluster: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        if not (K8S_NAME.fullmatch(namespace) and K8S_NAME.fullmatch(name)):
            return _error(400, 'Pod and namespace names must be valid Kubernetes names.')
        try:
            return _json(200, state.kube_views[view].pod_detail(namespace, name))
        except KubeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Pod details unavailable. Check kubectl access and that the pod exists.')

    @app.get('/api/pod-inspect')
    def inspect_pod(namespace: str, name: str, cluster: str = '', uid: str = '', section: str = 'details'):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, pod_inspection.inspect(state.kube_views[view], namespace, name, uid, section))
        except ValueError:
            return _error(400, 'Invalid pod, namespace or section.')
        except KubeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Pod inspection unavailable. Check access and pod identity.')

    @app.post('/api/terminal')
    def terminal(body: CommandIn):
        # Read-only: the command is checked against an allow-list before kubectl runs (api/terminal.py).
        view = _view(state, body.cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        kube = state.kube_views[view]
        try:
            return _json(200, run_command(kube.kubectl, kube.context, body.command))
        except ValueError as e:
            return _error(400, str(e))
        except RuntimeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Command failed. Check kubectl access for this cluster.')

    @app.post('/api/login')
    def login(body: LoginIn):
        if state.auth is None:
            return _error(400, 'Sign-in is not enabled.')
        try:
            token = state.auth.login(body.username, body.password)
        except auth_module.Locked:
            return _error(429, 'Too many failed sign-in attempts. Wait a minute and try again.')
        if token is None:
            return _error(401, 'Wrong user name or password.')
        response = JSONResponse({'ok': True, 'user': state.auth.username}, headers=SECURITY_HEADERS)
        # HttpOnly keeps scripts from reading it; SameSite=Strict keeps other sites from sending it.
        response.set_cookie(auth_module.COOKIE, token, httponly=True, samesite='strict', path='/')
        return response

    @app.get('/api/session')
    def session(request: Request):
        enabled = state.auth is not None
        signed_in = enabled and state.auth.valid(request.cookies.get(auth_module.COOKIE))
        return _json(200, {'enabled': enabled, 'authenticated': bool(signed_in or not enabled),
                           'user': state.auth.username if signed_in else None})

    @app.post('/api/logout')
    def logout(request: Request):
        if state.auth is not None:
            state.auth.logout(request.cookies.get(auth_module.COOKIE))
        response = JSONResponse({'ok': True}, headers=SECURITY_HEADERS)
        response.delete_cookie(auth_module.COOKIE, path='/')
        return response

    async def ws_view(websocket, cluster):
        """Checks shared by the WebSocket routes. Returns the cluster view, or None after closing the socket.
        The HTTP Host check does not run for WebSockets, so it is repeated here. Browsers send Origin on
        WebSocket requests, and CORS does not apply to them, so Origin must match too."""
        host = websocket.headers.get('host')
        origin = websocket.headers.get('origin') or ''
        allowed_origins = {'http://' + h for h in state.allowed_hosts} | {'https://' + h for h in state.allowed_hosts}
        if host not in state.allowed_hosts or origin not in allowed_origins:
            await websocket.close(code=1008, reason='Forbidden origin.')
            return None
        if state.auth is not None and not state.auth.valid(websocket.cookies.get(auth_module.COOKIE)):
            await websocket.close(code=1008, reason='Sign in required.')
            return None
        view = _view(state, cluster)
        if view is None:
            await websocket.close(code=1008, reason='Unknown cluster.')
        return view

    @app.websocket('/ws/kubectl')
    async def kubectl_socket(websocket: WebSocket, cluster: str = '', namespace: str = ''):
        view = await ws_view(websocket, cluster)
        if view is None:
            return
        if not K8S_NAME.fullmatch(namespace):
            await websocket.close(code=1008, reason='Choose a valid namespace.')
            return
        kube = state.kube_views[view]
        label = 'cluster=%s namespace=%s' % (view, namespace)
        await kubectl_session.serve(websocket, kube.kubectl, kube.context, namespace, label)

    @app.websocket('/ws/pod-shell')
    async def pod_shell_socket(websocket: WebSocket, cluster: str = '', namespace: str = '',
                               pod: str = '', container: str = ''):
        view = await ws_view(websocket, cluster)
        if view is None:
            return
        if not (K8S_NAME.fullmatch(namespace) and K8S_NAME.fullmatch(pod)) or (container and not K8S_NAME.fullmatch(container)):
            await websocket.close(code=1008, reason='Namespace, pod and container must be valid Kubernetes names.')
            return
        kube = state.kube_views[view]
        argv = pod_shell.exec_argv(kube.kubectl, kube.context, namespace, pod, container)
        label = 'cluster=%s namespace=%s pod=%s container=%s' % (view, namespace, pod, container or '-')
        await pod_shell.serve(websocket, argv, label)

    @app.get('/api/logs')
    def logs(namespace: str = '', q: str = '', exact: str = '', limit: str = '',
             pod: str = '', cluster: str = '', minutes: int = 60):
        if not 1 <= minutes <= 60:
            return _error(400, 'minutes must be between 1 and 60.')
        return _log_query(state, 'logs', namespace, q, exact, limit, cluster, pod, minutes)

    @app.get('/api/log-insights')
    def log_insights(namespace: str = '', q: str = '', exact: str = '', limit: str = '',
                     pod: str = '', cluster: str = ''):
        return _log_query(state, 'insights', namespace, q, exact, limit, cluster, pod)

    @app.get('/api/resources')
    def resources(cluster: str = '', resource: str = '', namespace: str = '', cursor: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, list_resources(state.kube_views[view], resource, namespace, cursor))
        except ValueError as e:
            return _error(400, str(e))
        except KubeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Resource data unavailable.')

    @app.get('/api/deployment-events')
    def deployment_history(namespace: str, name: str, cluster: str = '', uid: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, deployment_events(state.kube_views[view], namespace, name, uid))
        except ValueError:
            return _error(400, 'Invalid deployment, UID or namespace.')
        except KubeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Deployment events unavailable.')

    @app.get('/api/resource-yaml')
    def manifest(cluster: str = '', resource: str = '', namespace: str = '', name: str = '', uid: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, resource_yaml(state.kube_views[view], resource, namespace, name, uid))
        except ValueError:
            return _error(400, 'Invalid resource, name or namespace.')
        except KubeError as e:
            return _error(502, str(e))
        except Exception:
            return _error(502, 'Resource YAML unavailable.')

    @app.get('/api/kubernetes')
    def kubernetes(cluster: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, state.kube_views[view].snapshot())
        except Exception:
            return _error(502, 'Kubernetes data unavailable. Check kubectl and the context.')

    @app.get('/api/namespaces')
    def namespaces(cluster: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, state.kube_views[view].namespace_names())
        except Exception:
            return _error(502, 'Namespace list unavailable. Check kubectl access to the cluster.')

    @app.get('/api/workloads-health')
    def workloads_health(cluster: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            cfg = state.dash_config
            enabled = cfg.namespaces(view)  # reads the config first, so cfg.error is current
            data = state.kube_views[view].workloads_health(enabled, cfg.thresholds())
            data['configError'] = cfg.error or (
                None if enabled else 'No namespaces are enabled for the %s cluster in the config file.' % view)
            return _json(200, data)
        except Exception:
            return _error(502, 'Workload health unavailable. Check kubectl access to the configured namespaces.')

    @app.get('/api/storage')
    def storage(cluster: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, state.kube_views[view].storage())
        except Exception:
            return _error(502, 'Storage data unavailable. Check kubectl access to the monitoring namespace.')

    @app.get('/api/node-network')
    def node_network():
        # NIC state, bonds, throughput, errors and ICMP latency per node, from Prometheus only.
        try:
            return _json(200, state.network_cache.get_or_compute(
                'node-network', 25, lambda: build_network(state.kube._prom)))
        except Exception:
            return _error(502, 'Node network data unavailable. Check Prometheus access from the monitoring namespace.')

    @app.get('/api/disk-health')
    def disk_health(cluster: str = ''):
        # Filesystem space, inodes, read/write latency, queue depth and iowait for the chosen cluster.
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            return _json(200, state.disk_cache.get_or_compute(
                'disk-health:' + view, 25, lambda: build_disk_health(state.kube_views[view]._prom)))
        except Exception:
            return _error(502, 'Disk health data unavailable. Check Prometheus access from the monitoring namespace.')

    def _rule_writer():
        return RuleWriter(state.kube.kubectl, state.kube.context)

    @app.get('/api/alert-rules')
    def list_alert_rules():
        # Rules the dashboard manages, with the state Prometheus reports for each one.
        try:
            rows = _rule_writer().list()
        except RuleError as e:
            return _error(502, str(e))
        errors = {}
        try:
            prom = json.loads(state.kube._raw_text(RULES_PATH)).get('data', {})
            rows = add_health(rows, prom)
        except Exception:
            errors['health'] = 'Prometheus rule status is not reachable. Rules are listed without state.'
            rows = add_health(rows, {})
        return _json(200, {'rules': rows, 'errors': errors})

    def _node_instances():
        """node name -> exporter instance with port, for example {'vmi3565261': '176.57.189.45:9100'}."""
        data = json.loads(state.kube._raw_text(
            '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?'
            + 'query=node_uname_info'))
        out = {}
        for r in data.get('data', {}).get('result', []):
            name = r['metric'].get('nodename')
            if name and r['metric'].get('instance'):
                out[name] = r['metric']['instance']
        return out

    @app.post('/api/node-alerts/parse')
    def parse_node_alert(body: PhraseIn):
        # Reads a plain sentence into the form's choices. Nothing is created here.
        try:
            return _json(200, {'choices': parse_phrase(body.text)})
        except RuleError as e:
            return _error(400, str(e))

    @app.post('/api/node-alerts')
    def node_alert(body: NodeAlertIn):
        # Plain choices (metric, operator, threshold) become a fixed rule scoped to one node.
        try:
            fields = build_node_alert(_node_instances(), body.node, body.metric, body.operator,
                                      body.threshold, body.for_, body.severity)
        except RuleError as e:
            return _error(400, str(e))
        except Exception:
            return _error(502, 'Node list unavailable. Check Prometheus access from the monitoring namespace.')
        if body.preview:
            return _json(200, {'preview': fields})
        try:
            _rule_writer().create(fields['alert'], fields['expr'], fields['for'], fields['severity'], fields['summary'])
        except RuleError as e:
            return _error(400, str(e))
        return _json(201, {'created': fields['alert']})

    @app.post('/api/alert-rules')
    def create_alert_rule(body: AlertRuleIn):
        try:
            fields = _rule_writer().create(body.alert, body.expr, body.for_, body.severity, body.summary)
        except RuleError as e:
            return _error(400, str(e))
        return _json(201, {'created': fields['alert']})

    @app.delete('/api/alert-rules/{alert}')
    def delete_alert_rule(alert: str):
        try:
            _rule_writer().delete(alert)
        except RuleError as e:
            return _error(400, str(e))
        return _json(200, {'deleted': alert})

    @app.get('/api/metrics')
    def metrics():
        try:
            return _json(200, state.api.metrics(state.projects))
        except Exception:
            return _error(502, 'Metrics unavailable. Check Run:ai connectivity and permissions.')

    @app.get('/api/availability')
    def availability(cluster: str = '', days: str = '', level: str = ''):
        view = _view(state, cluster)
        if view is None:
            return _error(400, 'Unknown cluster.')
        try:
            days_n = int(days or '35')
        except ValueError:
            return _error(400, 'days must be a whole number from 1 to 365.')
        level_name = level or 'vm'
        if level_name not in ('vm', 'kubernetes'):
            return _error(400, 'level must be vm or kubernetes.')
        try:
            return _json(200, state.kube_views[view].availability(days_n, level_name))
        except Exception:
            return _error(502, 'Availability data unavailable. Check kubectl access to the monitoring namespace.')

    @app.get('/api/workloads')
    def workloads():
        try:
            rows = state.api.workloads(state.projects)
            return _json(200, {
                'workloads': rows,
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'scope': 'all' if state.projects is None else sorted(state.projects),
            })
        except HTTPError as e:  # HTTPError is a URLError, so it must be caught first
            return _error(502, 'Run:ai returned HTTP %s. Check credentials and project permissions.' % e.code)
        except (URLError, TimeoutError):
            return _error(502, 'Cannot reach Run:ai. Check network, DNS and trusted TLS certificates.')
        except Exception:
            return _error(502, 'Unexpected Run:ai response. Check the API response format.')

    @app.get('/api/collector')
    def collector_status():
        if state.collector is None:
            return _json(200, {'enabled': False})
        return _json(200, {'enabled': True, **state.collector.status()})

    if dist:
        # Mounted last, so every route above wins. Serves /assets and the icons.
        app.mount('/', StaticFiles(directory=dist), name='frontend')

    return app
