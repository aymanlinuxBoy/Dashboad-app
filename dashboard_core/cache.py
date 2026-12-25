"""Response caching for monitoring clients."""
import threading
import time
from concurrent.futures import Future


class StaleCache:
    """Shared stale-while-revalidate cache, used by the Run:ai and Kubernetes clients."""

    def _init_cache(self):
        self._swr, self._swr_lock, self._swr_busy = {}, threading.Lock(), {}

    def _cached(self, key, ttl, compute, *, allow_stale=True):
        """Share one collection per key. Only cold or strict reads wait for it.

        By default an expired entry is served while one background thread refreshes
        it. A failed refresh leaves the previous entry intact for the next retry.
        """
        with self._swr_lock:
            entry = self._swr.get(key)
            if entry and time.monotonic() - entry[0] < ttl:
                return entry[1]
            pending = self._swr_busy.get(key)
            owner = pending is None
            if owner:
                pending = self._swr_busy[key] = Future()

        background = entry is not None and allow_stale
        if not owner:
            return entry[1] if background else pending.result()

        def fail(error):
            # A caller woken by this failure can immediately retry the key.
            with self._swr_lock:
                del self._swr_busy[key]
            pending.set_exception(error)

        def collect():
            try:
                value = compute()
            except BaseException as error:
                fail(error)
                if not isinstance(error, Exception):
                    raise
            else:
                with self._swr_lock:
                    self._swr[key] = (time.monotonic(), value)
                    del self._swr_busy[key]
                pending.set_result(value)

        if background:
            try:
                threading.Thread(target=collect, daemon=True).start()
            except RuntimeError as error:
                fail(error)
            return entry[1]
        collect()
        return pending.result()
