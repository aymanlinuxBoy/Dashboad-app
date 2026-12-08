"""Node network checks: NIC state, bond state, throughput, error counters and ICMP latency.

Every number comes from Prometheus (node-exporter, kube-state-metrics and the blackbox ICMP probes
in deploy/monitoring/). `query` is a function that takes a PromQL expression and returns the instant
vector as a list of {"metric": {...}, "value": [ts, "x"]} dicts, the same shape the Prometheus API
returns. The caller passes the downstream cluster's query method, so this module has no cluster code.

A check that fails sets its key in `errors` and leaves the other sections in place. A bond check on a
cluster with no bonds returns an empty list, not an error.
"""
from datetime import datetime, timezone

# Physical and bond interfaces only. Pod veths (cali*), tunnels (vxlan*, wg*), bridges (br-*, docker*)
# and loopback are left out.
NIC = 'device=~"(en|eth|eno|ens|enp|bond|team).*"'
LATENCY = 'job="node-latency"'


def _ip(instance):
    """'10.0.0.1:9100' -> '10.0.0.1'. Probe instances have no port."""
    return (instance or '').rsplit(':', 1)[0]


def _num(sample):
    try:
        return float(sample['value'][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _round(x, places=2):
    return None if x is None else round(x, places)


def build_network(query, now=None):
    """Returns the node network report. Never raises for a failed Prometheus query."""
    errors = {}

    def run(section, expr, default=None):
        try:
            return query(expr)
        except Exception:
            errors[section] = 'Prometheus query failed or Prometheus is not reachable'
            return [] if default is None else default

    # node-exporter address -> Kubernetes node name. node_uname_info carries the hostname, which is
    # the node name. (kube_node_info is not used: its internal_ip can be IPv6 while the exporter is IPv4.)
    names = {}
    for s in run('nodes', 'node_uname_info'):
        instance = _ip(s['metric'].get('instance'))
        if instance and s['metric'].get('nodename'):
            names[instance] = s['metric']['nodename']

    def node_of(instance):
        ip = _ip(instance)
        return names.get(ip, ip)

    nics = {}

    def nic(sample):
        key = (sample['metric'].get('instance'), sample['metric'].get('device'))
        return nics.setdefault(key, {
            'node': node_of(key[0]), 'device': key[1], 'up': None, 'carrier': None,
            'speedMbps': None, 'rxMbps': None, 'txMbps': None,
            'errors5m': None, 'drops5m': None,
        })

    for s in run('nic-state', 'node_network_up{%s}' % NIC):
        nic(s)['up'] = _num(s) == 1
    for s in run('nic-state', 'node_network_carrier{%s}' % NIC):
        nic(s)['carrier'] = _num(s) == 1
    for s in run('nic-speed', 'node_network_speed_bytes{%s}' % NIC):
        bps = _num(s)
        # Virtual NICs report a negative or zero speed. Show "unknown" instead of a wrong number.
        nic(s)['speedMbps'] = None if bps is None or bps <= 0 else int(bps * 8 / 1e6)
    for s in run('throughput', 'sum by (instance, device) (rate(node_network_receive_bytes_total{%s}[5m])) * 8' % NIC):
        nic(s)['rxMbps'] = _round(_num(s) / 1e6) if _num(s) is not None else None
    for s in run('throughput', 'sum by (instance, device) (rate(node_network_transmit_bytes_total{%s}[5m])) * 8' % NIC):
        nic(s)['txMbps'] = _round(_num(s) / 1e6) if _num(s) is not None else None
    for s in run('errors', 'sum by (instance, device) (increase(node_network_receive_errs_total{%s}[5m]) '
                           '+ increase(node_network_transmit_errs_total{%s}[5m]))' % (NIC, NIC)):
        nic(s)['errors5m'] = _round(_num(s), 0)
    for s in run('errors', 'sum by (instance, device) (increase(node_network_receive_drop_total{%s}[5m]) '
                           '+ increase(node_network_transmit_drop_total{%s}[5m]))' % (NIC, NIC)):
        nic(s)['drops5m'] = _round(_num(s), 0)

    bonds = {}
    for s in run('bonds', 'node_bonding_slaves'):
        key = (s['metric'].get('instance'), s['metric'].get('master'))
        bonds.setdefault(key, {'node': node_of(key[0]), 'bond': key[1], 'slaves': None, 'activeSlaves': None})
        bonds[key]['slaves'] = _round(_num(s), 0)
    for s in run('bonds', 'node_bonding_active'):
        key = (s['metric'].get('instance'), s['metric'].get('master'))
        bonds.setdefault(key, {'node': node_of(key[0]), 'bond': key[1], 'slaves': None, 'activeSlaves': None})
        bonds[key]['activeSlaves'] = _round(_num(s), 0)

    latency = {}
    for s in run('latency', 'probe_success{%s}' % LATENCY):
        node = s['metric'].get('node') or _ip(s['metric'].get('instance'))
        latency.setdefault(node, {'node': node, 'target': _ip(s['metric'].get('instance')),
                                  'reachable': None, 'rttMs': None})['reachable'] = _num(s) == 1
    for s in run('latency', 'probe_icmp_duration_seconds{%s,phase="rtt"}' % LATENCY):
        node = s['metric'].get('node') or _ip(s['metric'].get('instance'))
        latency.setdefault(node, {'node': node, 'target': _ip(s['metric'].get('instance')),
                                  'reachable': None, 'rttMs': None})
        v = _num(s)
        latency[node]['rttMs'] = None if v is None else round(v * 1000, 2)

    ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    return {
        'generatedAt': datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds'),
        'nics': sorted(nics.values(), key=lambda r: (r['node'], r['device'])),
        'bonds': sorted(bonds.values(), key=lambda r: (r['node'], r['bond'] or '')),
        'latency': sorted(latency.values(), key=lambda r: r['node']),
        'errors': errors,
    }
