"""Read Loki samples for the React dashboard through its configured gateway."""
import json
import subprocess
import time
from urllib.parse import urlencode

from api.cache import TTLCache
from dashboard_core.kube_types import KubeError
from dashboard_core.log_insights import LogInsights as BaseLogInsights
from dashboard_core.loki import LOKI_SERVICE_PATH, Loki as BaseLoki

SMALL_SAMPLE = 100


class LogUnavailable(KubeError):
    """A read can be retried without changing the requested time range."""


class Loki(BaseLoki):
    def _read(self, logql, start, end, limit, seconds):
        path = LOKI_SERVICE_PATH + '/loki/api/v1/query_range?' + urlencode({
            'query': logql, 'start': start, 'end': end, 'limit': limit, 'direction': 'backward',
        })
        cmd = [self.kubectl, '--context', self.context, f'--request-timeout={seconds}s',
               'get', '--raw', path]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=seconds + 1)
        except subprocess.TimeoutExpired:
            raise LogUnavailable('The Loki gateway timed out.') from None
        except OSError:
            raise KubeError('The dashboard could not start kubectl for log queries.') from None

        if result.returncode:
            # Never pass kubectl output, query parameters or log payloads to the client.
            error = result.stderr.lower()
            if b'forbidden' in error or b'unauthorized' in error:
                raise KubeError('The dashboard does not have access to the Loki gateway.')
            if b'(notfound)' in error or b'does not exist' in error:
                raise KubeError('The configured logging cluster or Loki gateway was not found.')
            if b'(badrequest)' in error:
                raise KubeError('Loki rejected the log query.')
            if b'too many requests' in error or b'toomanyrequests' in error:
                raise KubeError('Loki is rate limiting queries. Try again shortly.')
            if any(reason in error for reason in (b'timeout', b'timed out', b'deadline exceeded')):
                raise LogUnavailable('The Loki gateway timed out.')
            raise LogUnavailable('The Loki gateway did not complete the request.')
        try:
            body = json.loads(result.stdout)
            streams = body['data']['result']
            if (body['status'] != 'success' or not isinstance(streams, list)
                    or not all(isinstance(s, dict) and isinstance(s.get('values'), list) for s in streams)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise LogUnavailable('The Loki gateway returned an incomplete response.') from None
        return body

    def _fetch_sample(self, logql, minutes, limit):
        end = time.time_ns()
        start = end - minutes * 60 * 10**9
        # The base client adds a line filter for a namespace or pod. These can be
        # sparse, so only probe the latest minute for unfiltered cluster streams.
        recent = logql.endswith('}') and minutes > 1
        # Two attempts per size. Including the smaller fallback in the API,
        # allow at most 44s for kubectl processes plus two short retry delays.
        timeouts = (7, 11) if limit <= SMALL_SAMPLE else (8, 14)
        for attempt, seconds in enumerate(timeouts):
            last = attempt == len(timeouts) - 1
            # A short sample is equivalent only if it fills the backward limit.
            # Reserve the last attempt for the entire window, even after timeouts.
            since = end - 60 * 10**9 if recent and not last else start
            try:
                body = self._read(logql, since, end, limit, seconds)
            except LogUnavailable:
                if last:
                    raise
                time.sleep(0.25)
                continue
            if since > start and sum(len(s['values']) for s in body['data']['result']) < limit:
                recent = False
                continue
            return body, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end / 10**9))


class LogInsights(BaseLogInsights):
    """Keep smaller reports separate, so the next full query tries Loki again."""

    def __init__(self, loki, agent):
        super().__init__(loki, agent)
        self.reports = TTLCache(max_entries=32)

    def report(self, view, loki_cluster, ns_prefix, text, exact, limit):
        key = (view, loki_cluster, ns_prefix, text, exact, limit)
        return self.reports.get_or_compute(key, 60, lambda: self._build(*key))
