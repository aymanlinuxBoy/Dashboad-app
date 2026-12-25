"""Exercise the real provider scheduling with offline, synchronized reads."""
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import Mock, patch

from api.runai_metrics import Runai
from dashboard_core.cache import StaleCache
from dashboard_core.kube_types import KubeError
from dashboard_core.kubernetes import Kube
from dashboard_core.runai import Runai as BaseRunai


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = StaleCache()
        self.cache._init_cache()

    def test_cold_read_shares_success_or_failure_and_allows_retry(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                joined = Event()

                class ObservedFuture(Future):
                    def result(self, timeout=None):
                        if not self.done():
                            joined.set()
                        return super().result(timeout=3)

                def read():
                    self.assertTrue(joined.wait(3))
                    if fail:
                        raise KubeError('offline')
                    return 'first'

                compute = Mock(side_effect=read)
                with patch('dashboard_core.cache.Future', ObservedFuture), ThreadPoolExecutor(2) as pool:
                    calls = [pool.submit(self.cache._cached, fail, 25, compute) for _ in range(2)]
                    for call in calls:
                        if fail:
                            with self.assertRaisesRegex(KubeError, 'offline'):
                                call.result(timeout=5)
                        else:
                            self.assertEqual(call.result(timeout=5), 'first')
                compute.assert_called_once()
                self.assertEqual(self.cache._cached(fail, 25, lambda: 'retry'), 'retry' if fail else 'first')

    def test_independent_keys_collect_together(self):
        gate = Barrier(2, timeout=3)
        with ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(self.cache._cached, key, 25, gate.wait) for key in ('a', 'b')]
            self.assertEqual(sorted(call.result(timeout=5) for call in calls), [0, 1])

    def test_one_background_refresh_keeps_previous_value_on_failure(self):
        started, release = Event(), Event()

        def refresh():
            started.set()
            if not release.wait(3):
                raise TimeoutError()
            raise KubeError('offline')

        self.cache._cached('key', 30, lambda: 'previous')
        compute = Mock(side_effect=refresh)
        try:
            self.assertEqual(self.cache._cached('key', 0, compute), 'previous')
            self.assertTrue(started.wait(3))
            pending = self.cache._swr_busy['key']
            self.assertEqual(self.cache._cached('key', 0, compute), 'previous')
        finally:
            release.set()
        with self.assertRaises(KubeError):
            pending.result(timeout=3)
        compute.assert_called_once()
        self.assertEqual(self.cache._cached('key', 30, compute), 'previous')


class ProviderTests(unittest.TestCase):
    def test_gpu_exporters_overlap_keep_partial_data_and_refresh_on_expiry(self):
        kube = Kube('fake', 'test')
        kube._run = Mock(return_value={'items': [
            {'metadata': {'name': name}, 'spec': {'nodeName': name}, 'status': {'phase': phase}}
            for name, phase in [('b', 'Running'), ('a', 'Running'), ('c', 'Pending')]
        ]})
        gate = Barrier(2, timeout=3)

        def read(path):
            gate.wait()
            if '/b:' in path:
                raise KubeError('offline')
            return 'DCGM_FI_DEV_GPU_UTIL{gpu="0",pod="worker"} 0\nDCGM_FI_DEV_FB_USED{gpu="0"} 32'

        kube._raw_text = Mock(side_effect=read)
        with patch('dashboard_core.cache.time.monotonic', return_value=100) as clock:
            report = kube.gpu_devices()
            self.assertEqual(report['avgUtilPct'], 0)
            self.assertEqual(report['devices'][0]['fbUsedMiB'], 32)
            self.assertEqual(report['devices'][0]['pod'], 'worker')
            self.assertEqual(report['errors'], {'b': 'offline'})
            self.assertEqual(kube._raw_text.call_count, 2)
            clock.return_value = 124
            self.assertIs(kube.gpu_devices(), report)
            kube._run.side_effect = KubeError('unavailable')
            clock.return_value = 125
            self.assertEqual(kube.gpu_devices()['errors'], {'exporters': 'unavailable'})
            self.assertEqual(kube._run.call_count, 2)

    def test_project_queries_overlap_preserve_order_and_share_fallback(self):
        kube = Mock()
        kube._run.return_value = {'items': []}
        api = Runai('fake', 'fake', kube=kube)
        api._paged = Mock(return_value=[{'id': name, 'name': name} for name in 'cba'])
        gate = Barrier(3, timeout=3)

        def read(path):
            gate.wait()
            if '/b/' in path:
                raise TimeoutError()
            return {'measurements': []}

        api._get = read
        with patch.object(BaseRunai, '_metrics_now', return_value={'sections': {}, 'errors': {}, 'window': {}}):
            report = api._metrics_now({'c', 'a', 'b', 'missing'})
        rows = report['sections']['projectQuota']
        self.assertEqual(list(rows), ['a', 'b', 'c', 'missing'])
        self.assertEqual(rows['b']['error'], 'Cannot reach Run:ai')
        self.assertEqual(rows['missing']['error'], 'project not found')
        self.assertIn('2 projects', report['errors']['projectHistory'])
        kube._run.assert_called_once()
