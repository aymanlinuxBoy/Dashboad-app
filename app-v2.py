#!/usr/bin/env python3
"""Local-only Run:ai workload viewer. Python 3.9+, no dependencies."""
import argparse
import getpass
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

from dashboard_core.config import BASE, DASHBOARD_CONFIG_DEFAULT, DEFAULT_KUBECTL, DashboardConfig
from dashboard_core.kube_types import K8S_NAME, KubeError
from dashboard_core.kubernetes import Kube
from dashboard_core.log_insights import LogAgent, LogInsights
from dashboard_core.loki import Loki
from dashboard_core.runai import Runai


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _view(self):
        """Cluster view from ?cluster=, default downstream. None if unknown."""
        qs = parse_qs(self.path.split('?', 1)[1]) if '?' in self.path else {}
        name = (qs.get('cluster') or ['downstream'])[0]
        return name if name in self.server.kube_views else None

    def do_GET(self):
        # Reject other hostnames, including DNS rebinding to loopback.
        if self.headers.get('Host') not in self.server.allowed_hosts:
            self.send_error(403)
            return
        path = self.path.split('?', 1)[0]
        if path == '/':
            self.respond(200, (Path(__file__).parent / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        elif path == '/api/gpu':
            try:
                self.respond_json(200, self.server.kube.gpu_devices())
            except Exception:
                self.respond_json(502, {'error': 'GPU data unavailable. Check kubectl access to the gpu-operator namespace.'})
        elif path == '/api/pod':
            qs = parse_qs(self.path.split('?', 1)[1]) if '?' in self.path else {}
            ns = (qs.get('namespace') or [''])[0]
            name = (qs.get('name') or [''])[0]
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            if not (K8S_NAME.fullmatch(ns) and K8S_NAME.fullmatch(name)):
                self.respond_json(400, {'error': 'Pod and namespace names must be valid Kubernetes names.'})
                return
            try:
                self.respond_json(200, self.server.kube_views[view].pod_detail(ns, name))
            except KubeError as e:
                self.respond_json(502, {'error': str(e)})
            except Exception:
                self.respond_json(502, {'error': 'Pod details unavailable. Check kubectl access and that the pod exists.'})
        elif path in ('/api/logs', '/api/log-insights'):
            # namespace=__all__ means every namespace in the selected cluster.
            qs = parse_qs(self.path.split('?', 1)[1]) if '?' in self.path else {}
            ns_prefix = (qs.get('namespace') or ['runai'])[0]
            all_ns = ns_prefix == '__all__'
            text = (qs.get('q') or [''])[0][:200]
            exact = (qs.get('exact') or ['0'])[0] == '1'
            try:
                limit = min(1000, max(50, int((qs.get('limit') or ['300'])[0])))
            except ValueError:
                limit = 300
            try:
                view = self._view()
                if view is None:
                    self.respond_json(400, {'error': 'Unknown cluster.'})
                    return
                pod = (qs.get('pod') or [None])[0]
                if pod is not None and not K8S_NAME.fullmatch(pod):
                    self.respond_json(400, {'error': 'Invalid pod name.'})
                    return
                if pod and all_ns:
                    self.respond_json(400, {'error': 'Choose a namespace to view one pod.'})
                    return
                loki_cluster = self.server.loki_cluster[view]
                if path == '/api/logs':
                    self.respond_json(200, self.server.loki.query(None if all_ns else ns_prefix, text, limit=limit,
                                                                  exact=exact, pod=pod, cluster=loki_cluster))
                else:
                    self.respond_json(200, self.server.insights.report(view, loki_cluster,
                                                                       None if all_ns else ns_prefix,
                                                                       text, exact, limit))
            except ValueError:
                self.respond_json(400, {'error': 'Namespace must be lowercase letters, digits and dashes.'})
            except KubeError as e:
                self.respond_json(502, {'error': str(e)})
            except Exception:
                self.respond_json(502, {'error': 'Log data unavailable. Check kubectl access to the logging stack.'})
        elif path == '/api/kubernetes':
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            try:
                self.respond_json(200, self.server.kube_views[view].snapshot())
            except Exception:
                self.respond_json(502, {'error': 'Kubernetes data unavailable. Check kubectl and the context.'})
        elif path == '/api/namespaces':
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            try:
                self.respond_json(200, self.server.kube_views[view].namespace_names())
            except Exception:
                self.respond_json(502, {'error': 'Namespace list unavailable. Check kubectl access to the cluster.'})
        elif path == '/api/workloads-health':
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            try:
                cfg = self.server.dash_config
                namespaces = cfg.namespaces(view)  # reads the config first, so cfg.error is current
                data = self.server.kube_views[view].workloads_health(namespaces, cfg.thresholds())
                data['configError'] = cfg.error or (
                    None if namespaces else 'No namespaces are enabled for the %s cluster in the config file.' % view)
                self.respond_json(200, data)
            except Exception:
                self.respond_json(502, {'error': 'Workload health unavailable. Check kubectl access to the configured namespaces.'})
        elif path == '/api/storage':
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            try:
                self.respond_json(200, self.server.kube_views[view].storage())
            except Exception:
                self.respond_json(502, {'error': 'Storage data unavailable. Check kubectl access to the monitoring namespace.'})
        elif path == '/api/metrics':
            try:
                self.respond_json(200, self.server.api.metrics(self.server.projects))
            except Exception:
                self.respond_json(502, {'error': 'Metrics unavailable. Check Run:ai connectivity and permissions.'})
        elif path == '/api/availability':
            qs = parse_qs(self.path.split('?', 1)[1]) if '?' in self.path else {}
            view = self._view()
            if view is None:
                self.respond_json(400, {'error': 'Unknown cluster.'})
                return
            try:
                days = int((qs.get('days') or ['35'])[0])
            except ValueError:
                self.respond_json(400, {'error': 'days must be a whole number from 1 to 365.'})
                return
            level = (qs.get('level') or ['vm'])[0]
            if level not in ('vm', 'kubernetes'):
                self.respond_json(400, {'error': 'level must be vm or kubernetes.'})
                return
            try:
                self.respond_json(200, self.server.kube_views[view].availability(days, level))
            except Exception:
                self.respond_json(502, {'error': 'Availability data unavailable. Check kubectl access to the monitoring namespace.'})
        elif path == '/api/workloads':
            try:
                rows = self.server.api.workloads(self.server.projects)
                self.respond_json(200, {'workloads': rows, 'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                       'scope': 'all' if self.server.projects is None else sorted(self.server.projects)})
            except HTTPError as e:
                self.respond_json(502, {'error': 'Run:ai returned HTTP %s. Check credentials and project permissions.' % e.code})
            except (URLError, TimeoutError):
                self.respond_json(502, {'error': 'Cannot reach Run:ai. Check network, DNS and trusted TLS certificates.'})
            except Exception:
                self.respond_json(502, {'error': 'Unexpected Run:ai response. Check the API response format.'})
        else:
            self.send_error(404)

    def respond_json(self, status, data):
        self.respond(status, json.dumps(data).encode(), 'application/json')

    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(body)

def _env_list(name):
    raw = os.environ.get(name)
    return [v.strip() for v in raw.split(',') if v.strip()] if raw else None


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=int(os.environ.get('PORT', 8088)))
    parser.add_argument('--bind-host', default=os.environ.get('BIND_HOST', '127.0.0.1'),
                        help="address to bind the server to (default: 127.0.0.1; use 0.0.0.0 "
                             "when running in a container/pod)")
    parser.add_argument('--allowed-host', action='append', dest='allowed_hosts',
                        default=_env_list('ALLOWED_HOSTS'),
                        help='additional "host:port" value(s) accepted in the Host header '
                             '(repeatable; env ALLOWED_HOSTS is comma-separated). The loopback '
                             'address is always accepted in addition to these.')
    parser.add_argument('--project', action='append', dest='projects',
                        default=_env_list('RUNAI_PROJECTS'),
                        help='Run:ai project name to show (repeatable; env RUNAI_PROJECTS is '
                             'comma-separated). Default: all projects')
    parser.add_argument('--runai-base-url', default=os.environ.get('RUNAI_BASE_URL', BASE),
                        help='Run:ai API base URL')
    parser.add_argument('--kube-context', default=os.environ.get('KUBE_CONTEXT', 'downstream'),
                        help='kubeconfig context for the Run:ai GPU cluster (default: downstream)')
    parser.add_argument('--kubectl', default=os.environ.get('KUBECTL', DEFAULT_KUBECTL), help='path to kubectl')
    parser.add_argument('--loki-context', default=os.environ.get('LOKI_CONTEXT', 'upstream'),
                        help='kubeconfig context whose cluster hosts the Loki gateway (default: upstream)')
    parser.add_argument('--loki-cluster', default=os.environ.get('LOKI_CLUSTER', 'downstream'),
                        help='Loki cluster label for the GPU cluster logs (default: downstream)')
    parser.add_argument('--control-context', default=os.environ.get('CONTROL_CONTEXT', 'upstream'),
                        help='kubeconfig context for the control-plane cluster (default: upstream)')
    parser.add_argument('--control-loki-cluster', default=os.environ.get('CONTROL_LOKI_CLUSTER', 'local'),
                        help='Loki cluster label for the control-plane logs (default: local)')
    parser.add_argument('--workload-config', default=os.environ.get('WORKLOAD_CONFIG_PATH', DASHBOARD_CONFIG_DEFAULT),
                        help='path to the per-cluster namespaces and thresholds JSON for the Kubernetes '
                             'resources tab (default: config/dashboard.json next to app-v2.py, or env '
                             'WORKLOAD_CONFIG_PATH; re-read on change, no restart needed)')
    args = parser.parse_args()
    projects = set(args.projects) if args.projects else None  # None = every project
    client = os.environ.get('RUNAI_CLIENT_ID')
    secret = os.environ.get('RUNAI_CLIENT_SECRET')
    if not client:
        client = input('Run:ai client ID: ').strip()
    if not client:
        raise SystemExit('A client ID is required.')
    if not secret:
        secret = getpass.getpass('Run:ai client secret (hidden): ')
    if not secret:
        raise SystemExit('A client secret is required.')
    # One thread per request, so a slow log query does not hold up the other panels.
    # daemon_threads lets Ctrl+C stop the server without waiting for requests in flight.
    ThreadingHTTPServer.daemon_threads = True
    server = ThreadingHTTPServer((args.bind_host, args.port), Handler)
    server.api = Runai(client, secret, args.runai_base_url)
    server.projects = projects
    server.kube = Kube(args.kubectl, args.kube_context)
    server.kube_views = {'downstream': server.kube, 'upstream': Kube(args.kubectl, args.control_context)}
    server.dash_config = DashboardConfig(args.workload_config)
    server.loki_cluster = {'downstream': args.loki_cluster, 'upstream': args.control_loki_cluster}
    server.loki = Loki(args.kubectl, args.loki_context, args.loki_cluster)
    server.insights = LogInsights(server.loki, LogAgent())
    server.allowed_hosts = {'127.0.0.1:%d' % args.port, 'localhost:%d' % args.port, *(args.allowed_hosts or [])}
    print('Open http://%s:%d — stop with Ctrl+C' % (args.bind_host, args.port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
