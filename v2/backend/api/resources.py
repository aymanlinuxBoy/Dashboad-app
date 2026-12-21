"""Read-only collection discovery and monitoring summaries for the React dashboard."""
import re
import subprocess
import time
from urllib.parse import quote, urlencode

import yaml

from api.legacy import app_v2

KubeError = app_v2.KubeError


def resource_summary(resource, obj):
    """Project monitoring fields only. Never forward manifests, env, annotations or data."""
    meta = obj['metadata']
    result = dict(name=meta['name'], namespace=meta.get('namespace', ''),
                  uid=meta.get('uid'), created=meta.get('creationTimestamp'),
                  owners=[o['kind'] + '/' + o['name'] for o in meta.get('ownerReferences') or []])
    if resource in ('pods', 'replicasets.apps'):
        result['controllerUid'] = next((o.get('uid') for o in meta.get('ownerReferences') or []
                                        if o.get('controller') is True), None)
    spec, status = obj.get('spec'), obj.get('status')
    spec = spec if isinstance(spec, dict) else {}
    status = status if isinstance(status, dict) else {}
    conditions = status.get('conditions')
    conditions = conditions if isinstance(conditions, list) else []
    result['conditions'] = [{k: c[k] for k in ('type', 'status', 'reason', 'lastTransitionTime')
                             if isinstance(c.get(k), str)} for c in conditions if isinstance(c, dict)]
    flags = {c.get('type'): c.get('status') for c in result['conditions']}
    phase = status.get('phase')
    state = phase if isinstance(phase, str) else '—'
    details = {}
    if 'Ready' in flags:
        state = {'True': 'Ready', 'False': 'Not ready'}.get(flags['Ready'], 'Unknown')
    if resource == 'pods':
        containers = status.get('containerStatuses') or []
        init = status.get('initContainerStatuses') or []
        ready = sum(bool(c.get('ready')) for c in containers)
        total = len(spec.get('containers') or [])
        state = status.get('reason') or phase or 'Unknown'
        for c in init + containers:
            waiting = (c.get('state') or {}).get('waiting') or {}
            if waiting.get('reason'):
                state = waiting['reason']
                break
        if state == 'Running' and (ready < total or flags.get('Ready') == 'False'):
            state = 'Not ready'
        details = {'Node': spec.get('nodeName'), 'Pod IP': status.get('podIP'),
                   'Containers': ', '.join(c['name'] for c in spec.get('containers') or []),
                   'Restarts': sum(c.get('restartCount', 0) for c in init + containers)}
        result['ready'] = f'{ready}/{total}'
    elif resource in ('deployments.apps', 'statefulsets.apps', 'replicasets.apps',
                      'daemonsets.apps', 'replicationcontrollers'):
        daemon = resource == 'daemonsets.apps'
        desired = status.get('desiredNumberScheduled') if daemon else spec.get('replicas', 1)
        ready = status.get('numberReady' if daemon else 'readyReplicas', 0)
        state = ('Unknown' if desired is None else 'Scaled down' if desired == 0 else
                 'Ready' if ready >= desired else 'Not ready')
        result['ready'] = f'{ready}/{desired}' if desired is not None else ''
        details = {'Desired': desired, 'Ready': ready,
                   'Updated': status.get('updatedNumberScheduled' if daemon else 'updatedReplicas')}
    elif resource == 'jobs.batch':
        state = next((f for f in ('Failed', 'Complete', 'Suspended') if flags.get(f) == 'True'),
                     'Active' if status.get('active') else 'Pending')
        details = {k.title(): status.get(k, 0) for k in ('active', 'failed', 'succeeded')}
    elif resource == 'cronjobs.batch':
        state = 'Suspended' if spec.get('suspend') else 'Scheduled'
        details = {'Schedule': spec.get('schedule'), 'Last scheduled': status.get('lastScheduleTime')}
    elif resource == 'nodes':
        details = {'Kubelet': (status.get('nodeInfo') or {}).get('kubeletVersion'),
                   'Scheduling': 'Disabled' if spec.get('unschedulable') else 'Enabled'}
    elif resource == 'services':
        state = spec.get('type', 'ClusterIP')
        details = {'Cluster IP': spec.get('clusterIP'),
                   'Ports': ', '.join(str(p['port']) for p in spec.get('ports') or [])}
    elif resource in ('events', 'events.events.k8s.io'):
        state = obj.get('type', '—')
        target = obj.get('involvedObject') or obj.get('regarding') or {}
        details = {'Reason': obj.get('reason'), 'Object': target.get('name'),
                   'Message': obj.get('message') or obj.get('note')}
    elif resource in ('persistentvolumeclaims', 'persistentvolumes'):
        details = {'Storage class': spec.get('storageClassName'),
                   'Capacity': (status.get('capacity') or spec.get('capacity') or {}).get('storage')}
    result['status'] = 'Terminating' if meta.get('deletionTimestamp') else state
    result['details'] = {k: v for k, v in details.items() if v is not None}
    return result


def _discover(kube):
    cmd = [kube.kubectl, '--context', kube.context, '--request-timeout=15s',
           'api-resources', '--verbs=list', '--no-headers']
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise KubeError('kubectl discovery did not run or timed out') from None
    # A failing aggregated API can leave other groups available.
    output, partial = result.stdout, result.returncode != 0
    catalog = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        plural, (version, scoped, kind) = fields[0], fields[-3:]
        if (not re.fullmatch('[a-z][a-z0-9-]*', plural)
                or not re.fullmatch(r'(?:[a-z0-9][-a-z0-9.]*/)?[a-z0-9][-a-z0-9]*', version)
                or scoped not in ('true', 'false')):
            continue
        group = version.partition('/')[0] if '/' in version else ''
        key = plural + ('.' + group if group else '')
        catalog[key] = dict(id=key, plural=plural, version=version, kind=kind,
                            namespaced=scoped == 'true')
    if not catalog:
        raise KubeError('No listable Kubernetes resources discovered.')
    return catalog, partial


def _collection_path(catalog, resource, namespace, *, single=False):
    item = catalog.get(resource)
    if not item or (single and item['namespaced'] != bool(namespace)):
        raise ValueError('Unknown collection or incorrect namespace scope.')
    version = item['version']
    path = ('/apis/' if '/' in version else '/api/') + version
    if namespace:
        if not item['namespaced'] or not re.fullmatch('[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?', namespace):
            raise ValueError('Invalid namespace for this collection.')
        path += '/namespaces/' + namespace
    return path + '/' + item['plural']


def resources(kube, resource='', namespace='', cursor=''):
    catalog, partial = kube._cached('resourceCatalog', 300, lambda: _discover(kube))
    if not resource:
        return {'resources': list(catalog.values()), 'partial': partial}
    if len(cursor) > 8192:
        raise ValueError('Invalid page.')
    path = _collection_path(catalog, resource, namespace)
    query = {'limit': 500}
    if cursor:
        query['continue'] = cursor
    data = kube._run(['get', '--raw', path + '?' + urlencode(query)])
    if not isinstance(data.get('items'), list):
        raise KubeError('Expected a Kubernetes resource list.')
    return {'items': [resource_summary(resource, obj) for obj in data['items']],
            'next': (data.get('metadata') or {}).get('continue', '')}


# A manifest is for review only. In particular, last-applied annotations can
# contain the entire original object, including unencoded secret values.
_MASK = '[REDACTED]'
_SENSITIVE = re.compile(r'password|passwd|token|credential|privatekey|apikey|accesskey|clientsecret|'
                        r'connectionstring|authorization|kubeconfig|dockerconfig|^secret$|^auth$|^tlskey$')


def _review_fields(value):
    if isinstance(value, list):
        return [_review_fields(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, child in value.items():
        if key in ('annotations', 'managedFields'):
            continue
        field = re.sub('[^a-z0-9]', '', key.lower())
        if key in ('data', 'stringData', 'binaryData') and isinstance(child, dict):
            out[key] = {k: _MASK for k in child}
        elif key in ('args', 'command', 'httpHeaders') or (key == 'value' and 'name' in value):
            out[key] = _MASK
        elif _SENSITIVE.search(field) and not isinstance(child, (dict, list)):
            out[key] = _MASK
        else:
            out[key] = _review_fields(child)
    return out


def _get_resource(kube, resource, namespace, name, uid):
    # RBAC names can include colons. Never allow extra path components or queries.
    if not re.fullmatch(r'[a-zA-Z0-9_:][-a-zA-Z0-9_.:]{0,252}', name):
        raise ValueError('Invalid resource name.')
    catalog, _ = kube._cached('resourceCatalog', 300, lambda: _discover(kube))
    path = _collection_path(catalog, resource, namespace, single=True)
    obj = kube._run(['get', '--raw', path + '/' + quote(name, safe=':')])
    meta = obj.get('metadata') or {}
    if (meta.get('name') != name or (meta.get('namespace') or '') != namespace
            or (uid and meta.get('uid') != uid) or obj.get('kind') != catalog[resource]['kind']):
        raise KubeError('Resource identity changed. Refresh the list and select it again.')

    return obj


def resource_events(kube, namespace, uid):
    items = kube._run(['get', 'events', '-n', namespace, '--field-selector',
                       'involvedObject.uid=' + uid, '-o', 'json'])['items']
    rows = []
    for event in items:
        series = event.get('series') or {}
        rows.append({**{k: event.get(k) for k in ('type', 'reason', 'message')},
                     'count': series.get('count') or event.get('count') or 1,
                     'last': series.get('lastObservedTime') or event.get('lastTimestamp') or event.get('eventTime')})
    return {'events': sorted(rows, key=lambda e: e['last'] or '', reverse=True)[:20],
            'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}


def deployment_events(kube, namespace, name, uid):
    if not uid or not app_v2.K8S_NAME.fullmatch(name):
        raise ValueError('Invalid deployment identity.')
    deployment = _get_resource(kube, 'deployments.apps', namespace, name, uid)
    return resource_events(kube, namespace, deployment['metadata']['uid'])


def resource_yaml(kube, resource, namespace, name, uid=''):
    obj = _get_resource(kube, resource, namespace, name, uid)
    meta = obj.get('metadata') or {}
    if resource in ('secrets', 'configmaps') or obj['kind'] in ('Secret', 'ConfigMap'):
        # Allow only identity fields and masked key names, even for unfamiliar types.
        safe = {k: obj[k] for k in ('apiVersion', 'kind', 'type', 'immutable') if k in obj}
        safe['metadata'] = {k: meta[k] for k in ('name', 'namespace', 'uid', 'creationTimestamp',
                                                'resourceVersion') if k in meta}
        for key in ('data', 'stringData', 'binaryData'):
            if key in obj:
                safe[key] = {k: _MASK for k in obj[key] or {}}
    else:
        safe = _review_fields(obj)
    ordered = {k: safe.pop(k) for k in ('apiVersion', 'kind', 'metadata') if k in safe}
    ordered.update(safe)
    return {'yaml': yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True, width=120)}
