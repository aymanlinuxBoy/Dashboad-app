"""Kubernetes names, errors and resource quantities."""
import re
from dataclasses import dataclass, replace

K8S_NAME = re.compile(r'[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?')


class KubeError(Exception):
    pass


@dataclass(frozen=True)
class Service:
    """A Kubernetes Service reached through the API server's service proxy."""
    namespace: str
    name: str
    port: int
    scheme: str = 'http'

    def proxy(self, path=''):
        target = '%s:%d' % (self.name, self.port)
        if self.scheme != 'http':
            target = '%s:%s' % (self.scheme, target)
        return '/api/v1/namespaces/%s/services/%s/proxy%s' % (self.namespace, target, path)


@dataclass(frozen=True)
class Endpoints:
    """Where a cluster's monitoring stack lives. The defaults match kube-prometheus-stack,
    the NVIDIA GPU Operator and loki-distributed, so existing installations need no settings."""
    prometheus: Service = Service('monitoring', 'kube-prometheus-stack-prometheus', 9090)
    alertmanager: Service = Service('monitoring', 'kube-prometheus-stack-alertmanager', 9093)
    loki: Service = Service('logging', 'loki-loki-distributed-gateway', 80)
    dcgm_namespace: str = 'gpu-operator'
    dcgm_selector: str = 'app=nvidia-dcgm-exporter'
    dcgm_port: int = 9400
    rule_namespace: str = 'monitoring'
    rule_release: str = 'kube-prometheus-stack'

    def with_changes(self, **changes):
        return replace(self, **{k: v for k, v in changes.items() if v is not None})


def endpoints_of(kube):
    """The monitoring endpoints of a Kube client; test doubles without any get the defaults."""
    return getattr(kube, 'endpoints', None) or Endpoints()


_UNITS = [('Ki', 1024), ('Mi', 1024**2), ('Gi', 1024**3), ('Ti', 1024**4),
          ('k', 1e3), ('M', 1e6), ('G', 1e9), ('T', 1e12), ('m', 1e-3), ('u', 1e-6), ('n', 1e-9)]


def qty(s):
    """Parse a Kubernetes quantity ('2101m', '6581Mi', '512M', '4') into a float."""
    if s in (None, ''):
        return 0.0
    s = str(s)
    for suffix, mult in _UNITS:
        if s.endswith(suffix):
            return float(s[:-len(suffix)]) * mult
    return float(s)
