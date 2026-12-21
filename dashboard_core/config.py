"""Shared client defaults and monitored namespace configuration."""
import json
import os
import shutil
from pathlib import Path

from .kube_types import K8S_NAME

BASE = 'https://runai-poc-integrant.duckdns.org'
DEFAULT_KUBECTL = shutil.which('kubectl') or os.path.expanduser('~/.rd/bin/kubectl')
DEFAULT_THRESHOLDS = {'notReadyMinutes': 5, 'recentRestartWindowMinutes': 60, 'restartWarnAt': 3}
# Parallel kubectl calls per page load. Bounded so one refresh never starts dozens of processes.
KUBECTL_WORKERS = 5

DASHBOARD_CONFIG_DEFAULT = str(Path(__file__).resolve().parents[1] / 'config' / 'dashboard.json')
CONFIG_CLUSTERS = ('downstream', 'upstream')


def _parse_dashboard_config(text):
    """Parse config/dashboard.json:

        {"clusters": {"downstream": {"namespaces": {"runai": true, "kube-system": false}},
                      "upstream":   {"namespaces": {"monitoring": true}}},
         "thresholds": {"notReadyMinutes": 5, "recentRestartWindowMinutes": 60, "restartWarnAt": 3}}

    Each cluster has its own namespace list, so a namespace that only exists on one cluster is
    not looked up on the other. Any deviation from this shape raises ValueError; the caller keeps
    the last good configuration and reports the reason."""
    data = json.loads(text)  # json.JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError('top level must be an object')
    unknown = set(data) - {'clusters', 'thresholds'}
    if unknown:
        raise ValueError('unknown keys: %s' % ', '.join(sorted(unknown)))
    clusters = data.get('clusters')
    if not isinstance(clusters, dict):
        raise ValueError('"clusters" must be an object')
    parsed_clusters = {}
    for view, body in clusters.items():
        if view not in CONFIG_CLUSTERS:
            raise ValueError('cluster %r must be one of: %s' % (view, ', '.join(CONFIG_CLUSTERS)))
        ns_map = body.get('namespaces') if isinstance(body, dict) else None
        if not isinstance(ns_map, dict):
            raise ValueError('cluster %r needs a "namespaces" object' % view)
        enabled = []
        for name, on in ns_map.items():
            if not K8S_NAME.fullmatch(name):
                raise ValueError('namespace %r is not a valid Kubernetes name' % name)
            if not isinstance(on, bool):
                raise ValueError('namespace %r must be true or false' % name)
            if on:
                enabled.append(name)
        parsed_clusters[view] = {'namespaces': sorted(enabled)}
    thresholds = dict(DEFAULT_THRESHOLDS)
    raw = data.get('thresholds', {})
    if not isinstance(raw, dict):
        raise ValueError('"thresholds" must be an object')
    for key, val in raw.items():
        if key not in DEFAULT_THRESHOLDS:
            raise ValueError('unknown threshold %r' % key)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ValueError('threshold %r must be a whole number of zero or more' % key)
        thresholds[key] = val
    return {'clusters': parsed_clusters, 'thresholds': thresholds}


class DashboardConfig:
    """Re-reads the config file when its modification time changes. A bad edit keeps the last
    good configuration and records why; a missing file records that and keeps the last good
    one. Nothing is silently defaulted, so the reason is always available to show in the UI."""

    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._value = {'clusters': {}, 'thresholds': dict(DEFAULT_THRESHOLDS)}
        self.error = None

    def get(self):
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            self.error = 'no config file at %s' % self.path
            return self._value
        if mtime == self._mtime:
            return self._value
        self._mtime = mtime  # remember this version even if it is invalid, so it isn't re-parsed every request
        try:
            self._value = _parse_dashboard_config(Path(self.path).read_text())
        except (OSError, ValueError) as e:
            self.error = 'invalid config %s: %s' % (self.path, e)
            return self._value
        self.error = None
        return self._value

    def namespaces(self, view):
        return self.get()['clusters'].get(view, {}).get('namespaces', [])

    def thresholds(self):
        return self.get()['thresholds']
