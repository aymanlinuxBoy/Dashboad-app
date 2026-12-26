"""Project time series supported by Run:ai, kept separate from the standalone dashboard."""
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote

from api.cache import TTLCache
from dashboard_core.kube_types import KubeError, qty
from dashboard_core.runai import Runai as BaseRunai


class Runai(BaseRunai):
    def __init__(self, *args, kube=None, **kwargs):
        self.kube = kube
        super().__init__(*args, **kwargs)
        self._project_list = TTLCache(max_entries=1)
        self._cluster_reports = TTLCache(max_entries=1)

    def _paged(self, path, key, limit=100, max_pages=20):
        fetch = super()._paged
        if key != 'projects':
            return fetch(path, key, limit, max_pages)
        # The base metrics collector also enumerates projects, even for an empty selection.
        return self._project_list.get_or_compute((path, limit, max_pages), 25,
                                                 lambda: fetch(path, key, limit, max_pages))

    def _metrics_now(self, projects):
        # Overview and the full report can overlap. Share the expensive telemetry reads
        # without publishing project data into the cluster-only response.
        collect = super()._metrics_now
        cluster = self._cluster_reports.get_or_compute('cluster', 25, lambda: collect(set()))
        if projects == set() or 'projectQuota' in cluster['errors']:
            return cluster
        report = {**cluster, 'sections': dict(cluster['sections']), 'errors': dict(cluster['errors'])}
        rows = report['sections']['projectQuota'] = {}
        missing = {}
        available = {p['name']: p for p in self._paged('/api/v1/org-unit/projects', 'projects') if p.get('name')}
        params = urlencode(dict(report['window'], metricType=['GPU_QUOTA', 'GPU_ALLOCATION']), doseq=True)

        def read_project(name):
            project = available.get(name, {})
            pid = project.get('id')
            if pid is None:
                return name, None, {'error': 'project not found'}, []
            department = project.get('departmentName') or project.get('department')
            if isinstance(department, dict):
                department = department.get('name')
            row = {'department': department if isinstance(department, str) else None}
            absent = []
            try:
                path = '/api/v1/org-unit/projects/%s/metrics?%s' % (quote(str(pid), safe=''), params)
                row.update(self._series(self._get(path)))
                absent = [key for key in ('GPU_QUOTA', 'GPU_ALLOCATION')
                          if not any(point['v'] is not None for point in row.get(key, []))]
            except HTTPError as exc:
                row['error'] = 'Run:ai returned HTTP %s' % exc.code
            except (URLError, TimeoutError):
                row['error'] = 'Cannot reach Run:ai'
            except (TypeError, KeyError, AttributeError, ValueError):
                row['error'] = 'Unexpected project metrics response'
            return name, str(pid), row, absent

        names = sorted(available if projects is None else projects)
        with ThreadPoolExecutor(max_workers=self.REQUEST_LIMIT) as pool:
            for name, pid, row, absent in pool.map(read_project, names):
                rows[name] = row
                if absent:
                    missing[pid] = (row, absent)
        if missing:
            report['errors']['projectHistory'] = (
                'Run:ai returned incomplete GPU history for %d projects. Current Kubernetes values are marked separately.'
                % len(missing))
            if self.kube:
                try:
                    current = current_projects(self.kube)
                    for pid, (row, absent) in missing.items():
                        row['current'] = {key: current[pid][key] for key in absent if key in current.get(pid, {})}
                except (KubeError, ValueError, KeyError, TypeError, AttributeError):
                    report['errors']['currentProjects'] = 'Kubernetes project values unavailable.'
        failed = sum('error' in row for row in rows.values())
        if failed:
            report['errors']['projectQuota'] = 'Metrics unavailable for %d of %d projects' % (failed, len(rows))
        return report


def current_projects(kube):
    """Current Run:ai CR values only. Missing allocations are not requests or observed zeros."""
    objects = kube._run(['get', 'projects.kai.resources', '-o', 'json'])
    result = {}
    for project in objects['items']:
        meta = project['metadata']
        pid = (meta.get('labels') or {}).get('runai/project-id')
        if not pid:
            continue
        queues = (project.get('spec') or {}).get('queues') or []
        quotas = [q.get('resources', {}).get('gpu', {}).get('deserved') for q in queues]
        status = project.get('status') or {}
        allocated = (status.get('quotaStatus') or {}).get('allocated') or {}
        values = {}
        if quotas and all(isinstance(v, (float, int)) and v >= 0 for v in quotas):
            values['GPU_QUOTA'] = sum(quotas)
        if 'nvidia.com/gpu' in allocated:
            values['GPU_ALLOCATION'] = qty(allocated['nvidia.com/gpu'])
        result[str(pid)] = values
    return result
