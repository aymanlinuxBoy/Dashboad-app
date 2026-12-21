"""Response caching for monitoring clients."""
import threading
import time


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
