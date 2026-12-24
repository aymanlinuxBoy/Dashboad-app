"""Retrieve and normalize Alertmanager events over HTTP or the Kubernetes proxy."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from dashboard_core.kubernetes import Kube


def fetch_alerts(kube: Kube, alertmanager: str):
    try:
        with urlopen(alertmanager + '/api/v2/alerts', timeout=8) as response:
            entries = json.load(response)
    except URLError as exc:
        # The default service DNS name only resolves inside Kubernetes.
        if os.environ.get('ALERTMANAGER_URL') or isinstance(exc, HTTPError):
            raise
        entries = json.loads(kube._raw_text(
            '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-alertmanager:9093/proxy/api/v2/alerts'))
    if not isinstance(entries, list):
        raise ValueError('Unexpected alert response')
    rows = []
    for entry in entries:
        labels = entry['labels']
        resource = next((labels[k] for k in ('persistentvolumeclaim', 'pod', 'deployment', 'node', 'instance', 'job')
                         if labels.get(k)), '')
        rows.append({'id': entry['fingerprint'], 'name': labels['alertname'],
                     'severity': labels.get('severity', 'unknown'), 'state': entry['status']['state'],
                     'namespace': labels.get('namespace', ''), 'resource': resource,
                     'summary': entry.get('annotations', {}).get('summary', ''), 'startsAt': entry['startsAt']})
    rank = {'critical': 0, 'warning': 1, 'info': 2}
    rows.sort(key=lambda row: (row['state'] != 'active', rank.get(row['severity'], 3), row['name']))
    return {'alerts': rows}
