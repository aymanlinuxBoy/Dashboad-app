"""Node uptime, reboot counts and calendar buckets."""
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .config import KUBECTL_WORKERS
from .kube_types import KubeError

# Availability sources. Two levels:
#   vm         up{job="node-exporter"}: the VM's own node-exporter, scraped from outside
#              Kubernetes. 0 when the VM is down or unreachable.
#   kubernetes kube_node_status_condition Ready: kubelet heartbeat, 0 when NotReady.
# Missing series are no-data, never downtime.
VM_EXPR = 'up{job="node-exporter"}'
K8S_READY_EXPR = 'kube_node_status_condition{condition="Ready",status="true"}'
BOOT_EXPR = 'node_boot_time_seconds{job="node-exporter"}'
UNAME_EXPR = 'node_uname_info{job="node-exporter"}'


def _period(ts, grain):
    """UTC start and end of the calendar week (Monday) or month containing ts."""
    d = datetime.fromtimestamp(ts, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if grain == 'month':
        s = d.replace(day=1)
        e = (s + timedelta(days=32)).replace(day=1)
    else:
        s = d - timedelta(days=d.weekday())
        e = s + timedelta(days=7)
    return s.timestamp(), e.timestamp()


def collect_availability(kube, days=35, level='vm'):
    """Per-node uptime and downtime over the window, bucketed by UTC week and month.

    Each step [t, t+step) contributes its time to uptime and downtime in proportion to the
    fraction that was up (VM level uses avg_over_time, so outages shorter than a step are
    counted). Time with no samples is no-data. Reboots come from changes in boot time."""
    if level not in ('vm', 'kubernetes'):
        raise ValueError('level must be vm or kubernetes')
    days = max(1, min(365, int(days)))
    end = time.time()
    start = end - days * 86400
    step = 900 if days <= 7 else 3600
    errors = {}
    if level == 'vm':
        expr = 'avg_over_time(%s[%ds])' % (VM_EXPR, step)
    else:
        expr = K8S_READY_EXPR
    # The queries do not depend on each other, so they run in parallel. Retention changes
    # almost never, so it is cached for an hour.
    with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
        f_series = pool.submit(kube._prom_range, expr, start, end, step)
        f_boots = pool.submit(kube._prom_range, BOOT_EXPR, start, end, step) if level == 'vm' else None
        f_names = pool.submit(kube._prom, UNAME_EXPR) if level == 'vm' else None
        f_retention = pool.submit(kube._cached, 'promRetention', 3600, kube._prom_retention_seconds)
        try:
            series = f_series.result()
            boots = f_boots.result() if f_boots else []
            names = {}
            if f_names:
                for s in f_names.result():
                    m = s.get('metric', {})
                    names[m.get('instance')] = m.get('nodename') or m.get('instance')
        except (KubeError, ValueError, KeyError, TypeError, OSError):
            return {'error': 'Prometheus query failed or Prometheus is not reachable'}
        try:
            retention = f_retention.result()
        except (KubeError, ValueError, KeyError, TypeError, OSError):
            retention, errors['retention'] = None, 'Could not read the Prometheus retention setting'

    def key_of(metric):
        # VM level keys by instance (ip:port); Kubernetes level keys by the node label.
        if level == 'vm':
            return metric.get('instance') or 'unknown'
        return metric.get('node') or metric.get('instance') or 'unknown'

    # acc: key -> {'total': [up, down, reboots], ('week'|'month', bucket_start): [up, down, reboots]}
    acc = {}

    def slot(key, bucket):
        return acc.setdefault(key, {}).setdefault(bucket, [0.0, 0.0, 0])

    for s in series:
        key = key_of(s.get('metric', {}))
        for ts, raw in s.get('values', []):
            try:
                t0, f = float(ts), float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(f):
                continue
            f = min(1.0, max(0.0, f))
            a, b = max(t0, start), min(t0 + step, end)
            if b <= a:
                continue
            t = a
            while t < b:
                # split at the next week or month boundary so each piece lies in one bucket
                piece = min([b] + [_period(t, g)[1] for g in ('week', 'month')]) - t
                for bucket in ['total'] + [(g, _period(t, g)[0]) for g in ('week', 'month')]:
                    cell = slot(key, bucket)
                    cell[0] += f * piece
                    cell[1] += (1 - f) * piece
                t += piece

    # reboots: a change in boot time, counted in the bucket where it was first seen
    for s in boots:
        key = key_of(s.get('metric', {}))
        prev = None
        for ts, raw in s.get('values', []):
            try:
                t0, bt = float(ts), float(raw)
            except (TypeError, ValueError):
                continue
            if prev is not None and abs(bt - prev) > 60 and start <= t0 <= end:
                slot(key, 'total')[2] += 1
                for g in ('week', 'month'):
                    slot(key, (g, _period(t0, g)[0]))[2] += 1
            prev = bt

    def row(cell, span):
        up, down, reboots = cell
        obs = up + down
        return {'uptimeSeconds': round(up), 'downtimeSeconds': round(down),
                'noDataSeconds': round(max(0.0, span - obs)), 'reboots': reboots,
                'uptimePct': round(up / obs * 100, 2) if obs else None}

    nodes = []
    for key in sorted(acc):
        tally = acc[key]
        entry = row(tally.get('total', [0.0, 0.0, 0]), end - start)
        periods = {'week': [], 'month': []}
        for bucket in sorted((k for k in tally if k != 'total'), key=lambda k: (k[0], k[1])):
            grain, bs = bucket
            _, be = _period(bs, grain)
            p = row(tally[bucket], min(be, end) - max(bs, start))
            p['start'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(bs))
            p['end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(min(be, end)))
            p['partial'] = bs < start or be > end
            periods[grain].append(p)
        entry.update({'node': names.get(key, key) if level == 'vm' else key,
                      'instance': key if level == 'vm' else None,
                      'week': periods['week'], 'month': periods['month']})
        nodes.append(entry)

    warning = None
    if retention is not None and retention < days * 86400:
        warning = ('Requested %d days but the monitoring Prometheus keeps %d days. Older periods '
                   'have no data and are not counted as downtime.' % (days, retention // 86400))
    return {'level': level,
            'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end)),
            'window': {'start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(start)),
                       'end': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(end)),
                       'days': days, 'stepSeconds': step},
            'retentionSeconds': retention, 'warning': warning,
            'nodes': nodes, 'errors': errors}
