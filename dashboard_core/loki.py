"""Read-only Loki gateway client."""
import json
import re
import subprocess
import time
from urllib.parse import urlencode

from .kube_types import KubeError

LOKI_SERVICE_PATH = '/api/v1/namespaces/logging/services/loki-loki-distributed-gateway:80/proxy'
LEVEL_RE = re.compile(r'\b(ERROR|FATAL|WARN(?:ING)?|INFO|DEBUG)\b', re.I)


class Loki:
    """Read-only log queries against the Loki gateway, reached through the Kubernetes API
    service proxy (same kubectl access as the Kubernetes panel). No Loki password is needed."""

    def __init__(self, kubectl, context, cluster, sample_cache=None, sample_ttl=0, service=None):
        self.service_path = service.proxy() if service else LOKI_SERVICE_PATH
        self.sample_cache, self.sample_ttl = sample_cache, sample_ttl
        self.kubectl, self.context, self.cluster = kubectl, context, cluster

    def query(self, ns_prefix, text='', minutes=60, limit=300, exact=False, pod=None, cluster=None):
        """ns_prefix=None means every namespace in the cluster. Otherwise it is a namespace name
        (exact=True) or a prefix such as 'runai'."""
        all_ns = ns_prefix is None
        if not all_ns and not re.fullmatch(r'[a-z0-9-]{1,63}', ns_prefix or ''):
            raise ValueError('invalid namespace prefix')
        cl = cluster or self.cluster
        if all_ns and not pod:
            logql = '{cluster="%s"}' % cl  # no line filter: every namespace in the cluster
        else:
            logql = '{cluster="%s"} |= "%s"' % (cl, pod or ns_prefix)
        if self.sample_cache is None:
            data, updated_at = self._fetch_sample(logql, minutes, limit)
        else:
            data, updated_at = self.sample_cache.get_or_compute(
                (logql, minutes, limit), self.sample_ttl,
                lambda: self._fetch_sample(logql, minutes, limit))

        lines, by_pod = [], {}
        for stream in data.get('data', {}).get('result', []):
            for ts, raw in stream.get('values', []):
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                kube = obj.get('kubernetes') or {}
                ns = kube.get('namespace_name') or ''
                if all_ns:
                    ok = bool(ns)
                else:
                    ok = (ns == ns_prefix) if exact else ns.startswith(ns_prefix)
                if not ok or (pod and kube.get('pod_name') != pod):
                    continue
                message = re.sub(r'\x1b\[[0-9;]*m', '', str(obj.get('message', raw)))
                if text and text.lower() not in message.lower():
                    continue
                level = None
                try:
                    level = str(json.loads(message).get('level', '')).upper() or None
                except (ValueError, AttributeError):
                    pass
                if not level:
                    m = LEVEL_RE.search(message)
                    level = m.group(1).upper() if m else 'INFO'
                level = {'WARNING': 'WARN', 'INFORMATION': 'INFO'}.get(level, level)
                line_pod = kube.get('pod_name') or 'unknown'  # not "pod": that is the filter argument
                entry = by_pod.setdefault((ns, line_pod), {'namespace': ns, 'pod': line_pod, 'lines': 0, 'errors': 0})
                entry['lines'] += 1
                is_error = level in ('ERROR', 'FATAL')
                entry['errors'] += is_error
                lines.append({'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(int(ts) / 1e9)),
                              'namespace': ns, 'pod': line_pod, 'container': kube.get('container_name'),
                              'level': level, 'message': message[:400]})
        lines.sort(key=lambda r: r['time'], reverse=True)
        return {'updatedAt': updated_at,
                'windowMinutes': minutes, 'namespacePrefix': ns_prefix or '*', 'cluster': cl,
                'pods': sorted(by_pod.values(), key=lambda p: (-p['errors'], -p['lines'])),
                'lines': lines[:limit]}

    def _fetch_sample(self, logql, minutes, limit):
        end = time.time_ns()
        start = end - minutes * 60 * 10**9
        path = self.service_path + '/loki/api/v1/query_range?' + urlencode(
            {'query': logql, 'start': start, 'end': end, 'limit': limit, 'direction': 'backward'})
        cmd = [self.kubectl, '--context', self.context, '--request-timeout=60s', 'get', '--raw', path]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=75)
            data = json.loads(p.stdout) if p.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            data = None
        if not data or data.get('status') != 'success':
            raise KubeError('log query failed or timed out')

        return data, time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
