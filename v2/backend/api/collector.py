"""Background collector: keeps the in-memory caches warm while the dashboard is in use.

Each job calls the same client method a page request calls, so the result lands in the same cache
and the next page load is served from it. Rules:

- Each cache is kept warm only after someone has requested that data recently. Explicitly
  configured Loki prewarming follows the selected cluster in registry mode.
- A bounded pool serves due jobs so adding clusters does not allocate a thread per job.
- A failed run is recorded by exception type only. Messages are not stored, because they can
  contain paths or command output.
- The cache keeps the last good value when a refresh fails, so a failed job does not blank a panel.
"""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from api.cache import logs_cache_key


@dataclass
class Job:
    name: str
    interval: float                 # seconds between runs; keep it below the cache time-to-live
    run: Callable[[], None]
    last_run: Optional[float] = None    # monotonic clock, used for scheduling
    last_ok_at: Optional[float] = None  # wall clock, shown in the status
    last_error: Optional[str] = None    # exception type name only
    last_requested: Optional[float] = None


def requested_job(path, params, default='downstream'):
    """Match the cache key populated by a successful dashboard request."""
    if path == '/api/metrics' and params.get('scope') == 'cluster':
        return 'runai-cluster-metrics'
    if path in ('/api/metrics', '/api/workloads'):
        return 'runai-' + path.rsplit('/', 1)[1]
    view = params.get('cluster') or default
    if path == '/api/availability' and params.get('days') == '30':
        return view + '-availability-' + (params.get('level') or 'vm')
    suffix = {'/api/kubernetes': 'snapshot', '/api/workloads-health': 'workloads-health',
              '/api/storage': 'storage', '/api/namespaces': 'namespaces'}.get(path)
    return view + '-' + suffix if suffix else None


class Collector:
    def __init__(self, jobs, idle_seconds=900.0, clock=time.monotonic, wall_clock=time.time,
                 default='downstream', scoped_logs=False):
        self.jobs = list(jobs)
        self.default = default
        self.scoped_logs = scoped_logs
        self.idle_seconds = idle_seconds
        self._clock = clock
        self._wall_clock = wall_clock
        self._last_request = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def note_request(self, path='', params=None):
        params = params or {}
        requested = requested_job(path, params, self.default)
        log_job = (params.get('cluster') or self.default) + '-logs'
        with self._lock:
            now = self._last_request = self._clock()
            for job in self.jobs:
                if job.name == requested or (job.name == log_job if self.scoped_logs else job.name.endswith('-logs')):
                    job.last_requested = now

    def active(self, now=None):
        now = self._clock() if now is None else now
        with self._lock:
            last = self._last_request
        return last is not None and now - last < self.idle_seconds

    def job_active(self, job, now):
        with self._lock:
            return job.last_requested is not None and now - job.last_requested < self.idle_seconds

    def run_job(self, job):
        job.last_run = self._clock()
        try:
            job.run()
        except Exception as e:  # one failing job must not stop the others
            job.last_error = type(e).__name__
        else:
            job.last_ok_at = self._wall_clock()
            job.last_error = None

    def _loop(self):
        # Queue each job at most once, even if a provider takes longer than its interval.
        pending = {}
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix='collector') as pool:
            while not self._stop.is_set():
                now = self._clock()
                for job in self.jobs:
                    previous = pending.get(job.name)
                    if previous and not previous.done():
                        continue
                    due = job.last_run is None or now - job.last_run >= job.interval
                    if due and self.job_active(job, now):
                        pending[job.name] = pool.submit(self._refresh, job)
                self._stop.wait(1.0)

    def _refresh(self, job):
        if not self._stop.is_set() and self.job_active(job, self._clock()):
            self.run_job(job)

    def start(self):
        threading.Thread(target=self._loop, name='collector', daemon=True).start()

    def stop(self):
        self._stop.set()

    def status(self):
        return {
            'idleSeconds': self.idle_seconds,
            'active': self.active(),
            'jobs': [{
                'name': j.name,
                'active': self.job_active(j, self._clock()),
                'intervalSeconds': j.interval,
                'lastOkAt': j.last_ok_at,
                'lastError': j.last_error,
            } for j in self.jobs],
        }


def prewarm_logs(state, view):
    """Runs the default all-namespace log query into the same cache key the /api/logs route uses."""
    loki_cluster = state.loki_cluster[view]
    key = logs_cache_key(view, loki_cluster, None, '', False, 300, None, minutes=5)
    state.log_cache.get_or_compute(key, state.log_ttl, lambda: state.loki.query(
        None, '', limit=300, exact=False, pod=None, cluster=loki_cluster, minutes=5))


def build_jobs(state, log_prewarm_seconds=0.0):
    """Jobs for every cached read. Intervals are shorter than each cache's time-to-live."""
    if log_prewarm_seconds and log_prewarm_seconds > state.log_ttl:
        raise ValueError('LOG_PREWARM_SECONDS (%s) must not exceed LOG_CACHE_SECONDS (%s), '
                         'or the warmed logs would expire before they are used.'
                         % (log_prewarm_seconds, state.log_ttl))
    jobs = []
    providers = state.providers
    if providers.metrics is not None:
        jobs.append(Job('runai-cluster-metrics', 25, lambda: providers.metrics.metrics(set())))
        jobs.append(Job('runai-metrics', 25, lambda: providers.metrics.metrics(state.projects)))
    if providers.workloads is not None:
        jobs.append(Job('runai-workloads', 25, lambda: providers.workloads.workloads(state.projects)))
    for view, kube in state.kube_views.items():
        jobs += [
            Job(view + '-snapshot', 25, kube.snapshot),                             # cache 30 s
            Job(view + '-workloads-health', 25,
                lambda v=view, k=kube: k.workloads_health(state.dash_config.namespaces(v),
                                                          state.dash_config.thresholds())),  # cache 30 s
            Job(view + '-storage', 55, kube.storage),                               # cache 60 s
            Job(view + '-namespaces', 240, kube.namespace_names),                   # cache 300 s
        ]
        provider = providers.availability.get(view)
        if provider is not None:
            for level in ('vm', 'kubernetes'):
                jobs.append(Job(view + '-availability-' + level, 55,
                                lambda p=provider, mode=level: p.availability(30, mode)))
        if view in state.loki_cluster and log_prewarm_seconds > 0:
            jobs.append(Job(view + '-logs', log_prewarm_seconds, lambda v=view: prewarm_logs(state, v)))
    return jobs
