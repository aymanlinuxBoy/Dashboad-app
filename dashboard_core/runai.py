"""Run:ai credentials, workload inventory and cluster metrics."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .cache import StaleCache
from .config import BASE, KUBECTL_WORKERS


class Runai(StaleCache):
    REQUEST_LIMIT = 3

    def __init__(self, client_id, secret, base_url=BASE):
        self.client_id, self.secret, self.base = client_id, secret, base_url
        self.token, self.until = None, 0
        self._ids, self._cache = {}, None
        self._init_cache()
        self._auth_lock = threading.Lock()
        self._good = {}  # last successful value per metrics section, shown when a refresh fails
        self._sem = threading.BoundedSemaphore(self.REQUEST_LIMIT)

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
