"""Disk and filesystem health per node: space, inodes, read/write latency, queue depth and CPU iowait.

Every number comes from Prometheus (node-exporter). `query` takes a PromQL expression and returns the
instant vector as a list of {"metric": {...}, "value": [ts, "x"]} dicts, as the Prometheus API does.
The caller passes the chosen cluster's query method, so this module has no cluster code.

A failed query sets its key in `errors` and leaves the other sections in place. Volume managers and
pools are reported under `unavailable`: node-exporter on these nodes exports no LVM or device-mapper
data, so there is nothing to show.
"""
from datetime import datetime, timezone

# Real filesystems only. Pseudo and container filesystems (tmpfs, overlay, squashfs, ...) are excluded.
REAL_FS = 'fstype=~"ext4|xfs|btrfs|vfat|ext3|ext2"'
# Block devices with a real disk behind them: SCSI/SATA, NVMe, virtio and Xen. CD-ROMs (sr*) are excluded.
REAL_DISK = 'device=~"(sd|nvme|vd|xvd).*"'

UNAVAILABLE = [{
    'name': 'Volume managers and pools (LVM, device-mapper, Longhorn)',
    'reason': 'node-exporter exports no LVM or device-mapper metrics on these nodes, and Longhorn metrics '
              'are not scraped by Prometheus.',
}]


def _num(sample):
    try:
        return float(sample['value'][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _pct(x):
    return None if x is None else round(x, 1)


def _ratio(numer, denom):
    """Safe divide. Returns None when there is no denominator or the result is not finite."""
    if numer is None or denom is None or denom == 0:
        return None
    v = numer / denom
    return None if v != v or v in (float('inf'), float('-inf')) else v


def _instance_node(metric, names):
    instance = (metric.get('instance') or '').rsplit(':', 1)[0]
    return names.get(instance, instance)


def build_disk_health(query, now=None):
    """Returns the disk health report. Never raises for a failed Prometheus query."""
    errors = {}

    def run(section, expr):
        try:
            return query(expr)
        except Exception:
            errors[section] = 'Prometheus query failed or Prometheus is not reachable'
            return []

    # node-exporter address -> node name (see network.py for why node_uname_info is used).
    names = {}
    for s in run('nodes', 'node_uname_info'):
        instance = (s['metric'].get('instance') or '').rsplit(':', 1)[0]
        if instance and s['metric'].get('nodename'):
            names[instance] = s['metric']['nodename']

    filesystems = {}

    def fs(sample):
        key = (_instance_node(sample['metric'], names), sample['metric'].get('mountpoint'))
        return filesystems.setdefault(key, {
            'node': key[0], 'mount': key[1], 'fstype': sample['metric'].get('fstype'),
            'usedPct': None, 'inodesUsedPct': None, 'freeGiB': None, 'sizeGiB': None,
        })

    size = {}
    free = {}
    for s in run('filesystem-space', 'node_filesystem_size_bytes{%s}' % REAL_FS):
        size[fs(s)['node'], s['metric'].get('mountpoint')] = _num(s)
        fs(s)
    for s in run('filesystem-space', 'node_filesystem_avail_bytes{%s}' % REAL_FS):
        free[fs(s)['node'], s['metric'].get('mountpoint')] = _num(s)
    for key, row in filesystems.items():
        total, avail = size.get(key), free.get(key)
        if total:
            row['sizeGiB'] = round(total / 2**30, 1)
            row['freeGiB'] = None if avail is None else round(avail / 2**30, 1)
            row['usedPct'] = _pct(100 * (1 - avail / total)) if avail is not None else None

    files = {}
    files_free = {}
    for s in run('inodes', 'node_filesystem_files{%s}' % REAL_FS):
        files[fs(s)['node'], s['metric'].get('mountpoint')] = _num(s)
    for s in run('inodes', 'node_filesystem_files_free{%s}' % REAL_FS):
        files_free[fs(s)['node'], s['metric'].get('mountpoint')] = _num(s)
    for key, row in filesystems.items():
        ratio = _ratio(files_free.get(key), files.get(key))
        row['inodesUsedPct'] = None if ratio is None else _pct(100 * (1 - ratio))

    devices = {}

    def dev(sample):
        key = (_instance_node(sample['metric'], names), sample['metric'].get('device'))
        return devices.setdefault(key, {
            'node': key[0], 'device': key[1], 'readLatencyMs': None, 'writeLatencyMs': None,
            'queueDepth': None, 'ioInFlight': None,
        })

    # Average latency per operation over the 5-minute window: time spent / operations completed.
    read_time = {}
    read_ops = {}
    write_time = {}
    write_ops = {}
    for s in run('latency', 'sum by (instance, device) (rate(node_disk_read_time_seconds_total{%s}[5m]))' % REAL_DISK):
        read_time[dev(s)['node'], s['metric'].get('device')] = _num(s)
    for s in run('latency', 'sum by (instance, device) (rate(node_disk_reads_completed_total{%s}[5m]))' % REAL_DISK):
        read_ops[dev(s)['node'], s['metric'].get('device')] = _num(s)
    for s in run('latency', 'sum by (instance, device) (rate(node_disk_write_time_seconds_total{%s}[5m]))' % REAL_DISK):
        write_time[dev(s)['node'], s['metric'].get('device')] = _num(s)
    for s in run('latency', 'sum by (instance, device) (rate(node_disk_writes_completed_total{%s}[5m]))' % REAL_DISK):
        write_ops[dev(s)['node'], s['metric'].get('device')] = _num(s)

    # Average queue depth: weighted I/O time per second. A value of 1 means one request is queued on average.
    for s in run('queue', 'sum by (instance, device) (rate(node_disk_io_time_weighted_seconds_total{%s}[5m]))' % REAL_DISK):
        dev(s)['queueDepth'] = _pct(_num(s))
    for s in run('queue', 'sum by (instance, device) (node_disk_io_now{%s})' % REAL_DISK):
        dev(s)['ioInFlight'] = _num(s)

    for key, row in devices.items():
        r = _ratio(read_time.get(key), read_ops.get(key))
        w = _ratio(write_time.get(key), write_ops.get(key))
        row['readLatencyMs'] = None if r is None else round(r * 1000, 2)
        row['writeLatencyMs'] = None if w is None else round(w * 1000, 2)

    iowait = []
    for s in run('cpu-iowait', 'avg by (instance) (rate(node_cpu_seconds_total{mode="iowait"}[5m])) * 100'):
        iowait.append({'node': _instance_node(s['metric'], names), 'iowaitPct': _pct(_num(s))})

    ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    return {
        'generatedAt': datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds'),
        'filesystems': sorted(filesystems.values(), key=lambda r: (r['node'], r['mount'] or '')),
        'devices': sorted(devices.values(), key=lambda r: (r['node'], r['device'] or '')),
        'cpuIowait': sorted(iowait, key=lambda r: r['node']),
        'unavailable': UNAVAILABLE,
        'errors': errors,
    }
