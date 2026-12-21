"""Tests for the /api/logs cache in the FastAPI backend. No cluster or Loki needed.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from api.cache import TTLCache  # noqa: E402
from dashboard_core.kube_types import KubeError  # noqa: E402
from api.state import State  # noqa: E402

HOST = '127.0.0.1:8088'


class CountingLoki:
    def __init__(self):
        self.calls = 0
        self.fail_next = False

    def query(self, ns_prefix, text='', minutes=60, limit=300, exact=False, pod=None, cluster=None):
        self.calls += 1
        if self.fail_next:
            self.fail_next = False
            raise KubeError('loki down')
        return {'namespace': ns_prefix or '*', 'text': text, 'limit': limit, 'call': self.calls}


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_app(log_ttl=20.0):
    loki = CountingLoki()
    down = SimpleNamespace()
    state = State(api=None, projects=None, kube=down,
                  kube_views={'downstream': down, 'upstream': down},
                  dash_config=None,
                  loki_cluster={'downstream': 'downstream', 'upstream': 'local'},
                  loki=loki, insights=None, allowed_hosts={HOST}, log_ttl=log_ttl)
    return state, loki, TestClient(create_app(state))


class LogsCache(unittest.TestCase):
    def get(self, client, path):
        return client.get(path, headers={'Host': HOST})

    def test_repeated_query_calls_loki_once(self):
        _, loki, client = make_app()
        first = self.get(client, '/api/logs?namespace=runai&q=error')
        second = self.get(client, '/api/logs?namespace=runai&q=error')
        self.assertEqual(first.json(), second.json())
        self.assertEqual(loki.calls, 1)

    def test_different_parameters_are_cached_separately(self):
        _, loki, client = make_app()
        self.get(client, '/api/logs?namespace=runai&q=error')
        self.get(client, '/api/logs?namespace=runai&q=warn')
        self.get(client, '/api/logs?namespace=monitoring&q=error')
        self.get(client, '/api/logs?namespace=runai&q=error&cluster=upstream')
        self.assertEqual(loki.calls, 4)

    def test_errors_are_not_cached(self):
        _, loki, client = make_app()
        loki.fail_next = True
        failed = self.get(client, '/api/logs?namespace=runai')
        self.assertEqual(failed.status_code, 502)
        recovered = self.get(client, '/api/logs?namespace=runai')
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(loki.calls, 2)

    def test_zero_ttl_disables_the_cache(self):
        _, loki, client = make_app(log_ttl=0)
        self.get(client, '/api/logs?namespace=runai')
        self.get(client, '/api/logs?namespace=runai')
        self.assertEqual(loki.calls, 2)

    def test_log_insights_is_not_cached_here(self):
        # The analysis has its own 60-second cache in LogInsights, so the route does not add another.
        state, loki, client = make_app()
        state.insights = SimpleNamespace(report=lambda *a: {'ok': True})
        self.get(client, '/api/log-insights?namespace=runai')
        self.get(client, '/api/log-insights?namespace=runai')
        self.assertEqual(len(state.log_cache), 0)


class TTLCacheUnit(unittest.TestCase):
    def test_entry_expires_after_ttl(self):
        clock = FakeClock()
        cache = TTLCache(clock=clock)
        calls = []
        compute = lambda: calls.append(1) or len(calls)
        self.assertEqual(cache.get_or_compute('k', 10, compute), 1)
        clock.now += 9
        self.assertEqual(cache.get_or_compute('k', 10, compute), 1)  # still fresh
        clock.now += 2
        self.assertEqual(cache.get_or_compute('k', 10, compute), 2)  # expired, recomputed

    def test_size_is_bounded_and_least_recent_is_dropped(self):
        cache = TTLCache(max_entries=2, clock=FakeClock())
        cache.get_or_compute('a', 60, lambda: 'a')
        cache.get_or_compute('b', 60, lambda: 'b')
        cache.get_or_compute('a', 60, lambda: 'a2')  # touches 'a', so 'b' is now least recent
        cache.get_or_compute('c', 60, lambda: 'c')   # evicts 'b'
        self.assertEqual(len(cache), 2)
        self.assertEqual(cache.get_or_compute('a', 60, lambda: 'a-again'), 'a')  # still cached
        self.assertEqual(cache.get_or_compute('c', 60, lambda: 'c-again'), 'c')  # still cached
        self.assertEqual(cache.get_or_compute('b', 60, lambda: 'b-again'), 'b-again')  # was evicted


if __name__ == '__main__':
    unittest.main()
