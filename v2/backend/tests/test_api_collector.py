"""Tests for the background collector. No cluster, Loki or Run:ai needed.

Run from v2/backend:  python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from api.cache import TTLCache  # noqa: E402
from api.collector import Collector, Job, build_jobs, prewarm_logs  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class CountingLoki:
    def __init__(self):
        self.calls = 0

    def query(self, ns_prefix, text='', minutes=60, limit=300, exact=False, pod=None, cluster=None):
        self.calls += 1
        return {'namespace': ns_prefix or '*', 'limit': limit, 'call': self.calls}


class FakeKube:
    def __init__(self):
        self.calls = []

    def _record(self, name, *args):
        self.calls.append((name, args))
        return {}

    def snapshot(self):
        return self._record('snapshot')

    def namespace_names(self):
        return self._record('namespace_names')

    def workloads_health(self, namespaces, thresholds):
        return self._record('workloads_health', tuple(namespaces))

    def storage(self):
        return self._record('storage')

    def availability(self, days, level):
        return self._record('availability', days, level)

    def gpu_devices(self):
        return []


class FakeRunai:
    def metrics(self, projects):
        return {}

    def workloads(self, projects):
        return []


class FakeConfig:
    error = None

    def namespaces(self, view):
        return ['runai'] if view == 'downstream' else []

    def thresholds(self):
        return {'restartWarnAt': 3}


def make_state(log_ttl=20.0):
    loki = CountingLoki()
    down, up = FakeKube(), FakeKube()
    return State(api=FakeRunai(), projects=None, kube=down,
                 kube_views={'downstream': down, 'upstream': up},
                 dash_config=FakeConfig(),
                 loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                 loki=loki, insights=None, allowed_hosts={HOST}, log_ttl=log_ttl)


class Activity(unittest.TestCase):
    def test_idle_until_someone_uses_the_dashboard(self):
        clock = FakeClock()
        collector = Collector([], idle_seconds=900, clock=clock)
        self.assertFalse(collector.active())
        collector.note_request()
        self.assertTrue(collector.active())

    def test_goes_idle_after_the_window(self):
        clock = FakeClock()
        collector = Collector([], idle_seconds=900, clock=clock)
        collector.note_request()
        clock.now += 899
        self.assertTrue(collector.active())
        clock.now += 2
        self.assertFalse(collector.active())

    def test_overview_warms_only_its_own_caches_and_jobs_expire_individually(self):
        clock = FakeClock()
        state = make_state()
        state.collector = Collector(build_jobs(state), idle_seconds=60, clock=clock)
        client = TestClient(create_app(state), headers={'host': HOST})

        def active():
            return {j['name'] for j in client.get('/api/collector').json()['jobs'] if j['active']}

        for path in ('metrics?scope=cluster', 'workloads', 'kubernetes', 'workloads-health'):
            self.assertEqual(client.get('/api/' + path).status_code, 200)
        self.assertEqual(active(), {'runai-cluster-metrics', 'runai-workloads',
                                    'downstream-snapshot', 'downstream-workloads-health'})
        clock.now += 45
        client.get('/api/availability?cluster=upstream&days=30&level=kubernetes')
        client.get('/api/availability?days=7')
        client.get('/api/storage?cluster=invalid')
        clock.now += 20
        self.assertEqual(active(), {'upstream-availability-kubernetes'})

    def test_explicit_log_prewarming_still_follows_activity(self):
        collector = Collector(build_jobs(make_state(), 15))
        collector.note_request('/api/kubernetes')
        self.assertEqual({j['name'] for j in collector.status()['jobs'] if j['active']},
                         {'downstream-snapshot', 'upstream-logs', 'downstream-logs'})


class JobRuns(unittest.TestCase):
    def test_success_records_time_and_clears_error(self):
        attempts = []

        def flaky():
            attempts.append(1)
            if len(attempts) == 1:
                raise ValueError('secret detail that must not be stored')

        collector = Collector([], clock=FakeClock(), wall_clock=lambda: 1_700_000_000.0)
        job = Job('flaky', 30, flaky)
        collector.run_job(job)
        self.assertEqual(job.last_error, 'ValueError')
        self.assertIsNone(job.last_ok_at)
        collector.run_job(job)
        self.assertIsNone(job.last_error)
        self.assertEqual(job.last_ok_at, 1_700_000_000.0)

    def test_error_text_is_not_stored(self):
        def boom():
            raise RuntimeError('token=abc123 in the message')

        job = Job('boom', 30, boom)
        Collector([], clock=FakeClock()).run_job(job)
        self.assertEqual(job.last_error, 'RuntimeError')
        self.assertNotIn('abc123', job.last_error)

    def test_status_lists_every_job(self):
        jobs = [Job('a', 25, lambda: None), Job('b', 55, lambda: None)]
        status = Collector(jobs, clock=FakeClock()).status()
        self.assertEqual([j['name'] for j in status['jobs']], ['a', 'b'])
        self.assertFalse(status['active'])


class JobList(unittest.TestCase):
    def test_every_cached_read_has_a_job(self):
        state = make_state()
        names = {j.name for j in build_jobs(state)}
        for expected in ['runai-metrics', 'runai-workloads',
                         'downstream-snapshot', 'downstream-workloads-health', 'downstream-storage',
                         'downstream-availability-vm', 'downstream-availability-kubernetes',
                         'downstream-namespaces', 'upstream-snapshot']:
            self.assertIn(expected, names)
        self.assertFalse(any('logs' in n for n in names))  # prewarm is off by default

    def test_intervals_are_shorter_than_the_cache_time(self):
        # Cache times are 30 s (snapshot, workloads, metrics), 60 s (storage, availability), 300 s (namespaces).
        limits = {'snapshot': 30, 'workloads-health': 30, 'runai-metrics': 30, 'runai-workloads': 30,
                  'storage': 60, 'availability': 60, 'namespaces': 300}
        for job in build_jobs(make_state()):
            for suffix, cache_seconds in limits.items():
                if job.name.endswith(suffix) or suffix in job.name:
                    self.assertLess(job.interval, cache_seconds, job.name)

    def test_prewarm_longer_than_log_cache_is_refused(self):
        with self.assertRaises(ValueError):
            build_jobs(make_state(log_ttl=20), log_prewarm_seconds=60)

    def test_prewarm_adds_logs_jobs(self):
        names = {j.name for j in build_jobs(make_state(log_ttl=20), log_prewarm_seconds=15)}
        self.assertIn('downstream-logs', names)
        self.assertIn('upstream-logs', names)

    def test_no_runai_skips_only_runai_jobs(self):
        state = make_state()
        expected = {job.name for job in build_jobs(state)} - {'runai-cluster-metrics', 'runai-metrics', 'runai-workloads'}
        state.api = None
        self.assertEqual({job.name for job in build_jobs(state)}, expected)
        response = TestClient(create_app(state)).get('/api/kubernetes', headers={'host': HOST})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(state.kube.calls, [('snapshot', ())])


class PrewarmedLogs(unittest.TestCase):
    def test_prewarmed_entry_serves_the_default_logs_request(self):
        state = make_state()
        state.collector = Collector(build_jobs(state), idle_seconds=900)
        prewarm_logs(state, 'downstream')
        self.assertEqual(state.loki.calls, 1)
        client = TestClient(create_app(state))
        response = client.get('/api/logs?namespace=__all__&cluster=downstream&minutes=5', headers={'Host': HOST})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(state.loki.calls, 1)  # served from the warmed entry, no second Loki call


class Routes(unittest.TestCase):
    def test_collector_belongs_to_app_lifetime(self):
        state = make_state()
        state.collector = Mock(spec=Collector)
        app = create_app(state)
        state.collector.start.assert_not_called()
        with TestClient(app, headers={'host': HOST}) as client:
            state.collector.start.assert_called_once_with()
            self.assertEqual(client.get('/api/session').status_code, 200)
            state.collector.note_request.assert_not_called()
            self.assertEqual(client.get('/api/gpu').status_code, 200)
            state.collector.note_request.assert_called_once_with('/api/gpu', {})
            state.collector.stop.assert_not_called()
        state.collector.stop.assert_called_once_with()


    def test_page_request_marks_the_collector_active(self):
        state = make_state()
        state.collector = Collector([], idle_seconds=900)
        client = TestClient(create_app(state))
        self.assertFalse(state.collector.active())
        client.get('/api/gpu', headers={'Host': HOST})
        self.assertTrue(state.collector.active())

    def test_checking_status_does_not_mark_the_collector_active(self):
        state = make_state()
        state.collector = Collector([], idle_seconds=900)
        client = TestClient(create_app(state))
        response = client.get('/api/collector', headers={'Host': HOST})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['enabled'])
        self.assertFalse(state.collector.active())

    def test_status_reports_disabled_collector(self):
        state = make_state()
        state.collector = None
        response = TestClient(create_app(state)).get('/api/collector', headers={'Host': HOST})
        self.assertEqual(response.json(), {'enabled': False})


if __name__ == '__main__':
    unittest.main()
