"""Cluster client, Prometheus transport and cached monitoring reports."""
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlencode

from .availability import collect_availability
from .cache import StaleCache
from .config import KUBECTL_WORKERS
from .kube_types import K8S_NAME, KubeError, qty
from .storage import collect_storage
from .workload_health import collect_workload_health

DCGM_LINE = re.compile(r'^(DCGM_FI_DEV_[A-Z_]+)\{([^}]*)\}\s+(\S+)', re.M)
DCGM_LABEL = re.compile(r'(\w+)="([^"]*)"')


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
        return self._cached('gpuDevices', 25, self._gpu_devices_now, allow_stale=False)

    def _gpu_devices_now(self):
        errors, devices = {}, {}
        try:
            pods = self._run(['get', 'pods', '-n', 'gpu-operator', '-l', 'app=nvidia-dcgm-exporter',
                              '-o', 'json']).get('items', [])
        except KubeError as e:
            pods, errors['exporters'] = [], str(e)

        def read_exporter(pod):
            name, node = pod['metadata']['name'], pod.get('spec', {}).get('nodeName')
            try:
                text = self._raw_text('/api/v1/namespaces/gpu-operator/pods/%s:9400/proxy/metrics' % name)
                return node, text, None
            except KubeError as e:
                return node or name, None, str(e)

        running = [pod for pod in pods if pod.get('status', {}).get('phase') == 'Running']
        with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
            # Merge in pod order so duplicate device readings resolve consistently.
            for node, text, error in pool.map(read_exporter, running):
                if error is not None:
                    errors[node] = error
                    continue
                self._merge_gpu_metrics(devices, node, text)
        devs = sorted(devices.values(), key=lambda d: (d['node'] or '', str(d['gpu'])))
        utils = [d['utilPct'] for d in devs if d['utilPct'] is not None]
        result = {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'devices': devs,
                  'avgUtilPct': round(sum(utils) / len(utils), 1) if utils else None, 'errors': errors}
        return result

    @staticmethod
    def _merge_gpu_metrics(devices, node, text):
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

    def availability(self, days=35, level='vm'):
        """Cached for 60 seconds per window and level; see collect_availability."""
        if level not in ('vm', 'kubernetes'):
            raise ValueError('level must be vm or kubernetes')
        days = max(1, min(365, int(days)))
        return self._cached(('availability', level, days), 60, lambda: collect_availability(self, days, level))

    def storage(self):
        """Disks, volumes, pods and network from Prometheus (node-exporter, kubelet, cAdvisor),
        joined with PVC/PV objects and Longhorn replicas from the API. Read-only.
        Rates use 5-minute windows. Pod-to-disk I/O comes from cAdvisor's device label."""
        return self._cached('storage', 60, lambda: collect_storage(self))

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

    def workloads_health(self, namespaces, thresholds):
        """Desired vs. current state for Deployments/StatefulSets/DaemonSets in the given
        namespaces, their pods (matched to the workload by its label selector), and a flat
        list of per-pod warnings. One kubectl call per namespace (requesting all four kinds
        at once); a namespace that doesn't exist, or fails for any other reason, is skipped
        and recorded, and the rest continue -- one bad namespace never blanks the others."""
        namespaces = sorted(set(namespaces))
        return self._cached(('workloads', tuple(namespaces)), 30,
                            lambda: collect_workload_health(self, namespaces, thresholds))
