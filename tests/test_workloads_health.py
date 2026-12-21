"""Tests for the Kubernetes resources tab backend. Standard library only.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dashboard_core.config import DEFAULT_THRESHOLDS, DashboardConfig, _parse_dashboard_config
from dashboard_core.kube_types import KubeError
from dashboard_core.kubernetes import Kube
from dashboard_core.runai import Runai
from dashboard_core.workload_health import _owned_by

ROOT = Path(__file__).resolve().parent.parent
REAL_CONFIG = ROOT / 'config' / 'dashboard.json'


def valid(**overrides):
    base = {'clusters': {'downstream': {'namespaces': {'runai': True}}}, 'thresholds': {}}
    base.update(overrides)
    return json.dumps(base)


class ParseConfig(unittest.TestCase):
    def test_shipped_config_parses_with_per_cluster_lists(self):
        cfg = _parse_dashboard_config(REAL_CONFIG.read_text())
        self.assertIn('runai', cfg['clusters']['downstream']['namespaces'])
        self.assertNotIn('kube-system', cfg['clusters']['downstream']['namespaces'])  # set to false
        self.assertNotIn('runai', cfg['clusters']['upstream']['namespaces'])  # not on upstream
        self.assertIn('monitoring', cfg['clusters']['upstream']['namespaces'])

    def test_rejects_non_boolean_toggle(self):
        with self.assertRaises(ValueError):
            _parse_dashboard_config(valid(clusters={'downstream': {'namespaces': {'runai': 'yes'}}}))

    def test_rejects_invalid_namespace_name(self):
        with self.assertRaises(ValueError):
            _parse_dashboard_config(valid(clusters={'downstream': {'namespaces': {'Bad_Name': True}}}))

    def test_rejects_unknown_cluster_and_unknown_keys(self):
        with self.assertRaises(ValueError):
            _parse_dashboard_config(valid(clusters={'staging': {'namespaces': {'runai': True}}}))
        with self.assertRaises(ValueError):
            _parse_dashboard_config(json.dumps({'clusters': {}, 'extra': 1}))

    def test_rejects_bad_thresholds(self):
        for bad in ({'restartWarnAt': -1}, {'restartWarnAt': 'three'}, {'restartWarnAt': True},
                    {'notAThreshold': 2}):
            with self.assertRaises(ValueError, msg=str(bad)):
                _parse_dashboard_config(valid(thresholds=bad))

    def test_rejects_invalid_json(self):
        with self.assertRaises(ValueError):
            _parse_dashboard_config('{"clusters": ')


class ConfigFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'dashboard.json')

    def tearDown(self):
        self.dir.cleanup()

    def write(self, text, bump=0):
        Path(self.path).write_text(text)
        if bump:  # make sure the mtime changes even on fast filesystems
            t = os.stat(self.path).st_mtime + bump
            os.utime(self.path, (t, t))

    def test_missing_file_reports_error_and_monitors_nothing(self):
        cfg = DashboardConfig(self.path)
        self.assertEqual(cfg.namespaces('downstream'), [])
        self.assertIn('no config file', cfg.error)

    def test_invalid_edit_keeps_last_good_configuration(self):
        self.write(valid(), bump=0)
        cfg = DashboardConfig(self.path)
        self.assertEqual(cfg.namespaces('downstream'), ['runai'])
        self.assertIsNone(cfg.error)
        self.write('{"clusters": {"downstream": {"namespaces": {"runai": "maybe"}}}}', bump=5)
        self.assertEqual(cfg.namespaces('downstream'), ['runai'])
        self.assertIn('must be true or false', cfg.error)

    def test_fixing_the_file_clears_the_error(self):
        self.write('not json', bump=0)
        cfg = DashboardConfig(self.path)
        cfg.get()  # the error is recorded when the file is read
        self.assertIsNotNone(cfg.error)
        self.write(valid(), bump=5)
        self.assertEqual(cfg.namespaces('downstream'), ['runai'])
        self.assertIsNone(cfg.error)

    def test_unknown_cluster_has_no_namespaces(self):
        self.write(valid(), bump=0)
        self.assertEqual(DashboardConfig(self.path).namespaces('upstream'), [])


class OwnerMatching(unittest.TestCase):
    @staticmethod
    def pod(owner_kind, owner_name):
        return {'metadata': {'name': 'p', 'ownerReferences': [{'kind': owner_kind, 'name': owner_name}]}}

    def test_deployment_claims_only_its_replicaset(self):
        owned = _owned_by
        self.assertTrue(owned(self.pod('ReplicaSet', 'web-7d9f8'), 'Deployment', 'web'))
        self.assertFalse(owned(self.pod('ReplicaSet', 'web-api-5c4b'), 'Deployment', 'web'))

    def test_daemonset_pods_are_not_claimed_by_a_deployment_of_the_same_name(self):
        owned = _owned_by
        self.assertFalse(owned(self.pod('DaemonSet', 'web'), 'Deployment', 'web'))
        self.assertTrue(owned(self.pod('DaemonSet', 'web'), 'DaemonSet', 'web'))


class FakeKube(Kube):
    """Kube that answers from a fixed table instead of calling kubectl."""

    def __init__(self, namespaces, items_by_ns, existing):
        super().__init__('kubectl', 'test')
        self.items_by_ns, self.existing = items_by_ns, existing

    def _run(self, args):
        if args[:2] == ['get', 'namespaces']:
            return {'items': [{'metadata': {'name': n}} for n in self.existing]}
        ns = args[args.index('-n') + 1]
        if ns not in self.items_by_ns:
            raise KubeError('kubectl error (exit 1)')
        return {'items': self.items_by_ns[ns]}


class WorkloadsHealth(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc)
        self.now = now

        def ts(dt):
            return dt.strftime('%Y-%m-%dT%H:%M:%SZ')

        self.items = [
            {'kind': 'Deployment', 'metadata': {'name': 'healthy'}, 'spec': {'replicas': 1},
             'status': {'readyReplicas': 1, 'updatedReplicas': 1, 'conditions': []}},
            {'kind': 'Deployment', 'metadata': {'name': 'crashing'}, 'spec': {'replicas': 1},
             'status': {'readyReplicas': 0, 'updatedReplicas': 1, 'conditions': []}},
            {'kind': 'Pod', 'metadata': {'name': 'healthy-1', 'ownerReferences': [
                {'kind': 'ReplicaSet', 'name': 'healthy-6f7'}]},
             'spec': {'nodeName': 'n1'},
             'status': {'phase': 'Running', 'conditions': [{'type': 'Ready', 'status': 'True'}],
                        'containerStatuses': [{'name': 'c', 'restartCount': 0, 'state': {'running': {}}}]}},
            {'kind': 'Pod', 'metadata': {'name': 'crashing-1', 'ownerReferences': [
                {'kind': 'ReplicaSet', 'name': 'crashing-9c2'}]},
             'spec': {'nodeName': 'n1'},
             'status': {'phase': 'Running',
                        'conditions': [{'type': 'Ready', 'status': 'False',
                                        'lastTransitionTime': ts(now - timedelta(minutes=10))}],
                        'containerStatuses': [{'name': 'c', 'restartCount': 7,
                                               'state': {'waiting': {'reason': 'CrashLoopBackOff'}}}]}},
        ]

    def test_healthy_and_crashing_workloads(self):
        kube = FakeKube(['ns1'], {'ns1': self.items}, existing=['ns1'])
        result = kube.workloads_health(['ns1'], DEFAULT_THRESHOLDS)
        by = {w['name']: w for w in result['workloads']}
        self.assertIsNone(by['healthy']['severity'])
        self.assertEqual(by['crashing']['severity'], 'critical')
        self.assertEqual([p['name'] for p in by['crashing']['pods']], ['crashing-1'])
        self.assertTrue(any(w['severity'] == 'critical' for w in result['warnings']))

    def test_missing_namespace_is_reported_and_skipped(self):
        kube = FakeKube(['ns1'], {'ns1': self.items}, existing=['ns1'])
        result = kube.workloads_health(['ns1', 'gone'], DEFAULT_THRESHOLDS)
        self.assertEqual(result['notFound'], ['gone'])
        self.assertEqual(result['errors'], {})
        self.assertTrue(result['workloads'])

    def test_namespace_calls_run_in_parallel(self):
        import time

        class SlowKube(FakeKube):
            def _run(self, args):
                if args[:2] != ['get', 'namespaces']:
                    time.sleep(0.3)  # each kubectl call takes 0.3s, like a slow cluster
                return super()._run(args)

        names = ['n%d' % i for i in range(7)]
        kube = SlowKube(names, {n: self.items for n in names}, existing=names)
        started = time.monotonic()
        result = kube.workloads_health(names, DEFAULT_THRESHOLDS)
        elapsed = time.monotonic() - started
        # Sequential would be 7 * 0.3 = 2.1s; with 5 workers it is two rounds, about 0.6s.
        self.assertLess(elapsed, 1.5, 'namespace calls look sequential (%.2fs)' % elapsed)
        self.assertEqual(len(result['workloads']), 7 * 2)  # same results as sequential
        self.assertEqual(result['errors'], {})

    def test_one_failing_namespace_does_not_blank_the_others(self):
        kube = FakeKube(['ns1', 'ns2'], {'ns1': self.items}, existing=['ns1', 'ns2'])
        result = kube.workloads_health(['ns1', 'ns2'], DEFAULT_THRESHOLDS)
        self.assertIn('ns2', result['errors'])
        self.assertTrue(result['workloads'])


class StaleWhileRevalidate(unittest.TestCase):
    def setUp(self):
        self.kube = Kube('kubectl', 'test')
        self.calls = []

    def compute(self, value, delay=0.0, fail=False):
        def f():
            import time as _t
            self.calls.append(value)
            _t.sleep(delay)
            if fail:
                raise RuntimeError('boom')
            return value
        return f

    def wait_idle(self, key, timeout=2.0):
        import time as _t
        end = _t.monotonic() + timeout
        while key in self.kube._swr_busy and _t.monotonic() < end:
            _t.sleep(0.01)

    def test_first_load_computes_and_waits(self):
        self.assertEqual(self.kube._cached('k', 30, self.compute('v1')), 'v1')
        self.assertEqual(self.calls, ['v1'])

    def test_fresh_entry_does_not_recompute(self):
        self.kube._cached('k', 30, self.compute('v1'))
        self.assertEqual(self.kube._cached('k', 30, self.compute('v2')), 'v1')
        self.assertEqual(self.calls, ['v1'])

    def test_stale_entry_returns_at_once_and_refreshes_in_background(self):
        self.kube._cached('k', 0, self.compute('v1'))  # ttl 0: already stale
        started = time.monotonic()
        got = self.kube._cached('k', 0, self.compute('v2', delay=0.5))
        self.assertLess(time.monotonic() - started, 0.2, 'stale read must not wait for the refresh')
        self.assertEqual(got, 'v1')
        self.wait_idle('k')
        self.assertEqual(self.kube._swr['k'][1], 'v2')

    def test_only_one_background_refresh_per_key(self):
        self.kube._cached('k', 0, self.compute('v1'))
        for _ in range(5):
            self.kube._cached('k', 0, self.compute('vX', delay=0.3))
        self.wait_idle('k')
        self.assertEqual(self.calls.count('vX'), 1)

    def test_failed_background_refresh_keeps_previous_value(self):
        self.kube._cached('k', 0, self.compute('v1'))
        self.kube._cached('k', 0, self.compute('v2', fail=True))
        self.wait_idle('k')
        self.assertEqual(self.kube._swr['k'][1], 'v1')
        self.assertNotIn('k', self.kube._swr_busy)


class CachedClients(unittest.TestCase):
    def test_runai_workload_list_is_cached(self):
        api = Runai('id', 'secret', 'http://x')
        calls = []
        api._all_workloads = lambda: calls.append(1) or [
            {'id': 'w1', 'name': 'a', 'projectName': 'p', 'phase': 'Running'}]
        first = api.workloads(None)
        second = api.workloads(None)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1, 'second call should come from the cache')

    def test_availability_is_cached_per_window(self):
        kube = Kube('kubectl', 'test')
        counts = {'range': 0}

        def fake_range(expr, start, end, step):
            counts['range'] += 1
            return []

        kube._prom_range = fake_range
        kube._prom = lambda expr: []
        kube._prom_retention_seconds = lambda: 864000
        kube.availability(35, 'vm')
        after_first = counts['range']
        kube.availability(35, 'vm')
        self.assertEqual(counts['range'], after_first, 'repeat call should not query Prometheus again')
        kube.availability(7, 'vm')  # a different window is a different cache entry
        self.assertGreater(counts['range'], after_first)

    def test_availability_rejects_unknown_level(self):
        with self.assertRaises(ValueError):
            Kube('kubectl', 'test').availability(35, 'bogus')


class MetricsFallback(unittest.TestCase):
    def test_failed_section_keeps_last_good_value(self):
        api = Runai('id', 'secret', 'http://x')
        state = {'fail': False}

        def get(path):
            if state['fail']:
                raise TimeoutError('slow')
            return {'measurements': [], 'values': [{'value': 2}]}

        api._get = get
        api._cluster_uuid = lambda: 'u'
        api._cluster = lambda: {'name': 'c', 'version': '1'}
        api._gpu_inventory = lambda: {'byType': [], 'nodes': []}
        api._paged = lambda path, key, **kw: []

        good = api._metrics_now(None)          # every section works
        self.assertEqual(good['errors'], {})
        state['fail'] = True
        bad = api._metrics_now(None)           # Run:ai now times out
        self.assertEqual(bad['sections']['nodes'], good['sections']['nodes'])
        self.assertIn('showing the last successful value', bad['errors']['nodes'])


if __name__ == '__main__':
    unittest.main()
