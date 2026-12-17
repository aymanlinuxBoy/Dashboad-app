#!/usr/bin/env python3
"""Local-only Run:ai workload viewer. Python 3.9+, no dependencies."""
import argparse
import getpass
import json
import math
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.parse import urlencode, parse_qs, quote
import re
from urllib.error import HTTPError, URLError

BASE = 'https://runai-poc-integrant.duckdns.org'

class StaleCache:
    """Shared stale-while-revalidate cache, used by the Run:ai and Kubernetes clients."""

    def _init_cache(self):
        self._swr, self._swr_lock, self._swr_busy = {}, threading.Lock(), set()

    def _cached(self, key, ttl, compute):
        """Stale-while-revalidate cache, one entry per key.

        A fresh entry (younger than ttl seconds) is returned as it is. A stale entry is returned
        at once while one background thread recomputes it, so a page load does not wait on kubectl
        once a value exists. Only the very first load for a key waits. If a background refresh
        fails, the previous value stays in place."""
        entry = self._swr.get(key)
        if entry and time.monotonic() - entry[0] < ttl:
            return entry[1]
        if entry is None:  # nothing cached yet: compute now, this is the only wait
            value = compute()
            with self._swr_lock:
                self._swr[key] = (time.monotonic(), value)
            return value
        with self._swr_lock:
            start = key not in self._swr_busy
            if start:
                self._swr_busy.add(key)
        if start:
            def refresh():
                try:
                    value = compute()
                    with self._swr_lock:
                        self._swr[key] = (time.monotonic(), value)
                except Exception:
                    pass  # keep the previous value; the next request tries again
                finally:
                    with self._swr_lock:
                        self._swr_busy.discard(key)
            threading.Thread(target=refresh, daemon=True).start()
        return entry[1]


class Runai(StaleCache):
    def __init__(self, client_id, secret, base_url=BASE):
        self.client_id, self.secret, self.base = client_id, secret, base_url
        self.token, self.until = None, 0
        self._ids, self._cache = {}, None
        self._init_cache()
        self._auth_lock = threading.Lock()
        self._good = {}  # last successful value per metrics section, shown when a refresh fails
        self._sem = threading.BoundedSemaphore(3)  # at most 3 Run:ai requests at a time

    def authenticate(self):
        body = urlencode({'grant_type': 'client_credentials', 'client_id': self.client_id,
                          'client_secret': self.secret}).encode()
        req = Request(self.base + '/api/v2/token', data=body,
                      headers={'Content-Type': 'application/x-www-form-urlencoded'})
        with urlopen(req, timeout=20) as r:
            data = json.load(r)
        self.token = data['access_token']
        self.until = time.monotonic() + max(1, float(data.get('expires_in', 300)) - 30)

    def _get(self, path):
        for attempt in range(2):
            if not self.token or time.monotonic() >= self.until:
                with self._auth_lock:  # parallel requests must not each fetch a token
                    if not self.token or time.monotonic() >= self.until:
                        self.authenticate()
            req = Request(self.base + path,
                          headers={'Authorization': 'Bearer ' + self.token, 'Accept': 'application/json'})
            try:
                with self._sem, urlopen(req, timeout=20) as r:
                    return json.load(r)
            except HTTPError as e:
                if e.code == 401 and attempt == 0:
                    self.token = None
                    continue
                raise

    def _all_workloads(self, limit=100, max_pages=20):
        """Offset paging. Stops on a short page, an empty page, or a page with no new IDs
        (the last guards against an API that ignores offset and repeats results)."""
        seen, out, offset = set(), [], 0
        for _ in range(max_pages):
            data = self._get('/api/v1/workloads?' + urlencode({'limit': limit, 'offset': offset}))
            rows = data if isinstance(data, list) else data.get('workloads', data.get('items', data.get('data')))
            if not isinstance(rows, list):
                raise ValueError('Unexpected workload response shape')
            new = [w for w in rows if isinstance(w, dict) and w.get('id') not in seen]
            if not new:
                break
            for w in new:
                seen.add(w.get('id'))
                out.append(w)
            if len(rows) < limit:
                break
            offset += len(rows)
        return out

    def workloads(self, projects):
        key = ('workloads', tuple(sorted(projects)) if projects is not None else None)
        return self._cached(key, 30, lambda: self._workloads_now(projects))

    def _workloads_now(self, projects):
        rows = self._all_workloads()
        return [{'id': str(w.get('id') or 'Unknown'), 'name': str(w.get('name') or 'Unknown'),
                 'projectName': str(w.get('projectName') or 'Unknown'), 'phase': str(w.get('phase') or 'Unknown'),
                 'createdAt': w.get('createdAt'),
                 'pendingSeconds': w.get('totalPendingTimeSeconds'),
                 'runningSeconds': w.get('totalRunningTimeSeconds'),
                 'gpuRequested': (w.get('workloadRequestedResources') or {}).get('gpu', {}).get('request')}
                for w in rows if isinstance(w, dict) and (projects is None or w.get('projectName') in projects)]

    WL_TYPES = ('WORKLOADS_COUNT', 'GPU_ALLOCATION', 'IDLE_ALLOCATED_GPUS')
    NODE_TYPES = ('TOTAL_GPUS', 'FREE_GPUS', 'ALLOCATED_GPUS', 'TOTAL_GPU_NODES', 'READY_GPU_NODES',
                  'TOTAL_CPU_CORES', 'USED_CPU_CORES', 'TOTAL_GPU_MEMORY_BYTES', 'USED_GPU_MEMORY_BYTES')

    @staticmethod
    def _num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    def _scalar(self, body):
        try:
            return self._num(body['values'][0]['value'])
        except (KeyError, IndexError, TypeError):
            return None

    def _series(self, body):
        out = {}
        for m in (body or {}).get('measurements', []):
            out[m.get('type')] = [{'t': v.get('timestamp'), 'v': self._num(v.get('value'))}
                                  for v in m.get('values', [])]
        return out

    def _paged(self, path, key, limit=100, max_pages=20):
        seen, out, offset = set(), [], 0
        for _ in range(max_pages):
            data = self._get(path + '?' + urlencode({'limit': limit, 'offset': offset}))
            rows = data if isinstance(data, list) else data.get(key, [])
            new = [r for r in rows if isinstance(r, dict) and r.get('id') not in seen]
            if not new:
                break
            for r in new:
                seen.add(r.get('id'))
                out.append(r)
            if len(rows) < limit:
                break
            offset += len(rows)
        return out

    def _cluster(self):
        if 'clusterObj' not in self._ids:
            clusters = self._get('/api/v1/clusters')
            self._ids['clusterObj'] = clusters[0] if clusters else {}
        return self._ids['clusterObj']

    def _cluster_uuid(self):
        return self._cluster().get('uuid')

    def _gpu_inventory(self):
        uuid = self._cluster_uuid()
        groups, rows = {}, []
        for n in self._paged('/api/v1/nodes', 'nodes'):
            if n.get('clusterUuid') != uuid:
                continue
            g = n.get('gpuInfo') or {}
            gtype = g.get('gpuType') or 'No GPU'
            gcount = int(g.get('gpuCount') or 0)
            mem = g.get('gpuMemoryBytes')
            mem_gib = round(mem / 2**30, 1) if mem else None
            rows.append({'name': n.get('name'), 'status': n.get('status'), 'nodePool': n.get('nodePool'),
                         'gpuType': gtype, 'gpuCount': gcount, 'gpuMemoryGiB': mem_gib})
            grp = groups.setdefault(gtype, {'gpuType': gtype, 'nodes': 0, 'readyNodes': 0, 'gpus': 0,
                                            'gpuMemoryGiB': mem_gib})
            grp['nodes'] += 1
            grp['gpus'] += gcount
            grp['readyNodes'] += n.get('status') == 'Ready'
        return {'byType': sorted(groups.values(), key=lambda g: (-g['gpus'], g['gpuType'])),
                'nodes': sorted(rows, key=lambda r: (r['gpuType'], r['name'] or ''))}

    def _project_id(self, name):
        key = 'project:' + name
        if key not in self._ids:
            found = next((str(p.get('id')) for p in self._paged('/api/v1/org-unit/projects', 'projects')
                          if p.get('name') == name), None)
            self._ids[key] = found
        return self._ids[key]

    def metrics(self, projects):
        key = ('metrics', tuple(sorted(projects)) if projects is not None else None)
        return self._cached(key, 30, lambda: self._metrics_now(projects))

    def _metrics_now(self, projects):
        now = time.time()
        window = {'start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 3600)),
                  'end': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now)), 'numberOfSamples': 12}
        sections, errors = {}, {}

        def run(name, fn):
            try:
                sections[name] = self._good[name] = fn()
                return
            except HTTPError as e:
                errors[name] = 'Run:ai returned HTTP %s' % e.code
            except (URLError, TimeoutError):
                errors[name] = 'Cannot reach Run:ai'
            except Exception:
                errors[name] = 'Unexpected response shape'
            if name in self._good:  # keep the last good value, and say it is stale
                sections[name] = self._good[name]
                errors[name] += ' (showing the last successful value)'

        def workloads():
            out = {t: self._scalar(self._get('/api/v1/workloads/telemetry?' + urlencode({'telemetryType': t})))
                   for t in self.WL_TYPES}
            pend = self._get('/api/v1/workloads/telemetry?' + urlencode({'telemetryType': 'PENDING_TIME_DISTRIBUTION'}))
            out['pendingBuckets'] = [{'bucket': v['groups'][0]['value'], 'count': self._num(v['value'])}
                                     for v in pend.get('values', []) if v.get('groups')]
            return out

        def nodes():
            return {t: self._scalar(self._get('/api/v1/nodes/telemetry?' + urlencode({'telemetryType': t})))
                    for t in self.NODE_TYPES}

        def cluster():
            uuid = self._cluster_uuid()
            q = dict(window, metricType='GPU_UTILIZATION')
            return self._series(self._get('/api/v1/clusters/%s/metrics?%s' % (uuid, urlencode(q))))

        def projects_quota():
            out = {}
            all_projects = self._paged('/api/v1/org-unit/projects', 'projects')
            proj_by_name = {p.get('name'): p for p in all_projects if p.get('name')}
            names = sorted(projects) if projects is not None else sorted(proj_by_name)
            for name in names:
                p = proj_by_name.get(name, {})
                pid = str(p.get('id') or '')
                if not pid:
                    out[name] = {'error': 'project not found'}
                    continue
                # GPU quota is a static config value on the project object, not a time series
                gpu_quota = self._num(p.get('deservedGpus') or p.get('requestedGpu') or p.get('gpuQuota'))
                dept = p.get('departmentName') or p.get('department') or None
                q = dict(window, metricType=['ALLOCATED_GPUS', 'GPU_UTILIZATION', 'GPU_MEMORY_UTILIZATION'])
                series = self._series(self._get('/api/v1/org-unit/projects/%s/metrics?%s'
                                               % (pid, urlencode(q, doseq=True))))
                out[name] = {
                    'gpuQuota': gpu_quota,
                    'department': dept,
                    'ALLOCATED_GPUS': series.get('ALLOCATED_GPUS', []),
                    'GPU_UTILIZATION': series.get('GPU_UTILIZATION', []),
                    'GPU_MEMORY_UTILIZATION': series.get('GPU_MEMORY_UTILIZATION', []),
                }
            return out

        def cluster_info():
            c = self._cluster()
            return {'name': c.get('name'), 'version': c.get('version')}

        # The sections do not depend on each other, so they run in parallel (see KUBECTL_WORKERS).
        jobs = [('cluster', cluster_info), ('gpuNodes', self._gpu_inventory), ('workloads', workloads),
                ('nodes', nodes), ('clusterUtilization', cluster), ('projectQuota', projects_quota)]
        with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
            for f in [pool.submit(run, name, fn) for name, fn in jobs]:
                f.result()
        return {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now)), 'window': window,
                'sections': sections, 'errors': errors}

_UNITS = [('Ki', 1024), ('Mi', 1024**2), ('Gi', 1024**3), ('Ti', 1024**4),
          ('k', 1e3), ('M', 1e6), ('G', 1e9), ('T', 1e12), ('m', 1e-3), ('n', 1e-9)]
DEFAULT_KUBECTL = shutil.which('kubectl') or os.path.expanduser('~/.rd/bin/kubectl')


def qty(s):
    """Parse a Kubernetes quantity ('2101m', '6581Mi', '512M', '4') into a float."""
    if s in (None, ''):
        return 0.0
    s = str(s)
    for suffix, mult in _UNITS:
        if s.endswith(suffix):
            return float(s[:-len(suffix)]) * mult
    return float(s)


K8S_NAME = re.compile(r'[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?')


DCGM_LINE = re.compile(r'^(DCGM_FI_DEV_[A-Z_]+)\{([^}]*)\}\s+(\S+)', re.M)
DCGM_LABEL = re.compile(r'(\w+)="([^"]*)"')


class KubeError(Exception):
    pass


DEFAULT_THRESHOLDS = {'notReadyMinutes': 5, 'recentRestartWindowMinutes': 60, 'restartWarnAt': 3}
# Parallel kubectl calls per page load. Bounded so one refresh never starts dozens of processes.
KUBECTL_WORKERS = 5


DASHBOARD_CONFIG_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config', 'dashboard.json')
CONFIG_CLUSTERS = ('downstream', 'upstream')


def _parse_dashboard_config(text):
    """Parse config/dashboard.json:

        {"clusters": {"downstream": {"namespaces": {"runai": true, "kube-system": false}},
                      "upstream":   {"namespaces": {"monitoring": true}}},
         "thresholds": {"notReadyMinutes": 5, "recentRestartWindowMinutes": 60, "restartWarnAt": 3}}

    Each cluster has its own namespace list, so a namespace that only exists on one cluster is
    not looked up on the other. Any deviation from this shape raises ValueError; the caller keeps
    the last good configuration and reports the reason."""
    data = json.loads(text)  # json.JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError('top level must be an object')
    unknown = set(data) - {'clusters', 'thresholds'}
    if unknown:
        raise ValueError('unknown keys: %s' % ', '.join(sorted(unknown)))
    clusters = data.get('clusters')
    if not isinstance(clusters, dict):
        raise ValueError('"clusters" must be an object')
    parsed_clusters = {}
    for view, body in clusters.items():
        if view not in CONFIG_CLUSTERS:
            raise ValueError('cluster %r must be one of: %s' % (view, ', '.join(CONFIG_CLUSTERS)))
        ns_map = body.get('namespaces') if isinstance(body, dict) else None
        if not isinstance(ns_map, dict):
            raise ValueError('cluster %r needs a "namespaces" object' % view)
        enabled = []
        for name, on in ns_map.items():
            if not K8S_NAME.fullmatch(name):
                raise ValueError('namespace %r is not a valid Kubernetes name' % name)
            if not isinstance(on, bool):
                raise ValueError('namespace %r must be true or false' % name)
            if on:
                enabled.append(name)
        parsed_clusters[view] = {'namespaces': sorted(enabled)}
    thresholds = dict(DEFAULT_THRESHOLDS)
    raw = data.get('thresholds', {})
    if not isinstance(raw, dict):
        raise ValueError('"thresholds" must be an object')
    for key, val in raw.items():
        if key not in DEFAULT_THRESHOLDS:
            raise ValueError('unknown threshold %r' % key)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ValueError('threshold %r must be a whole number of zero or more' % key)
        thresholds[key] = val
    return {'clusters': parsed_clusters, 'thresholds': thresholds}


class DashboardConfig:
    """Re-reads the config file when its modification time changes. A bad edit keeps the last
    good configuration and records why; a missing file records that and keeps the last good
    one. Nothing is silently defaulted, so the reason is always available to show in the UI."""

    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._value = {'clusters': {}, 'thresholds': dict(DEFAULT_THRESHOLDS)}
        self.error = None

    def get(self):
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            self.error = 'no config file at %s' % self.path
            return self._value
        if mtime == self._mtime:
            return self._value
        self._mtime = mtime  # remember this version even if it is invalid, so it isn't re-parsed every request
        try:
            self._value = _parse_dashboard_config(Path(self.path).read_text())
        except (OSError, ValueError) as e:
            self.error = 'invalid config %s: %s' % (self.path, e)
            return self._value
        self.error = None
        return self._value

    def namespaces(self, view):
        return self.get()['clusters'].get(view, {}).get('namespaces', [])

    def thresholds(self):
        return self.get()['thresholds']


class Kube(StaleCache):
    """Read-only Kubernetes access through the user's kubectl and kubeconfig.
    Only 'get' calls are made; access is limited by the kubeconfig's RBAC."""

    def __init__(self, kubectl, context):
        self.kubectl, self.context = kubectl, context
        self._cache = None
        self._init_cache()

    def _run(self, args):
        cmd = [self.kubectl, '--context', self.context, '--request-timeout=15s'] + args
        for attempt in range(2):  # one retry for transient failures
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
            except (OSError, subprocess.TimeoutExpired):
                if attempt == 1:
                    raise KubeError('kubectl did not run or timed out')
                continue
            if p.returncode == 0:
                break
            if attempt == 1:
                # stderr can contain hostnames and paths, so only a category is shown to the browser
                err = p.stderr.lower()
                if 'forbidden' in err or 'unauthorized' in err:
                    raise KubeError('permission denied for this kubeconfig user')
                if any(s in err for s in ('connection refused', 'no such host', 'unable to connect',
                                          'i/o timeout', 'dial tcp')):
                    raise KubeError('cluster unreachable from this Mac')
                raise KubeError('kubectl error (exit %d)' % p.returncode)
        try:
            return json.loads(p.stdout)
        except ValueError:
            raise KubeError('kubectl returned non-JSON output')

    @staticmethod
    def _pct(used, total):
        return round(used / total * 100, 1) if total else None

    def _raw_text(self, path):
        cmd = [self.kubectl, '--context', self.context, '--request-timeout=15s', 'get', '--raw', path]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            raise KubeError('kubectl did not run or timed out')
        if p.returncode != 0:
            raise KubeError('kubectl error on a read-only request (exit %d)' % p.returncode)
        return p.stdout

    def gpu_devices(self):
        """Per-GPU utilization and memory, read from each NVIDIA DCGM exporter pod (read-only)."""
        if getattr(self, '_gpu_cache', None) and time.monotonic() - self._gpu_cache[0] < 25:
            return self._gpu_cache[1]
        errors, devices = {}, {}
        try:
            pods = self._run(['get', 'pods', '-n', 'gpu-operator', '-l', 'app=nvidia-dcgm-exporter',
                              '-o', 'json']).get('items', [])
        except KubeError as e:
            pods, errors['exporters'] = [], str(e)
        for pod in pods:
            if pod.get('status', {}).get('phase') != 'Running':
                continue
            name, node = pod['metadata']['name'], pod.get('spec', {}).get('nodeName')
            try:
                text = self._raw_text('/api/v1/namespaces/gpu-operator/pods/%s:9400/proxy/metrics' % name)
            except KubeError as e:
                errors[node or name] = str(e)
                continue
            for m in DCGM_LINE.finditer(text):
                metric, labels = m.group(1), dict(DCGM_LABEL.findall(m.group(2)))
                try:
                    value = float(m.group(3))
                except ValueError:
                    continue
                dev = devices.setdefault((node, labels.get('gpu')), {
                    'node': node, 'gpu': labels.get('gpu'), 'model': labels.get('modelName'),
                    'utilPct': None, 'fbUsedMiB': None, 'fbFreeMiB': None, 'pod': None, 'namespace': None})
                if metric == 'DCGM_FI_DEV_GPU_UTIL':
                    dev['utilPct'] = value
                elif metric == 'DCGM_FI_DEV_FB_USED':
                    dev['fbUsedMiB'] = value
                elif metric == 'DCGM_FI_DEV_FB_FREE':
                    dev['fbFreeMiB'] = value
                if labels.get('pod'):
                    dev['pod'] = labels['pod']
                if labels.get('namespace'):
                    dev['namespace'] = labels['namespace']
        devs = sorted(devices.values(), key=lambda d: (d['node'] or '', str(d['gpu'])))
        utils = [d['utilPct'] for d in devs if d['utilPct'] is not None]
        result = {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'devices': devs,
                  'avgUtilPct': round(sum(utils) / len(utils), 1) if utils else None, 'errors': errors}
        self._gpu_cache = (time.monotonic(), result)
        return result

    PROM_QUERY = ('/api/v1/namespaces/monitoring/services/'
                  'kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=')

    def _prom(self, expr):
        """Instant query through the Prometheus service proxy (read-only GET)."""
        body = json.loads(self._raw_text(self.PROM_QUERY + quote(expr, safe='')))
        if body.get('status') != 'success':
            raise KubeError('Prometheus query failed')
        return body['data']['result']

    PROM_RANGE = ('/api/v1/namespaces/monitoring/services/'
                  'kube-prometheus-stack-prometheus:9090/proxy/api/v1/query_range?')
    # kube-state-metrics: 1 while the node's Ready condition is true, 0 otherwise.
    READY_EXPR = 'kube_node_status_condition{condition="Ready",status="true"}'
    RETENTION_UNITS = {'ms': 0.001, 's': 1, 'm': 60, 'h': 3600, 'd': 86400, 'w': 604800, 'y': 31536000}

    def _prom_range(self, expr, start, end, step):
        """Range query through the Prometheus service proxy (read-only GET)."""
        q = urlencode({'query': expr, 'start': '%.0f' % start, 'end': '%.0f' % end, 'step': step})
        body = json.loads(self._raw_text(self.PROM_RANGE + q))
        if body.get('status') != 'success':
            raise KubeError('Prometheus range query failed')
        return body['data']['result']

    def _prom_retention_seconds(self):
        """Retention of the monitoring Prometheus, e.g. '10d' -> 864000. None if unknown."""
        items = self._run(['get', 'prometheus', '-n', 'monitoring', '-o', 'json']).get('items', [])
        raw = (items[0].get('spec', {}) if items else {}).get('retention')
        m = re.fullmatch(r'(\d+)(ms|[smhdwy])', raw or '')
        return int(m.group(1)) * self.RETENTION_UNITS[m.group(2)] if m else None

    @staticmethod
    def _period(ts, grain):
        """UTC start and end of the calendar week (Monday) or month containing ts."""
        d = datetime.fromtimestamp(ts, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        if grain == 'month':
            s = d.replace(day=1)
            e = (s + timedelta(days=32)).replace(day=1)
        else:
            s = d - timedelta(days=d.weekday())
            e = s + timedelta(days=7)
        return s.timestamp(), e.timestamp()

    # Availability sources. Two levels:
    #   vm         up{job="node-exporter"}: the VM's own node-exporter, scraped from outside
    #              Kubernetes. 0 when the VM is down or unreachable.
    #   kubernetes kube_node_status_condition Ready: kubelet heartbeat, 0 when NotReady.
    # Missing series are no-data, never downtime.
    VM_EXPR = 'up{job="node-exporter"}'
    K8S_READY_EXPR = 'kube_node_status_condition{condition="Ready",status="true"}'
    BOOT_EXPR = 'node_boot_time_seconds{job="node-exporter"}'
    UNAME_EXPR = 'node_uname_info{job="node-exporter"}'

    def availability(self, days=35, level='vm'):
        """Cached for 60 seconds per window and level; see _availability_now."""
        if level not in ('vm', 'kubernetes'):
            raise ValueError('level must be vm or kubernetes')
        days = max(1, min(365, int(days)))
        return self._cached(('availability', level, days), 60, lambda: self._availability_now(days, level))

    def _availability_now(self, days=35, level='vm'):
        """Per-node uptime and downtime over the window, bucketed by UTC week and month.

        Each step [t, t+step) contributes its time to uptime and downtime in proportion to the
        fraction that was up (VM level uses avg_over_time, so outages shorter than a step are
        counted). Time with no samples is no-data. Reboots come from changes in boot time."""
        if level not in ('vm', 'kubernetes'):
            raise ValueError('level must be vm or kubernetes')
        days = max(1, min(365, int(days)))
        end = time.time()
        start = end - days * 86400
        step = 900 if days <= 7 else 3600
        errors = {}
        if level == 'vm':
            expr = 'avg_over_time(%s[%ds])' % (self.VM_EXPR, step)
        else:
            expr = self.K8S_READY_EXPR
        # The queries do not depend on each other, so they run in parallel. Retention changes
        # almost never, so it is cached for an hour.
        with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
            f_series = pool.submit(self._prom_range, expr, start, end, step)
            f_boots = pool.submit(self._prom_range, self.BOOT_EXPR, start, end, step) if level == 'vm' else None
            f_names = pool.submit(self._prom, self.UNAME_EXPR) if level == 'vm' else None
            f_retention = pool.submit(self._cached, 'promRetention', 3600, self._prom_retention_seconds)
            try:
                series = f_series.result()
                boots = f_boots.result() if f_boots else []
                names = {}
                if f_names:
                    for s in f_names.result():
                        m = s.get('metric', {})
                        names[m.get('instance')] = m.get('nodename') or m.get('instance')
            except (KubeError, ValueError, KeyError, TypeError, OSError):
                return {'error': 'Prometheus query failed or Prometheus is not reachable'}
            try:
                retention = f_retention.result()
            except (KubeError, ValueError, KeyError, TypeError, OSError):
                retention, errors['retention'] = None, 'Could not read the Prometheus retention setting'

        def key_of(metric):
            # VM level keys by instance (ip:port); Kubernetes level keys by the node label.
            if level == 'vm':
                return metric.get('instance') or 'unknown'
            return metric.get('node') or metric.get('instance') or 'unknown'

        # acc: key -> {'total': [up, down, reboots], ('week'|'month', bucket_start): [up, down, reboots]}
        acc = {}

        def slot(key, bucket):
            return acc.setdefault(key, {}).setdefault(bucket, [0.0, 0.0, 0])

        for s in series:
            key = key_of(s.get('metric', {}))
            for ts, raw in s.get('values', []):
                try:
                    t0, f = float(ts), float(raw)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(f):
                    continue
                f = min(1.0, max(0.0, f))
                a, b = max(t0, start), min(t0 + step, end)
                if b <= a:
                    continue
                t = a
                while t < b:
                    # split at the next week or month boundary so each piece lies in one bucket
                    piece = min([b] + [self._period(t, g)[1] for g in ('week', 'month')]) - t
                    for bucket in ['total'] + [(g, self._period(t, g)[0]) for g in ('week', 'month')]:
                        cell = slot(key, bucket)
                        cell[0] += f * piece
                        cell[1] += (1 - f) * piece
                    t += piece

        # reboots: a change in boot time, counted in the bucket where it was first seen
        for s in boots:
            key = key_of(s.get('metric', {}))
            prev = None
            for ts, raw in s.get('values', []):
                try:
                    t0, bt = float(ts), float(raw)
                except (TypeError, ValueError):
                    continue
                if prev is not None and abs(bt - prev) > 60 and start <= t0 <= end:
                    slot(key, 'total')[2] += 1
                    for g in ('week', 'month'):
                        slot(key, (g, self._period(t0, g)[0]))[2] += 1
                prev = bt

        def row(cell, span):
            up, down, reboots = cell
            obs = up + down
            return {'uptimeSeconds': round(up), 'downtimeSeconds': round(down),
                    'noDataSeconds': round(max(0.0, span - obs)), 'reboots': reboots,
                    'uptimePct': round(up / obs * 100, 2) if obs else None}

        nodes = []
        for key in sorted(acc):
            tally = acc[key]
            entry = row(tally.get('total', [0.0, 0.0, 0]), end - start)
            periods = {'week': [], 'month': []}
            for bucket in sorted((k for k in tally if k != 'total'), key=lambda k: (k[0], k[1])):
                grain, bs = bucket
                _, be = self._period(bs, grain)
                p = row(tally[bucket], min(be, end) - max(bs, start))
                p['start'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(bs))
                p['end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(min(be, end)))
                p['partial'] = bs < start or be > end
                periods[grain].append(p)
            entry.update({'node': names.get(key, key) if level == 'vm' else key,
                          'instance': key if level == 'vm' else None,
                          'week': periods['week'], 'month': periods['month']})
            nodes.append(entry)

        warning = None
        if retention is not None and retention < days * 86400:
            warning = ('Requested %d days but the monitoring Prometheus keeps %d days. Older periods '
                       'have no data and are not counted as downtime.' % (days, retention // 86400))
        return {'level': level,
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end)),
                'window': {'start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(start)),
                           'end': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end)),
                           'days': days, 'stepSeconds': step},
                'retentionSeconds': retention, 'warning': warning,
                'nodes': nodes, 'errors': errors}

    def storage(self):
        """Disks, volumes, pods and network from Prometheus (node-exporter, kubelet, cAdvisor),
        joined with PVC/PV objects and Longhorn replicas from the API. Read-only.
        Rates use 5-minute windows. Pod-to-disk I/O comes from cAdvisor's device label."""
        return self._cached('storage', 60, self._storage_now)

    def _storage_now(self):
        """The uncached build behind storage()."""
        errors = {}

        def query(section, expr):
            try:
                fut = prom_futs.get(expr)
                return fut.result() if fut else self._prom(expr)
            except (KubeError, ValueError, KeyError, TypeError, OSError):
                errors[section] = 'Prometheus query failed or Prometheus is not reachable'
                return []

        def num(sample):
            try:
                f = float(sample[1])
            except (TypeError, ValueError, IndexError):
                return None
            return f if math.isfinite(f) else None

        def by(results, *labels):
            out = {}
            for r in results:
                key = tuple(r['metric'].get(x, '') for x in labels)
                out[key[0] if len(labels) == 1 else key] = num(r['value'])
            return out

        def mb(x):
            return None if x is None else round(x / 1e6, 2)

        def add(*values):
            present = [v for v in values if v is not None]
            return sum(present) if present else None

        def disk_of(dev):
            """/dev/sda1 -> sda, /dev/nvme0n1p2 -> nvme0n1; anything else unchanged."""
            name = dev[5:] if dev.startswith('/dev/') else dev
            for rx in (r'^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+)\d*$', r'^(nvme\d+n\d+)(p\d+)?$'):
                m = re.match(rx, name)
                if m:
                    return m.group(1)
            return name

        def kube_items(section, args, optional=False):
            try:
                fut = kube_futs.get(tuple(args))
                return (fut.result() if fut else self._run(args)).get('items', [])
            except KubeError as e:
                if not optional:
                    errors[section] = str(e)
                return []

        def ip_of(instance):
            return instance.rsplit(':', 1)[0]

        # Node-level and pod-level filters, defined before the nodes call so the prefetch can use them.
        dev = 'device!~"loop.*|sr[0-9]+|dm-.*"'
        nic = 'device!~"lo|veth.*|cali.*|flannel.*|cni.*|docker.*|br-.*|tunl.*|vxlan.*|kube-ipvs.*|nodelocaldns"'
        fs = 'fstype!~"tmpfs|overlay|squashfs|ramfs|nsfs"'
        PIO = [('rb', 'container_fs_reads_bytes_total'), ('wb', 'container_fs_writes_bytes_total'),
               ('ri', 'container_fs_reads_total'), ('wi', 'container_fs_writes_total')]
        PNET = [('rx', 'container_network_receive_bytes_total'), ('tx', 'container_network_transmit_bytes_total')]

        def pio_expr(metric):
            return f'sum by (instance, namespace, pod, device) (rate({metric}{{pod!="",container!="",container!="POD",device=~"/dev/.*"}}[5m]))'

        def pnet_expr(metric):
            return f'sum by (namespace, pod) (rate({metric}{{pod!=""}}[5m]))'

        # Every query and list the build makes is known up front, so they all start at once and
        # the code below reads the results in its usual order. Same expression text = same result.
        prom_exprs = [
            f'sum by (instance, device) (rate(node_disk_reads_completed_total{{{dev}}}[5m]) + rate(node_disk_writes_completed_total{{{dev}}}[5m]))',
            f'sum by (instance, device) (rate(node_disk_read_bytes_total{{{dev}}}[5m]))',
            f'sum by (instance, device) (rate(node_disk_written_bytes_total{{{dev}}}[5m]))',
            f'sum by (instance) (rate(node_network_receive_bytes_total{{{nic}}}[5m]))',
            f'sum by (instance) (rate(node_network_transmit_bytes_total{{{nic}}}[5m]))',
            f'100 * max by (instance) (1 - node_filesystem_avail_bytes{{{fs}}} / node_filesystem_size_bytes{{{fs}}})',
            f'node_filesystem_size_bytes{{{fs}}}',
            'kubelet_volume_stats_used_bytes',
            'kubelet_volume_stats_capacity_bytes',
        ] + [pio_expr(m) for _, m in PIO] + [pnet_expr(m) for _, m in PNET]
        kube_lists = [['get', 'nodes', '-o', 'json'], ['get', 'pods', '-A', '-o', 'json'],
                      ['get', 'pv', '-o', 'json'], ['get', 'pvc', '-A', '-o', 'json'],
                      ['get', 'replicas.longhorn.io', '-n', 'longhorn-system', '-o', 'json']]
        pool = ThreadPoolExecutor(max_workers=KUBECTL_WORKERS)
        prom_futs = {e: pool.submit(self._prom, e) for e in prom_exprs}
        kube_futs = {tuple(a): pool.submit(self._run, a) for a in kube_lists}

        # node names: node-exporter reports ip:port, the API reports node names
        ip_name = {}
        for n in kube_items('nodes', ['get', 'nodes', '-o', 'json']):
            for a in n.get('status', {}).get('addresses', []):
                if a.get('type') == 'InternalIP' and ':' not in a['address']:  # node-exporter reports IPv4
                    ip_name[a['address']] = n['metadata']['name']
        name_ip = {v: k for k, v in ip_name.items()}

        # node-level disk, network and filesystem series
        disk_iops = by(query('disk', f'sum by (instance, device) (rate(node_disk_reads_completed_total{{{dev}}}[5m]) + rate(node_disk_writes_completed_total{{{dev}}}[5m]))'), 'instance', 'device')
        disk_r = by(query('disk', f'sum by (instance, device) (rate(node_disk_read_bytes_total{{{dev}}}[5m]))'), 'instance', 'device')
        disk_w = by(query('disk', f'sum by (instance, device) (rate(node_disk_written_bytes_total{{{dev}}}[5m]))'), 'instance', 'device')
        rx = by(query('network', f'sum by (instance) (rate(node_network_receive_bytes_total{{{nic}}}[5m]))'), 'instance')
        tx = by(query('network', f'sum by (instance) (rate(node_network_transmit_bytes_total{{{nic}}}[5m]))'), 'instance')
        full = by(query('filesystem', f'100 * max by (instance) (1 - node_filesystem_avail_bytes{{{fs}}} / node_filesystem_size_bytes{{{fs}}})'), 'instance')
        mounts = {}  # node ip -> [(mountpoint, device)]
        for r in query('filesystem', f'node_filesystem_size_bytes{{{fs}}}'):
            m = r['metric']
            mounts.setdefault(ip_of(m.get('instance', '')), []).append((m.get('mountpoint', ''), m.get('device', '')))

        def resolve(node, path):
            """Which disk holds a path on a node: the filesystem with the longest matching mountpoint."""
            ip = name_ip.get(node)
            best = None
            for mp, device in mounts.get(ip, []) if ip else []:
                if (path + '/').startswith(mp.rstrip('/') + '/') and (best is None or len(mp) > len(best[0])):
                    best = (mp, device)
            return {'node': node, 'path': path,
                    'disk': disk_of(best[1]) if best else None,
                    'mount': best[0] if best else None}

        # per pod, per device I/O (cAdvisor)
        pio = {}  # (instance, namespace, pod, device) -> fields
        for field, metric in PIO:
            expr = pio_expr(metric)
            for key, v in by(query('pods', expr), 'instance', 'namespace', 'pod', 'device').items():
                pio.setdefault(key, {})[field] = v

        # per pod network (cAdvisor)
        pnet = {}  # (namespace, pod) -> fields
        for field, metric in PNET:
            expr = pnet_expr(metric)
            for key, v in by(query('pods', expr), 'namespace', 'pod').items():
                pnet.setdefault(key, {})[field] = v

        # pod -> claims, and claim -> pods
        pods_api = kube_items('pods', ['get', 'pods', '-A', '-o', 'json'])
        pod_claims, claim_pods = {}, {}
        for p in pods_api:
            ns, name = p['metadata']['namespace'], p['metadata']['name']
            claims = [v['persistentVolumeClaim']['claimName']
                      for v in p.get('spec', {}).get('volumes', []) if 'persistentVolumeClaim' in v]
            pod_claims[(ns, name)] = claims
            for c in claims:
                claim_pods.setdefault((ns, c), []).append(name)

        # claim -> where its bytes live (local-path PV hostPath, or Longhorn replicas)
        pv_host = {}
        for pv in kube_items('volumes', ['get', 'pv', '-o', 'json']):
            spec = pv.get('spec', {})
            node = None
            for term in spec.get('nodeAffinity', {}).get('required', {}).get('nodeSelectorTerms', []) or []:
                for me in term.get('matchExpressions', []):
                    if me.get('values'):
                        node = me['values'][0]
                        break
                if node:
                    break
            pv_host[pv['metadata']['name']] = {'path': (spec.get('hostPath') or {}).get('path'), 'node': node}
        claim_pv, claim_sc, claim_backing = {}, {}, {}
        for pvc in kube_items('volumes', ['get', 'pvc', '-A', '-o', 'json']):
            key = (pvc['metadata']['namespace'], pvc['metadata']['name'])
            pv = pvc.get('spec', {}).get('volumeName')
            claim_pv[pv] = key
            claim_sc[key] = pvc.get('spec', {}).get('storageClassName')
            hp = pv_host.get(pv)
            if hp and hp['path'] and hp['node']:
                claim_backing.setdefault(key, []).append((hp['node'], hp['path']))
        for r in kube_items('longhorn', ['get', 'replicas.longhorn.io', '-n', 'longhorn-system', '-o', 'json'], optional=True):
            spec = r.get('spec', {})
            key = claim_pv.get(spec.get('volumeName'))
            if key and spec.get('nodeID'):
                claim_backing.setdefault(key, []).append((spec['nodeID'], spec.get('diskPath') or ''))

        # volume usage (kubelet)
        used = by(query('volumes', 'kubelet_volume_stats_used_bytes'), 'namespace', 'persistentvolumeclaim')
        cap = by(query('volumes', 'kubelet_volume_stats_capacity_bytes'), 'namespace', 'persistentvolumeclaim')

        # physical disks: node-level rates, plus the pods and volumes that use each one
        disk_pods, disk_vols = {}, {}
        for (inst, ns, pod, device), f in pio.items():
            disk_pods.setdefault((ip_of(inst), disk_of(device)), []).append(
                (ns + '/' + pod, add(f.get('rb'), f.get('wb')) or 0, add(f.get('ri'), f.get('wi')) or 0))
        for key, backing in claim_backing.items():
            for node, path in backing:
                b = resolve(node, path)
                if b['disk']:
                    disk_vols.setdefault((node, b['disk']), set()).add(key[1])

        disk_keys = sorted(set(disk_iops) | set(disk_r) | set(disk_w))
        disks, node_totals = [], {}
        for inst, device_name in disk_keys:
            ip = ip_of(inst)
            node = ip_name.get(ip, ip)
            disk = disk_of(device_name)
            read_mb = add(disk_r.get((inst, device_name)))
            write_mb = add(disk_w.get((inst, device_name)))
            iops = disk_iops.get((inst, device_name))
            top = sorted(disk_pods.get((ip, disk), []), key=lambda t: -(t[1] or 0))[:8]
            disks.append({
                'node': node, 'disk': disk,
                'diskIops': None if iops is None else round(iops, 1),
                'diskMBps': mb(add(read_mb, write_mb)),
                'volumes': sorted(disk_vols.get((node, disk), [])),
                'pods': [{'pod': name, 'diskMBps': mb(b), 'diskIops': None if i is None else round(i, 1)} for name, b, i in top],
            })
            t = node_totals.setdefault(ip, {'iops': None, 'mbps': None})
            t['iops'] = add(t['iops'], iops)
            t['mbps'] = add(t['mbps'], read_mb, write_mb)

        rx_ip = {ip_of(k): v for k, v in rx.items()}
        tx_ip = {ip_of(k): v for k, v in tx.items()}
        full_ip = {ip_of(k): v for k, v in full.items()}
        nodes = []
        for ip in sorted(set(node_totals) | set(rx_ip) | set(tx_ip) | set(full_ip)):
            t = node_totals.get(ip, {})
            nodes.append({
                'name': ip_name.get(ip, ip), 'ip': ip,
                'diskIops': None if t.get('iops') is None else round(t['iops'], 1),
                'diskMBps': mb(t.get('mbps')),
                'netInMBps': mb(rx_ip.get(ip)),
                'netOutMBps': mb(tx_ip.get(ip)),
                'fsFullPct': None if full_ip.get(ip) is None else round(full_ip[ip], 1),
            })
        nodes.sort(key=lambda n: n['name'])
        disks.sort(key=lambda d: (d['node'], d['disk']))

        volume_keys = set(used) | set(cap) | set(claim_sc)
        volumes = []
        for key in volume_keys:
            u, c = used.get(key), cap.get(key)
            volumes.append({
                'namespace': key[0], 'claim': key[1], 'storageClass': claim_sc.get(key),
                'usedGiB': None if u is None else round(u / 2**30, 2),
                'capacityGiB': None if c is None else round(c / 2**30, 2),
                'fullPct': round(u / c * 100, 1) if u is not None and c else None,
                'pods': sorted(claim_pods.get(key, [])),
                'backing': [resolve(node, path) for node, path in claim_backing.get(key, [])],
            })
        volumes.sort(key=lambda v: (-(v['fullPct'] or -1), v['namespace'], v['claim']))

        pod_totals = {}
        for (inst, ns, pod, device), f in pio.items():
            t = pod_totals.setdefault((ns, pod), {'devices': set(), 'rb': None, 'wb': None, 'ri': None, 'wi': None})
            t['devices'].add(ip_name.get(ip_of(inst), ip_of(inst)) + ':' + disk_of(device))
            for field in ('rb', 'wb', 'ri', 'wi'):
                t[field] = add(t[field], f.get(field))
        for key in pnet:
            pod_totals.setdefault(key, {'devices': set(), 'rb': None, 'wb': None, 'ri': None, 'wi': None})
        pods = []
        for (ns, pod), t in pod_totals.items():
            n = pnet.get((ns, pod), {})
            pods.append({
                'namespace': ns, 'pod': pod,
                'volumes': pod_claims.get((ns, pod), []),
                'devices': sorted(t['devices']),
                'diskIops': None if add(t['ri'], t['wi']) is None else round(add(t['ri'], t['wi']), 1),
                'diskMBps': mb(add(t['rb'], t['wb'])),
                'netInMBps': mb(n.get('rx')), 'netOutMBps': mb(n.get('tx')),
            })
        pods.sort(key=lambda p: -((p['diskMBps'] or 0) + (p['netInMBps'] or 0) + (p['netOutMBps'] or 0)))

        totals = {
            'diskIops': round(sum(d['diskIops'] or 0 for d in disks), 1) if disks else None,
            'diskMBps': round(sum(d['diskMBps'] or 0 for d in disks), 2) if disks else None,
            'netInMBps': round(sum(n['netInMBps'] or 0 for n in nodes), 2) if nodes else None,
            'netOutMBps': round(sum(n['netOutMBps'] or 0 for n in nodes), 2) if nodes else None,
            'volUsedGiB': round(sum(v['usedGiB'] or 0 for v in volumes), 2) if volumes else None,
            'volCapGiB': round(sum(v['capacityGiB'] or 0 for v in volumes), 2) if volumes else None,
        }
        data = {
            'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'window': '5-minute rates',
            'cluster': totals,
            'nodes': nodes,
            'disks': disks[:60],
            'volumes': volumes[:40],
            'volumeCount': len(volumes),
            'pods': pods[:20],
            'errors': errors,
        }
        pool.shutdown(wait=False)
        return data

    def pod_detail(self, namespace, name):
        """One pod: status, containers, conditions and recent events. Read-only 'get' calls only."""
        if not (K8S_NAME.fullmatch(namespace or '') and K8S_NAME.fullmatch(name or '')):
            raise ValueError('invalid pod or namespace name')
        pod = self._run(['get', 'pod', name, '-n', namespace, '-o', 'json'])
        events_error = None
        try:
            ev_items = self._run(['get', 'events', '-n', namespace, '--field-selector',
                                  'involvedObject.name=' + name, '-o', 'json']).get('items', [])
        except KubeError as e:
            ev_items, events_error = [], str(e)
        spec, status = pod.get('spec', {}), pod.get('status', {})
        cstat = {c.get('name'): c for c in status.get('containerStatuses', [])}
        containers = []
        for c in spec.get('containers', []):
            st = cstat.get(c.get('name'), {})
            state = st.get('state') or {}
            state_name = next(iter(state), 'unknown')
            reason = (state.get(state_name) or {}).get('reason', '') if state else ''
            res = c.get('resources', {})
            containers.append({'name': c.get('name'), 'image': c.get('image'), 'state': state_name,
                               'reason': reason, 'ready': bool(st.get('ready')),
                               'restarts': st.get('restartCount', 0),
                               'requests': res.get('requests', {}), 'limits': res.get('limits', {})})
        events = sorted(({'type': e.get('type'), 'reason': e.get('reason'), 'message': e.get('message'),
                          'count': e.get('count', 1), 'last': e.get('lastTimestamp') or e.get('eventTime')}
                         for e in ev_items), key=lambda e: e['last'] or '', reverse=True)[:20]
        return {'name': name, 'namespace': namespace, 'node': spec.get('nodeName'),
                'phase': status.get('phase'), 'startTime': status.get('startTime'),
                'restarts': sum(c['restarts'] for c in containers), 'containers': containers,
                'conditions': [{'type': c.get('type'), 'status': c.get('status'), 'reason': c.get('reason', '')}
                               for c in status.get('conditions', [])],
                'events': events, 'eventsError': events_error,
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}

    def namespace_names(self):
        """Namespace names only: one cheap call, cached for five minutes. The logs tab uses this
        for its namespace list, so it doesn't wait on the full Kubernetes overview."""
        return self._cached('namespaceNames', 300, self._namespace_names_now)

    def _namespace_names_now(self):
        items = self._run(['get', 'namespaces', '-o', 'json']).get('items', [])
        return {'namespaces': sorted(n['metadata']['name'] for n in items),
                'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}

    def snapshot(self):
        return self._cached('snapshot', 30, self._snapshot_now)

    def _snapshot_now(self):
        errors = {}

        def safe(name, args, default):
            try:
                return self._run(args)
            except KubeError as e:
                errors[name] = str(e)
                return default

        calls = {
            'nodes': ['get', 'nodes', '-o', 'json'],
            'pods': ['get', 'pods', '-A', '-o', 'json'],
            'nodeMetrics': ['get', '--raw', '/apis/metrics.k8s.io/v1beta1/nodes'],
            'podMetrics': ['get', '--raw', '/apis/metrics.k8s.io/v1beta1/pods'],
            'namespaces': ['get', 'namespaces', '-o', 'json'],
        }
        # The calls are independent, so they run in parallel: the wait is about the slowest one.
        with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
            futures = {name: pool.submit(safe, name, args, {'items': []}) for name, args in calls.items()}
            got = {name: f.result().get('items', []) for name, f in futures.items()}
        nodes_raw, pods_raw = got['nodes'], got['pods']
        node_metrics, pod_metrics = got['nodeMetrics'], got['podMetrics']

        node_use = {m['metadata']['name']: m.get('usage', {}) for m in node_metrics}
        pods_per_node = {}
        for p in pods_raw:
            node = p.get('spec', {}).get('nodeName')
            if node:
                pods_per_node[node] = pods_per_node.get(node, 0) + 1

        nodes = []
        for n in nodes_raw:
            meta, labels = n['metadata'], n['metadata'].get('labels', {})
            status = n.get('status', {})
            alloc = status.get('allocatable', {})
            use = node_use.get(meta['name'])
            cpu_used, cpu_total = qty((use or {}).get('cpu')), qty(alloc.get('cpu'))
            mem_used, mem_total = qty((use or {}).get('memory')), qty(alloc.get('memory'))
            ready_condition = next((c.get('status') for c in status.get('conditions', [])
                                    if c.get('type') == 'Ready'), 'Unknown')
            nodes.append({
                'name': meta['name'],
                'ready': ready_condition == 'True',
                'readyCondition': ready_condition,
                'roles': sorted(k.split('/', 1)[1] for k in labels if k.startswith('node-role.kubernetes.io/')),
                'cpuUsageCores': round(cpu_used, 2) if use else None,
                'cpuCores': cpu_total,
                'cpuPct': self._pct(cpu_used, cpu_total) if use else None,
                'memUsageGiB': round(mem_used / 2**30, 2) if use else None,
                'memGiB': round(mem_total / 2**30, 2),
                'memPct': self._pct(mem_used, mem_total) if use else None,
                'gpus': int(qty(alloc.get('nvidia.com/gpu'))),
                'gpuProduct': labels.get('nvidia.com/gpu.product'),
                'pods': pods_per_node.get(meta['name'], 0),
                'maxPods': int(qty(alloc.get('pods'))),
            })

        usage = {}
        for m in pod_metrics:
            key = (m['metadata'].get('namespace'), m['metadata'].get('name'))
            cpu = sum(qty(c.get('usage', {}).get('cpu')) for c in m.get('containers', []))
            mem = sum(qty(c.get('usage', {}).get('memory')) for c in m.get('containers', []))
            usage[key] = (cpu, mem)

        pods = []
        for p in pods_raw:
            labels = p['metadata'].get('labels', {})
            wid = labels.get('run.ai/workload-id')
            if not wid:
                continue
            key = (p['metadata'].get('namespace'), p['metadata'].get('name'))
            cpu_u, mem_u = usage.get(key, (None, None))
            req_cpu = req_mem = req_gpu = 0.0
            for c in p.get('spec', {}).get('containers', []):
                r = c.get('resources', {}).get('requests', {})
                req_cpu += qty(r.get('cpu'))
                req_mem += qty(r.get('memory'))
                req_gpu += qty(r.get('nvidia.com/gpu'))
            pods.append({
                'workloadId': wid,
                'name': key[1],
                'namespace': key[0],
                'node': p.get('spec', {}).get('nodeName'),
                'phase': p.get('status', {}).get('phase'),
                'restarts': sum(cs.get('restartCount', 0) for cs in p.get('status', {}).get('containerStatuses', [])),
                'cpuUsageCores': round(cpu_u, 3) if cpu_u is not None else None,
                'memUsageMiB': round(mem_u / 2**20, 1) if mem_u is not None else None,
                'cpuRequestCores': round(req_cpu, 3),
                'memRequestMiB': round(req_mem / 2**20, 1),
                'gpuRequest': int(req_gpu),
            })

        ns_raw = got['namespaces']
        all_pods = [{'namespace': p['metadata'].get('namespace'), 'name': p['metadata'].get('name'),
                     'phase': p.get('status', {}).get('phase'), 'node': p.get('spec', {}).get('nodeName'),
                     'restarts': sum(cs.get('restartCount', 0)
                                     for cs in p.get('status', {}).get('containerStatuses', []))}
                    for p in pods_raw]
        result = {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  'context': self.context, 'nodes': nodes, 'pods': pods, 'errors': errors,
                  'namespaces': sorted(n['metadata']['name'] for n in ns_raw),
                  'allPods': all_pods}
        return result

    SEV_RANK = {'info': 0, 'warning': 1, 'critical': 2}
    CRITICAL_REASONS = {'CrashLoopBackOff', 'ImagePullBackOff', 'ErrImagePull', 'OOMKilled',
                        'Error', 'Unschedulable'}

    @staticmethod
    def _k8s_time(s):
        """Parse a Kubernetes RFC3339 timestamp (optional fractional seconds). None if unusable."""
        if not s:
            return None
        try:
            return datetime.strptime(s.split('.')[0].rstrip('Z') + 'Z',
                                      '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    @staticmethod
    def _owned_by(pod, kind, name):
        """True if the pod's controller is this workload. Matching by label alone is wrong:
        a Deployment and a DaemonSet can share labels (e.g. app=nvidia-dcgm-exporter), and
        then one would claim the other's pods. A Deployment's pods are owned by a ReplicaSet
        named '<deployment>-<hash>'; the hash has no hyphen, so 'web' does not claim 'web-api'."""
        for ref in pod.get('metadata', {}).get('ownerReferences') or []:
            rs = ref.get('name', '')
            if kind == 'Deployment':
                if ref.get('kind') == 'ReplicaSet' and rs.startswith(name + '-') \
                        and '-' not in rs[len(name) + 1:]:
                    return True
            elif ref.get('kind') == kind and rs == name:
                return True
        return False

    def workloads_health(self, namespaces, thresholds):
        """Desired vs. current state for Deployments/StatefulSets/DaemonSets in the given
        namespaces, their pods (matched to the workload by its label selector), and a flat
        list of per-pod warnings. One kubectl call per namespace (requesting all four kinds
        at once); a namespace that doesn't exist, or fails for any other reason, is skipped
        and recorded, and the rest continue -- one bad namespace never blanks the others."""
        namespaces = sorted(set(namespaces))
        return self._cached(('workloads', tuple(namespaces)), 30,
                            lambda: self._workloads_now(namespaces, thresholds))

    def _workloads_now(self, namespaces, thresholds):

        now = datetime.now(timezone.utc)
        not_ready_cutoff = timedelta(minutes=thresholds.get('notReadyMinutes', 5))
        restart_window = timedelta(minutes=thresholds.get('recentRestartWindowMinutes', 60))
        restart_warn_at = thresholds.get('restartWarnAt', 3)

        try:
            existing_ns = {n['metadata']['name']
                          for n in self._run(['get', 'namespaces', '-o', 'json']).get('items', [])}
        except KubeError as e:
            existing_ns, ns_list_error = None, str(e)  # couldn't check; try every namespace anyway
        else:
            ns_list_error = None

        errors, not_found, workloads, warnings = {}, [], [], []
        if ns_list_error:
            errors['_namespaceList'] = ns_list_error + ' (could not pre-check which namespaces exist)'

        def fetch(ns):
            try:
                return ns, self._run(['get', 'deployments,statefulsets,daemonsets,pods',
                                      '-n', ns, '-o', 'json']).get('items', []), None
            except KubeError as e:
                return ns, None, str(e)

        present = [ns for ns in namespaces if existing_ns is None or ns in existing_ns]
        # One kubectl call per namespace, run in parallel; results come back in input order.
        with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
            fetched = {ns: (items, err) for ns, items, err in pool.map(fetch, present)}

        for ns in namespaces:
            if existing_ns is not None and ns not in existing_ns:
                not_found.append(ns)
                continue
            items, err = fetched[ns]
            if err is not None:
                errors[ns] = err
                continue

            pods_in_ns = [i for i in items if i.get('kind') == 'Pod']
            for item in items:
                kind = item.get('kind')
                if kind not in ('Deployment', 'StatefulSet', 'DaemonSet'):
                    continue
                meta, spec, status = item['metadata'], item.get('spec', {}), item.get('status', {})
                owned = [p for p in pods_in_ns if self._owned_by(p, kind, meta['name'])]

                if kind == 'DaemonSet':
                    desired = status.get('desiredNumberScheduled', 0)
                    current = status.get('numberReady', 0)
                    updated = status.get('updatedNumberScheduled', 0)
                else:
                    desired = spec.get('replicas', 1)
                    current = status.get('readyReplicas', 0)
                    updated = status.get('updatedReplicas', 0)
                if kind == 'Deployment':
                    progressing = next((c for c in status.get('conditions', [])
                                        if c.get('type') == 'Progressing'), None)
                    rollout = ('stalled' if progressing and
                              progressing.get('reason') == 'ProgressDeadlineExceeded'
                              else 'complete' if updated >= desired else 'progressing')
                else:
                    rollout = 'complete' if current >= desired else 'progressing'

                pod_rows = []
                for p in owned:
                    pstatus = p.get('status', {})
                    phase = pstatus.get('phase')
                    cstats = pstatus.get('containerStatuses', [])
                    reasons, recent_restarts = [], 0
                    for c in cstats:
                        state = c.get('state') or {}
                        waiting, terminated = state.get('waiting') or {}, state.get('terminated') or {}
                        if waiting.get('reason'):
                            reasons.append(waiting['reason'])
                        if terminated.get('reason') and terminated['reason'] != 'Completed':
                            reasons.append(terminated['reason'])
                        finished = self._k8s_time(((c.get('lastState') or {}).get('terminated') or {})
                                                  .get('finishedAt'))
                        if finished and now - finished <= restart_window:
                            recent_restarts = max(recent_restarts, c.get('restartCount', 0))
                    scheduled = next((c for c in pstatus.get('conditions', [])
                                      if c.get('type') == 'PodScheduled'), None)
                    if scheduled and scheduled.get('status') == 'False' and \
                            scheduled.get('reason') == 'Unschedulable':
                        reasons.append('Unschedulable')
                    ready = next((c for c in pstatus.get('conditions', []) if c.get('type') == 'Ready'), None)
                    not_ready_since = None
                    if ready and ready.get('status') != 'True':
                        t = self._k8s_time(ready.get('lastTransitionTime'))
                        if t:
                            not_ready_since = now - t

                    reasons = sorted(set(reasons))
                    severity = None
                    if any(r in self.CRITICAL_REASONS for r in reasons):
                        severity = 'critical'
                    elif reasons or recent_restarts >= restart_warn_at or \
                            (not_ready_since and not_ready_since > not_ready_cutoff):
                        severity = 'warning'
                        if recent_restarts >= restart_warn_at:
                            reasons.append('%d restart(s) in the last %dm' %
                                          (recent_restarts, thresholds.get('recentRestartWindowMinutes', 60)))
                        if not_ready_since and not_ready_since > not_ready_cutoff:
                            reasons.append('not ready for %dm' % int(not_ready_since.total_seconds() // 60))
                    elif phase not in ('Running', 'Succeeded') and \
                            not_ready_since and not_ready_since > timedelta(minutes=1):
                        severity = 'info'
                        reasons.append(phase or 'unknown phase')

                    pod_rows.append({'namespace': ns, 'name': p['metadata']['name'], 'phase': phase,
                                     'node': p.get('spec', {}).get('nodeName'),
                                     'restarts': sum(c.get('restartCount', 0) for c in cstats),
                                     'reasons': reasons, 'severity': severity})
                    if severity:
                        warnings.append({'namespace': ns, 'kind': kind, 'workload': meta['name'],
                                         'pod': p['metadata']['name'], 'severity': severity,
                                         'reasons': reasons})

                pod_sevs = [p['severity'] for p in pod_rows if p['severity']]
                if desired and current == 0:
                    workload_sev = 'critical'
                elif current < desired:
                    workload_sev = 'warning'
                elif pod_sevs:
                    workload_sev = max(pod_sevs, key=lambda s: self.SEV_RANK[s])
                else:
                    workload_sev = None

                workloads.append({'namespace': ns, 'kind': kind, 'name': meta['name'],
                                  'desired': desired, 'current': current, 'updated': updated,
                                  'rollout': rollout, 'severity': workload_sev, 'pods': pod_rows})

        result = {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                  'namespaces': namespaces, 'notFound': not_found, 'errors': errors,
                  'workloads': sorted(workloads, key=lambda w: (w['namespace'], w['kind'], w['name'])),
                  'warnings': warnings}
        return result


LOKI_SERVICE_PATH = '/api/v1/namespaces/logging/services/loki-loki-distributed-gateway:80/proxy'
LEVEL_RE = re.compile(r'\b(ERROR|FATAL|WARN(?:ING)?|INFO|DEBUG)\b', re.I)


class Loki:
    """Read-only log queries against the Loki gateway, reached through the Kubernetes API
    service proxy (same kubectl access as the Kubernetes panel). No Loki password is needed."""

    def __init__(self, kubectl, context, cluster, sample_cache=None, sample_ttl=0):
        self.sample_cache, self.sample_ttl = sample_cache, sample_ttl
        self.kubectl, self.context, self.cluster = kubectl, context, cluster

    def query(self, ns_prefix, text='', minutes=60, limit=300, exact=False, pod=None, cluster=None):
        """ns_prefix=None means every namespace in the cluster. Otherwise it is a namespace name
        (exact=True) or a prefix such as 'runai'."""
        all_ns = ns_prefix is None
        if not all_ns and not re.fullmatch(r'[a-z0-9-]{1,63}', ns_prefix or ''):
            raise ValueError('invalid namespace prefix')
        cl = cluster or self.cluster
        if all_ns and not pod:
            logql = '{cluster="%s"}' % cl  # no line filter: every namespace in the cluster
        else:
            logql = '{cluster="%s"} |= "%s"' % (cl, pod or ns_prefix)
        if self.sample_cache is None:
            data, updated_at = self._fetch_sample(logql, minutes, limit)
        else:
            data, updated_at = self.sample_cache.get_or_compute(
                (logql, minutes, limit), self.sample_ttl,
                lambda: self._fetch_sample(logql, minutes, limit))

        lines, by_pod = [], {}
        for stream in data.get('data', {}).get('result', []):
            for ts, raw in stream.get('values', []):
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                kube = obj.get('kubernetes') or {}
                ns = kube.get('namespace_name') or ''
                if all_ns:
                    ok = bool(ns)
                else:
                    ok = (ns == ns_prefix) if exact else ns.startswith(ns_prefix)
                if not ok or (pod and kube.get('pod_name') != pod):
                    continue
                message = re.sub(r'\x1b\[[0-9;]*m', '', str(obj.get('message', raw)))
                if text and text.lower() not in message.lower():
                    continue
                level = None
                try:
                    level = str(json.loads(message).get('level', '')).upper() or None
                except (ValueError, AttributeError):
                    pass
                if not level:
                    m = LEVEL_RE.search(message)
                    level = m.group(1).upper() if m else 'INFO'
                level = {'WARNING': 'WARN', 'INFORMATION': 'INFO'}.get(level, level)
                line_pod = kube.get('pod_name') or 'unknown'  # not "pod": that is the filter argument
                entry = by_pod.setdefault((ns, line_pod), {'namespace': ns, 'pod': line_pod, 'lines': 0, 'errors': 0})
                entry['lines'] += 1
                is_error = level in ('ERROR', 'FATAL')
                entry['errors'] += is_error
                lines.append({'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(int(ts) / 1e9)),
                              'namespace': ns, 'pod': line_pod, 'container': kube.get('container_name'),
                              'level': level, 'message': message[:400]})
        lines.sort(key=lambda r: r['time'], reverse=True)
        return {'updatedAt': updated_at,
                'windowMinutes': minutes, 'namespacePrefix': ns_prefix or '*', 'cluster': cl,
                'pods': sorted(by_pod.values(), key=lambda p: (-p['errors'], -p['lines'])),
                'lines': lines[:limit]}

    def _fetch_sample(self, logql, minutes, limit):
        end = time.time_ns()
        start = end - minutes * 60 * 10**9
        path = LOKI_SERVICE_PATH + '/loki/api/v1/query_range?' + urlencode(
            {'query': logql, 'start': start, 'end': end, 'limit': limit, 'direction': 'backward'})
        cmd = [self.kubectl, '--context', self.context, '--request-timeout=60s', 'get', '--raw', path]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=75)
            data = json.loads(p.stdout) if p.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            data = None
        if not data or data.get('status') != 'success':
            raise KubeError('log query failed or timed out')

        return data, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


# Known failure patterns for the log agent: (regex, title, severity, recommendation). First match wins.
LOG_PATTERNS = [
    (r'out of memory|oomkill|cannot allocate memory', 'Out of memory', 'critical',
     'Raise the container memory limit or reduce its load. Check the pod for OOMKilled restarts on the Kubernetes tab.'),
    (r'no space left on device|\bENOSPC\b', 'Disk full', 'critical',
     'Free space or expand the volume. Check the Storage tab for the node or PVC that is filling up.'),
    (r'\bpanic\b|\bfatal\b', 'Panic or fatal error', 'critical',
     'Open the pod logs at the time shown for the stack trace. Repeated fatals usually mean a crash loop; check the restart count.'),
    (r'connection refused', 'Connection refused', 'warning',
     'The target is not listening. Check that the dependent service and its pods are running and the port is correct.'),
    (r'timed out|timeout|deadline exceeded', 'Timeouts', 'warning',
     'Something downstream is slow or unreachable. Check the target pod health and node load; repeated timeouts often mean an overloaded node.'),
    (r'x509|certificate|tls handshake', 'Certificate or TLS error', 'warning',
     'Check certificate expiry and the CA that the client trusts.'),
    (r'forbidden|unauthori[sz]ed|permission denied|\b40[13]\b', 'Authorization failure', 'warning',
     'Check the service account RBAC and any token or secret the component uses.'),
    (r'no such host|name resolution', 'DNS resolution failure', 'warning',
     'Check the CoreDNS pods and the service name the component is calling.'),
]
SEVERITY_RANK = {'critical': 0, 'warning': 1, 'info': 2}
_SIG_TIME = re.compile(r'\d{4}[-/]\d{2}[-/]\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?|\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b')
_SIG_UUID = re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', re.I)
_SIG_IP = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b')
_SIG_HEX = re.compile(r'\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b', re.I)
_SIG_NUM = re.compile(r'\d+(?:\.\d+)?')
_REDACT = [(re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+'), '<email>'),
           (re.compile(r'(?i)\b(bearer\s+|token[=:]\s*|password[=:]\s*|secret[=:]\s*)\S+'), r'\1<redacted>'),
           (_SIG_IP, '<ip>')]


def log_signature(message):
    """Collapses ids, addresses and numbers so that one repeated error becomes one group."""
    s = _SIG_TIME.sub('<time>', message[:400])
    s = _SIG_UUID.sub('<id>', s)
    s = _SIG_IP.sub('<ip>', s)
    s = _SIG_HEX.sub('<id>', s)
    s = _SIG_NUM.sub('<n>', s)
    return s.strip()[:160]


def redact(text):
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


def analyze_logs(lines, pods, cluster, namespace, minutes):
    """Rule-based pass over fetched log lines: groups warnings and errors by signature, matches
    known failure patterns, and ranks the pods with the most errors."""
    problems = [l for l in lines if l['level'] in ('ERROR', 'FATAL', 'WARN')]
    groups = {}
    for l in problems:
        g = groups.setdefault(log_signature(l['message']), {
            'count': 0, 'errorLines': 0, 'pods': set(), 'namespaces': set(), 'sample': l['message'][:240],
            'firstSeen': l['time'], 'lastSeen': l['time']})
        g['count'] += 1
        g['errorLines'] += l['level'] in ('ERROR', 'FATAL')
        g['pods'].add(l['pod'])
        g['namespaces'].add(l['namespace'])
        g['firstSeen'] = min(g['firstSeen'], l['time'])
        g['lastSeen'] = max(g['lastSeen'], l['time'])

    findings = []
    for g in groups.values():
        match = next((p for p in LOG_PATTERNS if re.search(p[0], g['sample'], re.I)), None)
        if match:
            title, severity, advice = match[1], match[2], match[3]
        elif g['errorLines']:
            title, severity = 'Repeated errors', 'warning'
            advice = 'Open the affected pod logs at the last-seen time and read the error for the component that failed.'
        else:
            title, severity = 'Repeated warnings', 'info'
            advice = 'Usually harmless on its own. Watch whether the count grows.'
        findings.append({'severity': severity, 'title': title, 'count': g['count'],
                         'pods': sorted(g['pods'])[:8], 'namespaces': sorted(g['namespaces']),
                         'sample': g['sample'], 'firstSeen': g['firstSeen'], 'lastSeen': g['lastSeen'],
                         'recommendation': advice})
    findings.sort(key=lambda f: (SEVERITY_RANK[f['severity']], -f['count']))

    hotspots = [{'namespace': p['namespace'], 'pod': p['pod'], 'lines': p['lines'], 'errors': p['errors']}
                for p in pods if p['errors'] > 0][:5]
    return {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'cluster': cluster,
            'namespace': namespace, 'windowMinutes': minutes, 'sampleLines': len(lines),
            'problemLines': len(problems), 'findings': findings[:12], 'hotspots': hotspots}


LOG_AGENT_SYSTEM = (
    'You review log digests from a Run:ai GPU cluster and its Kubernetes control plane. The digest lists '
    'grouped warning and error messages with counts, pods and namespaces, plus rule-based findings. '
    'Reply in plain text with at most six numbered recommendations. For each one, state the problem, the pod '
    'or namespace involved, and the single most useful next check. Say when the evidence is too thin to '
    'conclude. Use only pods and messages that appear in the digest.')


class LogAgent:
    """Optional LLM review on top of the rule-based findings. It is off unless ANTHROPIC_API_KEY is set.
    It sends a redacted digest of grouped messages, never raw log lines."""

    URL = 'https://api.anthropic.com/v1/messages'

    def __init__(self):
        self.key = os.environ.get('ANTHROPIC_API_KEY', '').strip()
        self.model = os.environ.get('LOG_AGENT_MODEL', 'claude-sonnet-5-5')

    @property
    def enabled(self):
        return bool(self.key)

    def review(self, report):
        digest = {'cluster': report['cluster'], 'namespace': report['namespace'],
                  'windowMinutes': report['windowMinutes'], 'sampleLines': report['sampleLines'],
                  'problemLines': report['problemLines'],
                  'findings': [{'severity': f['severity'], 'title': f['title'], 'count': f['count'],
                                'pods': f['pods'], 'namespaces': f['namespaces'],
                                'sample': redact(f['sample'][:160]), 'ruleAdvice': f['recommendation']}
                               for f in report['findings'][:10]],
                  'hotspots': report['hotspots']}
        body = json.dumps({'model': self.model, 'max_tokens': 800, 'system': LOG_AGENT_SYSTEM,
                           'messages': [{'role': 'user', 'content': json.dumps(digest)}]}).encode()
        req = Request(self.URL, data=body, method='POST', headers={
            'x-api-key': self.key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
        with urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        text = ''.join(b.get('text', '') for b in data.get('content', []) if b.get('type') == 'text')
        return {'model': self.model, 'text': text.strip()}


class LogInsights(StaleCache):
    """Log analysis endpoint: fetches the lines, runs the rule-based pass, then the optional LLM review.
    Cached briefly, so repeated clicks do not re-query Loki or re-run the model."""

    def __init__(self, loki, agent):
        self._init_cache()
        self.loki, self.agent = loki, agent

    def report(self, view, loki_cluster, ns_prefix, text, exact, limit):
        key = ('insights', view, ns_prefix, text, exact, limit)
        return self._cached(key, 60, lambda: self._build(view, loki_cluster, ns_prefix, text, exact, limit))

    def _build(self, view, loki_cluster, ns_prefix, text, exact, limit):
        logs = self.loki.query(ns_prefix, text, limit=limit, exact=exact, cluster=loki_cluster)
        report = analyze_logs(logs['lines'], logs['pods'], logs['cluster'],
                              ns_prefix or 'all namespaces', logs['windowMinutes'])
        report['view'] = view
        if not self.agent.enabled:
            report['ai'] = {'enabled': False}
        else:
            try:
                report['ai'] = dict(self.agent.review(report), enabled=True)
            except Exception as e:  # the rule-based findings still stand
                report['ai'] = {'enabled': True, 'error': 'AI review failed: %s' % type(e).__name__}
        return report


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
