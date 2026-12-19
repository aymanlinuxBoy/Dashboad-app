"""Data sources added from the UI, and a read-only PromQL proxy for them.

A data source is a Prometheus-compatible HTTP API (for example Prometheus or Thanos Query) that the
user registers with a name and a base URL. Only query_range is forwarded. Redirects are refused, so
a registered URL cannot bounce the backend to another address. Responses are cached briefly, and
the number of series, points and the time range are capped, so one panel cannot overload the source.

Only in-cluster addresses are accepted: the host must end with one of ALLOWED_SUFFIXES (by default the
monitoring namespace). Without this, a registered URL could point the backend at any internal service
or at a cloud metadata address. Each new source must answer its readiness endpoint before it is saved.

Stage 1 has no login, so anyone who can reach the dashboard can add a source and run PromQL.
"""
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from api.cache import TTLCache

NAME_MAX = 40
URL_MAX = 300
EXPR_MAX = 1000
MAX_MINUTES = 7 * 24 * 60
MIN_STEP = 15
MAX_POINTS = 1000
MAX_SERIES = 20
TIMEOUT = 10.0
RESULT_TTL = 25.0
SOURCE_LIMIT = 20
# Host suffixes a data source may use. Set DATASOURCE_HOSTS (comma-separated) to change them.
DEFAULT_SUFFIXES = '.monitoring.svc,.monitoring.svc.cluster.local'
ALLOWED_SUFFIXES = tuple(s.strip().lower() for s in os.environ.get('DATASOURCE_HOSTS', DEFAULT_SUFFIXES).split(',')
                         if s.strip())

ID_PATTERN = re.compile(r'^ds-[0-9a-f]{8}$')


class DataSourceError(ValueError):
    """Bad input or an unreachable source. The message is shown to the user."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DataSourceError('The data source redirected the request. Register its final address instead.')


_OPENER = urllib.request.build_opener(_NoRedirect)


def validate_url(raw):
    url = (raw or '').strip().rstrip('/')
    if not url or len(url) > URL_MAX:
        raise DataSourceError('Enter a URL of up to %d characters.' % URL_MAX)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise DataSourceError('The URL must start with http:// or https:// and include a host.')
    if parts.username or parts.password:
        raise DataSourceError('Do not put a username or password in the URL.')
    if parts.query or parts.fragment:
        raise DataSourceError('The URL must not include a query string or fragment.')
    try:
        parts.port  # raises ValueError for a malformed port
    except ValueError:
        raise DataSourceError('The port in the URL is not valid.')
    host = parts.hostname.lower()
    # A suffix match needs the leading dot, so 'evil-monitoring.svc' does not match '.monitoring.svc'.
    if not any(host.endswith(suffix) for suffix in ALLOWED_SUFFIXES):
        raise DataSourceError('Only in-cluster addresses can be added, ending in %s. Example: '
                              'http://kube-prometheus-stack-prometheus.monitoring.svc:9090'
                              % ', '.join(ALLOWED_SUFFIXES))
    return url


def probe_ready(url):
    """Calls the source's readiness endpoint (Prometheus and Thanos both serve /-/ready)."""
    request = urllib.request.Request(url + '/-/ready', headers={'Accept': 'text/plain'})
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            response.read(200)
    except DataSourceError:
        raise
    except urllib.error.HTTPError as error:
        raise DataSourceError('The data source answered HTTP %d on its readiness check.' % error.code)
    except (urllib.error.URLError, OSError, ValueError):
        raise DataSourceError('The data source did not answer. Check the URL and that it is reachable.')


def validate_name(raw):
    name = (raw or '').strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise DataSourceError('Enter a name of 1 to %d characters.' % NAME_MAX)
    return name


class DataSourceStore:
    """Registered sources. Kept in a JSON file when a path is given, otherwise in memory."""

    def __init__(self, path=None, probe=None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._probe = probe or probe_ready
        self._items = self._load()

    def _load(self):
        if self._path is None or not self._path.exists():
            return []
        try:
            data = json.loads(self._path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        items = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict) and isinstance(item.get('id'), str) and ID_PATTERN.match(item['id']):
                try:
                    items.append({'id': item['id'], 'name': validate_name(item.get('name')),
                                  'url': validate_url(item.get('url'))})
                except DataSourceError:
                    continue
        return items[:SOURCE_LIMIT]

    def _save(self):
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self._items, indent=2), encoding='utf-8')
        tmp.replace(self._path)

    def list(self):
        with self._lock:
            return [dict(item) for item in self._items]

    def get(self, source_id):
        with self._lock:
            for item in self._items:
                if item['id'] == source_id:
                    return dict(item)
        return None

    def _check_room(self, url):
        if len(self._items) >= SOURCE_LIMIT:
            raise DataSourceError('At most %d data sources can be registered.' % SOURCE_LIMIT)
        if any(item['url'] == url for item in self._items):
            raise DataSourceError('That URL is already registered.')

    def add(self, name, url):
        name = validate_name(name)
        url = validate_url(url)
        with self._lock:
            self._check_room(url)
        # The network call runs outside the lock, so a slow source does not block other requests.
        self._probe(url)
        with self._lock:
            self._check_room(url)
            item = {'id': 'ds-' + secrets.token_hex(4), 'name': name, 'url': url}
            self._items.append(item)
            self._save()
            return dict(item)

    def remove(self, source_id):
        with self._lock:
            before = len(self._items)
            self._items = [item for item in self._items if item['id'] != source_id]
            if len(self._items) == before:
                return False
            self._save()
            return True


def _step_for(minutes, step):
    """Step in seconds: the requested step, raised so the range stays within MAX_POINTS."""
    step = max(MIN_STEP, int(step))
    return max(step, -(-minutes * 60 // MAX_POINTS))


class PromQL:
    def __init__(self, store, cache=None, opener=None, clusters=None):
        self.clusters = clusters or {}
        self.store = store
        self.cache = cache or TTLCache(max_entries=64)
        self.opener = opener or _OPENER

    def query_range(self, source_id, expr, minutes, step):
        cluster = self.clusters.get(source_id)
        source = ({'name': source_id, 'url': source_id} if cluster else self.store.get(source_id))
        if source is None:
            raise DataSourceError('Unknown data source.')
        expr = (expr or '').strip()
        if not expr:
            raise DataSourceError('Enter a PromQL expression.')
        if len(expr) > EXPR_MAX:
            raise DataSourceError('The expression is longer than %d characters.' % EXPR_MAX)
        if not 1 <= minutes <= MAX_MINUTES:
            raise DataSourceError('The time range must be between 1 minute and 7 days.')
        step = _step_for(minutes, step)
        key = ('promql', source_id, source['url'], expr, minutes, step)
        return self.cache.get_or_compute(key, RESULT_TTL, lambda: self._fetch(source, expr, minutes, step, cluster))

    def _fetch(self, source, expr, minutes, step, cluster=None):
        end = int(time.time()) // step * step
        start = end - minutes * 60
        if cluster:
            result = cluster._prom_range(expr, start, end, step)
            return self._format(source, expr, start, end, step, result)
        params = urllib.parse.urlencode({'query': expr, 'start': start, 'end': end, 'step': step})
        request = urllib.request.Request(source['url'] + '/api/v1/query_range?' + params,
                                         headers={'Accept': 'application/json'})
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                body = json.loads(response.read(5_000_000).decode('utf-8'))
        except DataSourceError:
            raise
        except urllib.error.HTTPError as error:
            raise DataSourceError('The data source returned HTTP %d.' % error.code)
        except (urllib.error.URLError, OSError, ValueError):
            raise DataSourceError('The data source did not answer. Check the URL and that it is reachable.')
        if body.get('status') != 'success':
            raise DataSourceError(str(body.get('error') or 'The query failed.'))
        result = body.get('data', {}).get('result', [])
        return self._format(source, expr, start, end, step, result)

    @staticmethod
    def _format(source, expr, start, end, step, result):
        series = []
        for item in result[:MAX_SERIES]:
            # Prometheus returns NaN for some samples. JSON has no NaN, so those points are dropped.
            points = []
            for t, v in item.get('values', [])[:MAX_POINTS]:
                value = float(v)
                if math.isfinite(value):
                    points.append([int(t), value])
            series.append({'labels': item.get('metric', {}), 'points': points})
        return {
            'source': source['name'],
            'expr': expr,
            'start': start,
            'end': end,
            'step': step,
            'series': series,
            'truncated': len(result) > MAX_SERIES,
            'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        }
