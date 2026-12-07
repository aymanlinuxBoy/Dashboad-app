"""A small time-based cache for responses that are slow to produce, such as Loki queries.

Entries expire after a time-to-live. The cache holds a fixed number of entries and drops the least
recently used one when full. An exception from the compute function is raised to the caller and is
never stored, so a failed query is retried on the next request.

Concurrent requests for the same key share one in-flight computation.
"""
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future


def logs_cache_key(view, loki_cluster, ns_prefix, text, exact, limit, pod, minutes=60):
    """One key builder for /api/logs and the background prewarm, so both hit the same entry."""
    return ('logs', view, loki_cluster, ns_prefix, text, exact, limit, pod, minutes)


class TTLCache:
    def __init__(self, max_entries=64, clock=time.monotonic):
        self._entries = OrderedDict()  # key -> (stored_at, value)
        self._pending = {}
        self._lock = threading.Lock()
        self._max = max_entries
        self._clock = clock

    def get_or_compute(self, key, ttl, compute):
        if ttl <= 0:
            return compute()
        now = self._clock()
        with self._lock:
            hit = self._entries.get(key)
            if hit is not None and now - hit[0] < ttl:
                self._entries.move_to_end(key)
                return hit[1]
            pending = self._pending.get(key)
            owner = pending is None
            if owner:
                pending = self._pending[key] = Future()
        if not owner:
            return pending.result()
        try:
            value = compute()
            with self._lock:
                self._entries[key] = (self._clock(), value)
                self._entries.move_to_end(key)
                while len(self._entries) > self._max:
                    self._entries.popitem(last=False)
            pending.set_result(value)
            return value
        except BaseException as error:
            pending.set_exception(error)
            raise
        finally:
            with self._lock:
                del self._pending[key]

    def __len__(self):
        with self._lock:
            return len(self._entries)
