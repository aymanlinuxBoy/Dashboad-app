"""Read-only pod projections for the React inspector. No environment or Secret values."""
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from api.legacy import app_v2
from api.resources import resource_summary


def pick(obj, *keys):
    return {k: obj[k] for k in keys if k in obj}


def environment(container):
    rows = []
    for env in container.get('env') or []:
        source = env.get('valueFrom') or {}
        kind, ref = next(iter(source.items()), ('literal', {}))
        rows.append({'name': env['name'], 'source': kind,
                     **pick(ref, 'key', 'fieldPath', 'resource', 'containerName', 'divisor', 'optional'),
                     'reference': ref.get('name')})
    for env in container.get('envFrom') or []:
        for kind in ('configMapRef', 'secretRef'):
            ref = env.get(kind)
            if ref:
                rows.append({'name': env.get('prefix', '') + '*', 'source': kind,
                             'reference': ref.get('name'), 'optional': ref.get('optional', False)})
    return rows


def container_info(c, role, status):
    state, current = next(iter((status.get('state') or {}).items()), ('unknown', {}))
    last = (status.get('lastState') or {}).get('terminated') or {}
    probes = []
    for name in ('readinessProbe', 'livenessProbe', 'startupProbe'):
        probe = c.get(name)
        if not probe:
            continue
        # Commands, HTTP paths and headers can contain credentials.
        method = next((k for k in ('exec', 'httpGet', 'tcpSocket', 'grpc') if k in probe), 'unknown')
        probes.append({'name': name, 'method': method, 'port': probe.get(method, {}).get('port'),
                       **pick(probe, 'initialDelaySeconds', 'periodSeconds', 'timeoutSeconds', 'failureThreshold')})
    return {
        **pick(c, 'name', 'image', 'imagePullPolicy', 'workingDir'),
        'role': role, 'state': state, 'ready': status.get('ready'), 'restarts': status.get('restartCount'),
        'current': pick(current, 'reason', 'startedAt', 'finishedAt', 'exitCode', 'signal'),
        'last': pick(last, 'reason', 'startedAt', 'finishedAt', 'exitCode', 'signal'),
        'resources': pick(c.get('resources') or {}, 'requests', 'limits'),
        'ports': [pick(p, 'name', 'protocol', 'containerPort', 'hostPort') for p in c.get('ports') or []],
        'mounts': [pick(m, 'name', 'mountPath', 'readOnly', 'subPath') for m in c.get('volumeMounts') or []],
        'security': pick(c.get('securityContext') or {}, 'privileged', 'allowPrivilegeEscalation',
                         'readOnlyRootFilesystem', 'runAsUser', 'runAsGroup', 'runAsNonRoot'),
        'probes': probes, 'environment': environment(c),
    }


def details(pod):
    meta, spec, status = pod['metadata'], pod['spec'], pod.get('status') or {}
    containers = []
    for role, field, stats in [('Application', 'containers', 'containerStatuses'),
                               ('Init', 'initContainers', 'initContainerStatuses'),
                               ('Ephemeral', 'ephemeralContainers', 'ephemeralContainerStatuses')]:
        by_name = {c['name']: c for c in status.get(stats) or []}
        for c in spec.get(field) or []:
            containers.append(container_info(c, role, by_name.get(c['name'], {})))
    volumes = []
    for v in spec.get('volumes') or []:
        kind = next((key for key in v if key != 'name'), 'unknown')
        source = v.get(kind) or {}
        volumes.append({'name': v['name'], 'type': kind,
                        'reference': source.get('claimName') or source.get('secretName') or source.get('name')})
    summary = resource_summary('pods', pod)
    return {**pick(summary, 'name', 'namespace', 'uid', 'created', 'owners', 'conditions', 'ready', 'status'),
            **pick(status, 'phase', 'hostIP', 'podIP', 'startTime', 'qosClass'),
            'labels': meta.get('labels') or {}, 'node': spec.get('nodeName'),
            'containers': containers, 'volumes': volumes,
            'scheduling': pick(spec, 'serviceAccountName', 'restartPolicy', 'priority', 'priorityClassName',
                               'schedulerName', 'dnsPolicy', 'hostNetwork', 'terminationGracePeriodSeconds',
                               'runtimeClassName', 'enableServiceLinks'),
            'nodeSelector': spec.get('nodeSelector') or {},
            'tolerations': [pick(t, 'key', 'operator', 'value', 'effect', 'tolerationSeconds')
                            for t in spec.get('tolerations') or []]}


def events(kube, namespace, uid):
    items = kube._run(['get', 'events', '-n', namespace, '--field-selector',
                       'involvedObject.uid=' + uid, '-o', 'json'])['items']
    rows = []
    for event in items:
        series = event.get('series') or {}
        rows.append({**pick(event, 'type', 'reason', 'message'),
                     'count': series.get('count') or event.get('count') or 1,
                     'last': series.get('lastObservedTime') or event.get('lastTimestamp') or event.get('eventTime')})
    return {'events': sorted(rows, key=lambda e: e['last'] or '', reverse=True)[:20],
            'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}


def usage(kube, namespace, name, start):
    path = '/apis/metrics.k8s.io/v1beta1/namespaces/' + namespace + '/pods/' + name
    data = kube._run(['get', '--raw', path])
    stamp = datetime.fromisoformat(data['timestamp'].replace('Z', '+00:00')).timestamp()
    if stamp < max(start, time.time() - 120):
        raise ValueError('Old usage sample')
    rows = {}
    for c in data['containers']:
        values = c.get('usage') or {}
        rows[c['name']] = {k: round(app_v2.qty(values[k]) * factor, 3)
                           for k, factor in [('cpu', 1000), ('memory', 1 / 2**20)] if values.get(k)}
    return {'containers': rows, 'timestamp': data['timestamp']}


def metrics(kube, meta):
    namespace, name = meta['namespace'], meta['name']
    birth = datetime.fromisoformat(meta['creationTimestamp'].replace('Z', '+00:00')).timestamp()
    end = int(time.time())
    start = max(end - 1800, math.ceil(birth))
    labels = 'namespace="%s",pod="%s"' % (namespace, name)
    containers = '{' + labels + ',container!="",container!="POD"}'
    interfaces = '{' + labels + ',interface!="lo"}'
    queries = {
        'cpu': 'sum(rate(container_cpu_usage_seconds_total' + containers + '[2m])) * 1000',
        'memory': 'sum(container_memory_working_set_bytes' + containers + ') / 1048576',
        'receive': 'sum(rate(container_network_receive_bytes_total' + interfaces + '[2m])) / 1024',
        'transmit': 'sum(rate(container_network_transmit_bytes_total' + interfaces + '[2m])) / 1024',
    }
    def history(expr):
        series = kube._prom_range(expr, start, end, 30)
        if not series:
            return []
        return [[t, round(float(v), 3)] for t, v in series[0]['values']
                if start <= t <= end and math.isfinite(float(v)) and float(v) >= 0]
    result = {'start': start, 'end': end, 'errors': []}
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {'usage': pool.submit(usage, kube, namespace, name, birth)}
        tasks.update({k: pool.submit(history, expr) for k, expr in queries.items()})
        for key, task in tasks.items():
            try:
                result[key] = task.result()
            except (app_v2.KubeError, KeyError, ValueError, TypeError, IndexError, OSError):
                result['errors'].append(key)
    return result


def inspect(kube, namespace, name, uid, section):
    if (section not in ('details', 'metrics', 'events') or not app_v2.K8S_NAME.fullmatch(name)
            or not app_v2.K8S_NAME.fullmatch(namespace) or len(namespace) > 63 or '.' in namespace):
        raise ValueError('Invalid pod request')
    pod = kube._run(['get', 'pod', name, '-n', namespace, '-o', 'json'])
    meta = pod['metadata']
    if (meta['name'] != name or meta['namespace'] != namespace or not meta.get('uid')
            or (uid and uid != meta['uid'])):
        raise app_v2.KubeError('Pod identity changed. Refresh the list and select it again.')
    if section == 'events':
        return events(kube, namespace, meta['uid'])
    if section == 'metrics':
        return metrics(kube, meta)
    return details(pod)
