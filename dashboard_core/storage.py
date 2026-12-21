"""Prometheus, PVC and Longhorn storage report."""
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .config import KUBECTL_WORKERS
from .kube_types import KubeError


def collect_storage(kube):
    """The uncached build behind storage()."""
    errors = {}

    def query(section, expr):
        try:
            fut = prom_futs.get(expr)
            return fut.result() if fut else kube._prom(expr)
        except (KubeError, ValueError, KeyError, TypeError, OSError):
            errors[section] = 'Prometheus query failed or Prometheus is not reachable'
            return []

    def num(sample):
        try:
            f = float(sample[1])
        except (TypeError, ValueError, IndexError):
            return None
        return f if math.isfinite(f) else None

    def by(results, *labels):
        out = {}
        for r in results:
            key = tuple(r['metric'].get(x, '') for x in labels)
            out[key[0] if len(labels) == 1 else key] = num(r['value'])
        return out

    def mb(x):
        return None if x is None else round(x / 1e6, 2)

    def add(*values):
        present = [v for v in values if v is not None]
        return sum(present) if present else None

    def disk_of(dev):
        """/dev/sda1 -> sda, /dev/nvme0n1p2 -> nvme0n1; anything else unchanged."""
        name = dev[5:] if dev.startswith('/dev/') else dev
        for rx in (r'^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+)\d*$', r'^(nvme\d+n\d+)(p\d+)?$'):
            m = re.match(rx, name)
            if m:
                return m.group(1)
        return name

    def kube_items(section, args, optional=False):
        try:
            fut = kube_futs.get(tuple(args))
            return (fut.result() if fut else kube._run(args)).get('items', [])
        except KubeError as e:
            if not optional:
                errors[section] = str(e)
            return []

    def ip_of(instance):
        return instance.rsplit(':', 1)[0]

    # Node-level and pod-level filters, defined before the nodes call so the prefetch can use them.
    dev = 'device!~"loop.*|sr[0-9]+|dm-.*"'
    nic = 'device!~"lo|veth.*|cali.*|flannel.*|cni.*|docker.*|br-.*|tunl.*|vxlan.*|kube-ipvs.*|nodelocaldns"'
    fs = 'fstype!~"tmpfs|overlay|squashfs|ramfs|nsfs"'
    PIO = [('rb', 'container_fs_reads_bytes_total'), ('wb', 'container_fs_writes_bytes_total'),
           ('ri', 'container_fs_reads_total'), ('wi', 'container_fs_writes_total')]
    PNET = [('rx', 'container_network_receive_bytes_total'), ('tx', 'container_network_transmit_bytes_total')]

    def pio_expr(metric):
        return f'sum by (instance, namespace, pod, device) (rate({metric}{{pod!="",container!="",container!="POD",device=~"/dev/.*"}}[5m]))'

    def pnet_expr(metric):
        return f'sum by (namespace, pod) (rate({metric}{{pod!=""}}[5m]))'

    # Every query and list the build makes is known up front, so they all start at once and
    # the code below reads the results in its usual order. Same expression text = same result.
    prom_exprs = [
        f'sum by (instance, device) (rate(node_disk_reads_completed_total{{{dev}}}[5m]) + rate(node_disk_writes_completed_total{{{dev}}}[5m]))',
        f'sum by (instance, device) (rate(node_disk_read_bytes_total{{{dev}}}[5m]))',
        f'sum by (instance, device) (rate(node_disk_written_bytes_total{{{dev}}}[5m]))',
        f'sum by (instance) (rate(node_network_receive_bytes_total{{{nic}}}[5m]))',
        f'sum by (instance) (rate(node_network_transmit_bytes_total{{{nic}}}[5m]))',
        f'100 * max by (instance) (1 - node_filesystem_avail_bytes{{{fs}}} / node_filesystem_size_bytes{{{fs}}})',
        f'node_filesystem_size_bytes{{{fs}}}',
        'kubelet_volume_stats_used_bytes',
        'kubelet_volume_stats_capacity_bytes',
    ] + [pio_expr(m) for _, m in PIO] + [pnet_expr(m) for _, m in PNET]
    kube_lists = [['get', 'nodes', '-o', 'json'], ['get', 'pods', '-A', '-o', 'json'],
                  ['get', 'pv', '-o', 'json'], ['get', 'pvc', '-A', '-o', 'json'],
                  ['get', 'replicas.longhorn.io', '-n', 'longhorn-system', '-o', 'json']]
    pool = ThreadPoolExecutor(max_workers=KUBECTL_WORKERS)
    prom_futs = {e: pool.submit(kube._prom, e) for e in prom_exprs}
    kube_futs = {tuple(a): pool.submit(kube._run, a) for a in kube_lists}

    # node names: node-exporter reports ip:port, the API reports node names
    ip_name = {}
    for n in kube_items('nodes', ['get', 'nodes', '-o', 'json']):
        for a in n.get('status', {}).get('addresses', []):
            if a.get('type') == 'InternalIP' and ':' not in a['address']:  # node-exporter reports IPv4
                ip_name[a['address']] = n['metadata']['name']
    name_ip = {v: k for k, v in ip_name.items()}

    # node-level disk, network and filesystem series
    disk_iops = by(query('disk', f'sum by (instance, device) (rate(node_disk_reads_completed_total{{{dev}}}[5m]) + rate(node_disk_writes_completed_total{{{dev}}}[5m]))'), 'instance', 'device')
    disk_r = by(query('disk', f'sum by (instance, device) (rate(node_disk_read_bytes_total{{{dev}}}[5m]))'), 'instance', 'device')
    disk_w = by(query('disk', f'sum by (instance, device) (rate(node_disk_written_bytes_total{{{dev}}}[5m]))'), 'instance', 'device')
    rx = by(query('network', f'sum by (instance) (rate(node_network_receive_bytes_total{{{nic}}}[5m]))'), 'instance')
    tx = by(query('network', f'sum by (instance) (rate(node_network_transmit_bytes_total{{{nic}}}[5m]))'), 'instance')
    full = by(query('filesystem', f'100 * max by (instance) (1 - node_filesystem_avail_bytes{{{fs}}} / node_filesystem_size_bytes{{{fs}}})'), 'instance')
    mounts = {}  # node ip -> [(mountpoint, device)]
    for r in query('filesystem', f'node_filesystem_size_bytes{{{fs}}}'):
        m = r['metric']
        mounts.setdefault(ip_of(m.get('instance', '')), []).append((m.get('mountpoint', ''), m.get('device', '')))

    def resolve(node, path):
        """Which disk holds a path on a node: the filesystem with the longest matching mountpoint."""
        ip = name_ip.get(node)
        best = None
        for mp, device in mounts.get(ip, []) if ip else []:
            if (path + '/').startswith(mp.rstrip('/') + '/') and (best is None or len(mp) > len(best[0])):
                best = (mp, device)
        return {'node': node, 'path': path,
                'disk': disk_of(best[1]) if best else None,
                'mount': best[0] if best else None}

    # per pod, per device I/O (cAdvisor)
    pio = {}  # (instance, namespace, pod, device) -> fields
    for field, metric in PIO:
        expr = pio_expr(metric)
        for key, v in by(query('pods', expr), 'instance', 'namespace', 'pod', 'device').items():
            pio.setdefault(key, {})[field] = v

    # per pod network (cAdvisor)
    pnet = {}  # (namespace, pod) -> fields
    for field, metric in PNET:
        expr = pnet_expr(metric)
        for key, v in by(query('pods', expr), 'namespace', 'pod').items():
            pnet.setdefault(key, {})[field] = v

    # pod -> claims, and claim -> pods
    pods_api = kube_items('pods', ['get', 'pods', '-A', '-o', 'json'])
    pod_claims, claim_pods = {}, {}
    for p in pods_api:
        ns, name = p['metadata']['namespace'], p['metadata']['name']
        claims = [v['persistentVolumeClaim']['claimName']
                  for v in p.get('spec', {}).get('volumes', []) if 'persistentVolumeClaim' in v]
        pod_claims[(ns, name)] = claims
        for c in claims:
            claim_pods.setdefault((ns, c), []).append(name)

    # claim -> where its bytes live (local-path PV hostPath, or Longhorn replicas)
    pv_host = {}
    for pv in kube_items('volumes', ['get', 'pv', '-o', 'json']):
        spec = pv.get('spec', {})
        node = None
        for term in spec.get('nodeAffinity', {}).get('required', {}).get('nodeSelectorTerms', []) or []:
            for me in term.get('matchExpressions', []):
                if me.get('values'):
                    node = me['values'][0]
                    break
            if node:
                break
        pv_host[pv['metadata']['name']] = {'path': (spec.get('hostPath') or {}).get('path'), 'node': node}
    claim_pv, claim_sc, claim_backing = {}, {}, {}
    for pvc in kube_items('volumes', ['get', 'pvc', '-A', '-o', 'json']):
        key = (pvc['metadata']['namespace'], pvc['metadata']['name'])
        pv = pvc.get('spec', {}).get('volumeName')
        claim_pv[pv] = key
        claim_sc[key] = pvc.get('spec', {}).get('storageClassName')
        hp = pv_host.get(pv)
        if hp and hp['path'] and hp['node']:
            claim_backing.setdefault(key, []).append((hp['node'], hp['path']))
    for r in kube_items('longhorn', ['get', 'replicas.longhorn.io', '-n', 'longhorn-system', '-o', 'json'], optional=True):
        spec = r.get('spec', {})
        key = claim_pv.get(spec.get('volumeName'))
        if key and spec.get('nodeID'):
            claim_backing.setdefault(key, []).append((spec['nodeID'], spec.get('diskPath') or ''))

    # volume usage (kubelet)
    used = by(query('volumes', 'kubelet_volume_stats_used_bytes'), 'namespace', 'persistentvolumeclaim')
    cap = by(query('volumes', 'kubelet_volume_stats_capacity_bytes'), 'namespace', 'persistentvolumeclaim')

    # physical disks: node-level rates, plus the pods and volumes that use each one
    disk_pods, disk_vols = {}, {}
    for (inst, ns, pod, device), f in pio.items():
        disk_pods.setdefault((ip_of(inst), disk_of(device)), []).append(
            (ns + '/' + pod, add(f.get('rb'), f.get('wb')) or 0, add(f.get('ri'), f.get('wi')) or 0))
    for key, backing in claim_backing.items():
        for node, path in backing:
            b = resolve(node, path)
            if b['disk']:
                disk_vols.setdefault((node, b['disk']), set()).add(key[1])

    disk_keys = sorted(set(disk_iops) | set(disk_r) | set(disk_w))
    disks, node_totals = [], {}
    for inst, device_name in disk_keys:
        ip = ip_of(inst)
        node = ip_name.get(ip, ip)
        disk = disk_of(device_name)
        read_mb = add(disk_r.get((inst, device_name)))
        write_mb = add(disk_w.get((inst, device_name)))
        iops = disk_iops.get((inst, device_name))
        top = sorted(disk_pods.get((ip, disk), []), key=lambda t: -(t[1] or 0))[:8]
        disks.append({
            'node': node, 'disk': disk,
            'diskIops': None if iops is None else round(iops, 1),
            'diskMBps': mb(add(read_mb, write_mb)),
            'volumes': sorted(disk_vols.get((node, disk), [])),
            'pods': [{'pod': name, 'diskMBps': mb(b), 'diskIops': None if i is None else round(i, 1)} for name, b, i in top],
        })
        t = node_totals.setdefault(ip, {'iops': None, 'mbps': None})
        t['iops'] = add(t['iops'], iops)
        t['mbps'] = add(t['mbps'], read_mb, write_mb)

    rx_ip = {ip_of(k): v for k, v in rx.items()}
    tx_ip = {ip_of(k): v for k, v in tx.items()}
    full_ip = {ip_of(k): v for k, v in full.items()}
    nodes = []
    for ip in sorted(set(node_totals) | set(rx_ip) | set(tx_ip) | set(full_ip)):
        t = node_totals.get(ip, {})
        nodes.append({
            'name': ip_name.get(ip, ip), 'ip': ip,
            'diskIops': None if t.get('iops') is None else round(t['iops'], 1),
            'diskMBps': mb(t.get('mbps')),
            'netInMBps': mb(rx_ip.get(ip)),
            'netOutMBps': mb(tx_ip.get(ip)),
            'fsFullPct': None if full_ip.get(ip) is None else round(full_ip[ip], 1),
        })
    nodes.sort(key=lambda n: n['name'])
    disks.sort(key=lambda d: (d['node'], d['disk']))

    volume_keys = set(used) | set(cap) | set(claim_sc)
    volumes = []
    for key in volume_keys:
        u, c = used.get(key), cap.get(key)
        volumes.append({
            'namespace': key[0], 'claim': key[1], 'storageClass': claim_sc.get(key),
            'usedGiB': None if u is None else round(u / 2**30, 2),
            'capacityGiB': None if c is None else round(c / 2**30, 2),
            'fullPct': round(u / c * 100, 1) if u is not None and c else None,
            'pods': sorted(claim_pods.get(key, [])),
            'backing': [resolve(node, path) for node, path in claim_backing.get(key, [])],
        })
    volumes.sort(key=lambda v: (-(v['fullPct'] or -1), v['namespace'], v['claim']))

    pod_totals = {}
    for (inst, ns, pod, device), f in pio.items():
        t = pod_totals.setdefault((ns, pod), {'devices': set(), 'rb': None, 'wb': None, 'ri': None, 'wi': None})
        t['devices'].add(ip_name.get(ip_of(inst), ip_of(inst)) + ':' + disk_of(device))
        for field in ('rb', 'wb', 'ri', 'wi'):
            t[field] = add(t[field], f.get(field))
    for key in pnet:
        pod_totals.setdefault(key, {'devices': set(), 'rb': None, 'wb': None, 'ri': None, 'wi': None})
    pods = []
    for (ns, pod), t in pod_totals.items():
        n = pnet.get((ns, pod), {})
        pods.append({
            'namespace': ns, 'pod': pod,
            'volumes': pod_claims.get((ns, pod), []),
            'devices': sorted(t['devices']),
            'diskIops': None if add(t['ri'], t['wi']) is None else round(add(t['ri'], t['wi']), 1),
            'diskMBps': mb(add(t['rb'], t['wb'])),
            'netInMBps': mb(n.get('rx')), 'netOutMBps': mb(n.get('tx')),
        })
    pods.sort(key=lambda p: -((p['diskMBps'] or 0) + (p['netInMBps'] or 0) + (p['netOutMBps'] or 0)))

    totals = {
        'diskIops': round(sum(d['diskIops'] or 0 for d in disks), 1) if disks else None,
        'diskMBps': round(sum(d['diskMBps'] or 0 for d in disks), 2) if disks else None,
        'netInMBps': round(sum(n['netInMBps'] or 0 for n in nodes), 2) if nodes else None,
        'netOutMBps': round(sum(n['netOutMBps'] or 0 for n in nodes), 2) if nodes else None,
        'volUsedGiB': round(sum(v['usedGiB'] or 0 for v in volumes), 2) if volumes else None,
        'volCapGiB': round(sum(v['capacityGiB'] or 0 for v in volumes), 2) if volumes else None,
    }
    data = {
        'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'window': '5-minute rates',
        'cluster': totals,
        'nodes': nodes,
        'disks': disks[:60],
        'volumes': volumes[:40],
        'volumeCount': len(volumes),
        'pods': pods[:20],
        'errors': errors,
    }
    pool.shutdown(wait=False)
    return data
