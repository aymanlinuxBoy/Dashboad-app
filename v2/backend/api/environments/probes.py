"""Read-only checks against backend-owned connections. Never accept a command or URL."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from dashboard_core.kubernetes import Kube


class RegistrationError(ValueError):
    pass


def contexts(kubectl):
    try:
        result = subprocess.run([kubectl, 'config', 'get-contexts', '-o', 'name'],
                                check=True, capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise RegistrationError('Cannot list Kubernetes contexts. Check the server kubeconfig.') from None
    return sorted(set(result.stdout.splitlines()))


def check_kubernetes(state, target):
    if target not in contexts(state.kube.kubectl):
        raise RegistrationError('Choose a context from the server kubeconfig.')
    kube = Kube(state.kube.kubectl, target, state.profile.endpoints_for(None))
    endpoints = kube.endpoints
    selector = urlencode({'labelSelector': endpoints.dcgm_selector,
                          'fieldSelector': 'status.phase=Running', 'limit': 1})
    paths = {
        'Nodes': '/api/v1/nodes?limit=1',
        'Pods': '/api/v1/pods?limit=1',
        'Prometheus': endpoints.prometheus.proxy('/api/v1/query?query=vector%281%29'),
        'DCGM': f'/api/v1/namespaces/{endpoints.dcgm_namespace}/pods?{selector}',
    }

    def check(key):
        try:
            result = subprocess.run([kube.kubectl, '--context', target, '--request-timeout=8s',
                                     'get', '--raw', paths[key]], check=True, capture_output=True, timeout=12)
            data = json.loads(result.stdout)
            if key == 'Prometheus':
                return data.get('status') == 'success' and bool(data['data']['result'])
            if key == 'DCGM':
                return bool(data.get('items'))
            return isinstance(data.get('items'), list)
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, KeyError, TypeError):
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = dict(zip(paths, pool.map(check, paths)))
    missing = [k for k in ('Nodes', 'Pods') if not checks[k]]
    if missing:
        raise RegistrationError('Cannot list ' + ' and '.join(missing) +
                                '. Check connectivity, credentials and cluster-wide read permissions.')
    return [key for key in paths if checks[key]]


# Each source must be dedicated to one registered target. Keep workload labels out of summaries.
EXPORTERS = {
    'Slurm': 'max by (__name__, partition, state) ({__name__=~"slurm_(jobs|queue|nodes|partition|cpus).*"})',
    'Nodes': 'max by (instance) (node_uname_info)',
    'DCGM': 'avg by (Hostname, instance, gpu) (DCGM_FI_DEV_GPU_UTIL)',
    'Storage': 'count(node_filesystem_size_bytes{mountpoint="/"})',
    'Network': 'count(node_network_receive_bytes_total{device!="lo"})',
}
NODE_QUERIES = {
    'CPU used (%)': '100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])))',
    'Memory used (%)': '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)',
    'Root disk used (%)': '100 * (1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"})',
    'Network receive (B/s)': 'sum by (instance) (rate(node_network_receive_bytes_total{device!="lo"}[5m]))',
}


def exporter_summary(state, item, *, probe=False):
    queries = dict(EXPORTERS)
    if item.platform != 'Slurm':
        del queries['Slurm']
    if not probe:
        del queries['Storage'], queries['Network']
        queries.update(NODE_QUERIES)
        queries['GPU temperature (°C)'] = 'max by (Hostname, instance, gpu) (DCGM_FI_DEV_GPU_TEMP)'
    rows, errors, detected = [], [], []

    def read(entry):
        label, expr = entry
        try:
            data = state.promql.query_range(item.target, expr, 2, 30)
            # Only accept points from the latest evaluation. An older sample can outlive an exporter.
            series = [s for s in data['series'] if s['points'] and s['points'][-1][0] == data['end']]
            return label, series, data['truncated']
        except Exception:
            return label, None, False

    with ThreadPoolExecutor(max_workers=4) as pool:
        for label, series, truncated in pool.map(read, queries.items()):
            if series is None:
                errors.append(f'{label} query failed.')
                continue
            if truncated:
                errors.append(f'{label} is limited to the first 20 series.')
            if series and label in EXPORTERS:
                detected.append(label)
            for sample in series:
                labels = sample['labels']
                metric = labels.get('__name__', 'Slurm') if label == 'Slurm' else label
                if label == 'Slurm':
                    if metric.startswith(('slurm_jobs', 'slurm_queue')) and 'Jobs' not in detected:
                        detected.append('Jobs')
                    if metric.startswith('slurm_partition') and 'Partitions' not in detected:
                        detected.append('Partitions')
                if label == 'DCGM':
                    metric = 'GPU utilization (%)'
                target = ' · '.join(str(labels[k]) for k in ('Hostname', 'instance', 'partition', 'state', 'gpu')
                                    if k in labels)
                if not probe and label != 'Nodes':
                    rows.append({'metric': metric, 'target': target or 'Cluster',
                                 'value': sample['points'][-1][1], 'time': sample['points'][-1][0]})
    required = 'Slurm' if item.platform == 'Slurm' else 'Nodes'
    if required not in detected:
        if probe:
            raise RegistrationError(f'No current {required} metrics. Check the dedicated Prometheus source and exporter.')
        errors.append(f'No current {required} metrics.')
    return {'metrics': rows, 'errors': errors, 'capabilities': detected}
