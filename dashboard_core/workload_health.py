"""Join pods with their controllers and assess rollout and container health."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .config import KUBECTL_WORKERS
from .kube_types import KubeError

SEV_RANK = {'info': 0, 'warning': 1, 'critical': 2}
CRITICAL_REASONS = {'CrashLoopBackOff', 'ImagePullBackOff', 'ErrImagePull', 'OOMKilled',
                    'Error', 'Unschedulable'}


def _k8s_time(s):
    """Parse a Kubernetes RFC3339 timestamp (optional fractional seconds). None if unusable."""
    if not s:
        return None
    try:
        return datetime.strptime(s.split('.')[0].rstrip('Z') + 'Z',
                                  '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _owned_by(pod, kind, name):
    """True if the pod's controller is this workload. Matching by label alone is wrong:
    a Deployment and a DaemonSet can share labels (e.g. app=nvidia-dcgm-exporter), and
    then one would claim the other's pods. A Deployment's pods are owned by a ReplicaSet
    named '<deployment>-<hash>'; the hash has no hyphen, so 'web' does not claim 'web-api'."""
    for ref in pod.get('metadata', {}).get('ownerReferences') or []:
        rs = ref.get('name', '')
        if kind == 'Deployment':
            if ref.get('kind') == 'ReplicaSet' and rs.startswith(name + '-') \
                    and '-' not in rs[len(name) + 1:]:
                return True
        elif ref.get('kind') == kind and rs == name:
            return True
    return False


def collect_workload_health(kube, namespaces, thresholds):

    now = datetime.now(timezone.utc)
    not_ready_cutoff = timedelta(minutes=thresholds.get('notReadyMinutes', 5))
    restart_window = timedelta(minutes=thresholds.get('recentRestartWindowMinutes', 60))
    restart_warn_at = thresholds.get('restartWarnAt', 3)

    try:
        existing_ns = {n['metadata']['name']
                      for n in kube._run(['get', 'namespaces', '-o', 'json']).get('items', [])}
    except KubeError as e:
        existing_ns, ns_list_error = None, str(e)  # couldn't check; try every namespace anyway
    else:
        ns_list_error = None

    errors, not_found, workloads, warnings = {}, [], [], []
    if ns_list_error:
        errors['_namespaceList'] = ns_list_error + ' (could not pre-check which namespaces exist)'

    def fetch(ns):
        try:
            return ns, kube._run(['get', 'deployments,statefulsets,daemonsets,pods',
                                  '-n', ns, '-o', 'json']).get('items', []), None
        except KubeError as e:
            return ns, None, str(e)

    present = [ns for ns in namespaces if existing_ns is None or ns in existing_ns]
    # One kubectl call per namespace, run in parallel; results come back in input order.
    with ThreadPoolExecutor(max_workers=KUBECTL_WORKERS) as pool:
        fetched = {ns: (items, err) for ns, items, err in pool.map(fetch, present)}

    for ns in namespaces:
        if existing_ns is not None and ns not in existing_ns:
            not_found.append(ns)
            continue
        items, err = fetched[ns]
        if err is not None:
            errors[ns] = err
            continue

        pods_in_ns = [i for i in items if i.get('kind') == 'Pod']
        for item in items:
            kind = item.get('kind')
            if kind not in ('Deployment', 'StatefulSet', 'DaemonSet'):
                continue
            meta, spec, status = item['metadata'], item.get('spec', {}), item.get('status', {})
            owned = [p for p in pods_in_ns if _owned_by(p, kind, meta['name'])]

            if kind == 'DaemonSet':
                desired = status.get('desiredNumberScheduled', 0)
                current = status.get('numberReady', 0)
                updated = status.get('updatedNumberScheduled', 0)
            else:
                desired = spec.get('replicas', 1)
                current = status.get('readyReplicas', 0)
                updated = status.get('updatedReplicas', 0)
            if kind == 'Deployment':
                progressing = next((c for c in status.get('conditions', [])
                                    if c.get('type') == 'Progressing'), None)
                rollout = ('stalled' if progressing and
                          progressing.get('reason') == 'ProgressDeadlineExceeded'
                          else 'complete' if updated >= desired else 'progressing')
            else:
                rollout = 'complete' if current >= desired else 'progressing'

            pod_rows = []
            for p in owned:
                pstatus = p.get('status', {})
                phase = pstatus.get('phase')
                cstats = pstatus.get('containerStatuses', [])
                reasons, recent_restarts = [], 0
                for c in cstats:
                    state = c.get('state') or {}
                    waiting, terminated = state.get('waiting') or {}, state.get('terminated') or {}
                    if waiting.get('reason'):
                        reasons.append(waiting['reason'])
                    if terminated.get('reason') and terminated['reason'] != 'Completed':
                        reasons.append(terminated['reason'])
                    finished = _k8s_time(((c.get('lastState') or {}).get('terminated') or {})
                                              .get('finishedAt'))
                    if finished and now - finished <= restart_window:
                        recent_restarts = max(recent_restarts, c.get('restartCount', 0))
                scheduled = next((c for c in pstatus.get('conditions', [])
                                  if c.get('type') == 'PodScheduled'), None)
                if scheduled and scheduled.get('status') == 'False' and \
                        scheduled.get('reason') == 'Unschedulable':
                    reasons.append('Unschedulable')
                ready = next((c for c in pstatus.get('conditions', []) if c.get('type') == 'Ready'), None)
                not_ready_since = None
                if ready and ready.get('status') != 'True':
                    t = _k8s_time(ready.get('lastTransitionTime'))
                    if t:
                        not_ready_since = now - t

                reasons = sorted(set(reasons))
                severity = None
                if any(r in CRITICAL_REASONS for r in reasons):
                    severity = 'critical'
                elif reasons or recent_restarts >= restart_warn_at or \
                        (not_ready_since and not_ready_since > not_ready_cutoff):
                    severity = 'warning'
                    if recent_restarts >= restart_warn_at:
                        reasons.append('%d restart(s) in the last %dm' %
                                      (recent_restarts, thresholds.get('recentRestartWindowMinutes', 60)))
                    if not_ready_since and not_ready_since > not_ready_cutoff:
                        reasons.append('not ready for %dm' % int(not_ready_since.total_seconds() // 60))
                elif phase not in ('Running', 'Succeeded') and \
                        not_ready_since and not_ready_since > timedelta(minutes=1):
                    severity = 'info'
                    reasons.append(phase or 'unknown phase')

                pod_rows.append({'namespace': ns, 'name': p['metadata']['name'], 'phase': phase,
                                 'node': p.get('spec', {}).get('nodeName'),
                                 'restarts': sum(c.get('restartCount', 0) for c in cstats),
                                 'reasons': reasons, 'severity': severity})
                if severity:
                    warnings.append({'namespace': ns, 'kind': kind, 'workload': meta['name'],
                                     'pod': p['metadata']['name'], 'severity': severity,
                                     'reasons': reasons})

            pod_sevs = [p['severity'] for p in pod_rows if p['severity']]
            if desired and current == 0:
                workload_sev = 'critical'
            elif current < desired:
                workload_sev = 'warning'
            elif pod_sevs:
                workload_sev = max(pod_sevs, key=lambda s: SEV_RANK[s])
            else:
                workload_sev = None

            workloads.append({'namespace': ns, 'kind': kind, 'name': meta['name'],
                              'desired': desired, 'current': current, 'updated': updated,
                              'rollout': rollout, 'severity': workload_sev, 'pods': pod_rows})

    result = {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'namespaces': namespaces, 'notFound': not_found, 'errors': errors,
              'workloads': sorted(workloads, key=lambda w: (w['namespace'], w['kind'], w['name'])),
              'warnings': warnings}
    return result
