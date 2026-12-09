"""Alert rules for one node, built from plain choices (metric, operator, threshold) instead of typed PromQL.

The browser sends the node name and the choices. This module maps them to a fixed expression, scoped
to that node's exporter instance, and hands the result to the same RuleWriter the Alert rules tab uses.
The user never types PromQL here, so every rule made from this form has the same shape.
"""
import re

from api.alert_rules import RuleError, validate

METRICS = {
    # key: (label used in the alert name, text shown in the UI)
    'cpu': ('Cpu', 'CPU usage'),
    'memory': ('Memory', 'memory usage'),
    'ready': ('NotReady', 'node not Ready'),
}
OPERATORS = {'>': 'Above', '<': 'Below'}
NODE_RE = re.compile(r'^[a-z0-9]([a-z0-9.-]{0,60}[a-z0-9])?$')


def _cpu(instance, op, threshold):
    return ('100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle",instance="%s"}[5m])) * 100) %s %d'
            % (instance, op, threshold))


def _memory(instance, op, threshold):
    return ('(1 - node_memory_MemAvailable_bytes{instance="%s"} / node_memory_MemTotal_bytes{instance="%s"}) * 100 %s %d'
            % (instance, instance, op, threshold))


def _ready(node):
    return 'kube_node_status_condition{node="%s",condition="Ready",status="true"} == 0' % node


def build(names, node, metric, operator, threshold, for_, severity):
    """names maps node name -> exporter instance (for example '176.57.189.45:9100').
    Returns the cleaned rule fields (alert, expr, for, severity, summary). Raises RuleError on bad input."""
    if not NODE_RE.match(node or ''):
        raise RuleError('Node: choose a node from the list.')
    if node not in names:
        raise RuleError('Node %s is not reported by Prometheus.' % node)
    if metric not in METRICS:
        raise RuleError('Metric: CPU usage, memory usage or node not Ready.')

    label, _ = METRICS[metric]
    # Alert names allow only letters, digits and underscores, so node names are sanitised for the name.
    token = re.sub(r'[^A-Za-z0-9]', '_', node)
    if metric == 'ready':
        # Fixed condition: the choices below do not apply to this metric.
        expr = _ready(node)
        alert = 'NodeNotReady_%s' % token
        summary = 'Node %s is not Ready. Created from the dashboard.' % node
    else:
        if operator not in OPERATORS:
            raise RuleError('Operator: above or below.')
        if not isinstance(threshold, int) or isinstance(threshold, bool) or not 0 <= threshold <= 100:
            raise RuleError('Threshold: a whole number from 0 to 100.')
        instance = names[node]
        expr = (_cpu if metric == 'cpu' else _memory)(instance, operator, threshold)
        alert = 'Node%s%s%d_%s' % (label, OPERATORS[operator], threshold, token)
        summary = 'Node %s %s %s %d%%. Created from the dashboard.' % (
            node, METRICS[metric][1], 'above' if operator == '>' else 'below', threshold)

    # Same checks as the Alert rules tab: name, one-line expression, duration, severity.
    return validate(alert, expr, for_, severity, summary)
