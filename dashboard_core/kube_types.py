"""Kubernetes names, errors and resource quantities."""
import re

K8S_NAME = re.compile(r'[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?')


class KubeError(Exception):
    pass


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
