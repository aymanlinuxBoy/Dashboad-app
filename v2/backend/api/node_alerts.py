"""Alert rules for one node, built from plain choices (metric, operator, threshold) instead of typed PromQL.

The browser sends the node name and the choices. This module maps them to a fixed expression, scoped
to that node's exporter instance, and hands the result to the same RuleWriter the Alert rules tab uses.
The user never types PromQL here, so every rule made from this form has the same shape.
"""
import json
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


def node_instances(kube):
    """Map node names to the exporter instances used in PromQL."""
    data = json.loads(kube._raw_text(
        '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?'
        + 'query=node_uname_info'))
    out = {}
    for r in data.get('data', {}).get('result', []):
        name = r['metric'].get('nodename')
        if name and r['metric'].get('instance'):
            out[name] = r['metric']['instance']
    return out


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


# ---- Plain-text phrase -> choices. Deterministic: only the words below are understood. ----

_METRIC_WORDS = [
    (re.compile(r'\b(cpu|processor)\b'), 'cpu'),
    (re.compile(r'\b(memory|ram|mem)\b'), 'memory'),
    (re.compile(r'\b(not\s*ready|notready)\b'), 'ready'),
]
_OPERATOR_WORDS = [
    (re.compile(r'\b(above|over|more than|greater than|higher than)\b'), '>'),
    (re.compile(r'\b(below|under|less than|lower than)\b'), '<'),
]
_THRESHOLD = re.compile(r'(\d{1,3})\s*(%|percent\b)?')
_DURATION = re.compile(r'\bfor\s*(\d{1,3})\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?)\b')
_SEVERITY = re.compile(r'\b(critical|warning|info)\b')
_UNIT = {'s': 's', 'sec': 's', 'secs': 's', 'second': 's', 'seconds': 's',
         'm': 'm', 'min': 'm', 'mins': 'm', 'minute': 'm', 'minutes': 'm',
         'h': 'h', 'hr': 'h', 'hrs': 'h', 'hour': 'h', 'hours': 'h'}
PHRASE_MAX = 200


def parse_phrase(text):
    """Reads a sentence such as 'alert me when CPU above 70% for 5 minutes, critical'.
    Returns the choices it found (metric, operator, threshold, for, severity). Fields not in the
    text are None, so the form keeps its current value for them. Raises RuleError if the metric is
    missing, or if a metric that needs a threshold has no operator or threshold."""
    t = (text or '').strip().lower()
    if not t or len(t) > PHRASE_MAX:
        raise RuleError('Describe the alert in one sentence, up to %d characters.' % PHRASE_MAX)

    metric = None
    for pattern, key in _METRIC_WORDS:
        if pattern.search(t):
            metric = key
            break
    if metric is None:
        raise RuleError('I could not find the metric. Use CPU, memory or "not Ready".')

    if metric == 'ready':
        operator = threshold = None
    else:
        operator = None
        for pattern, op in _OPERATOR_WORDS:
            if pattern.search(t):
                operator = op
                break
        if operator is None:
            raise RuleError('I could not find "above" or "below" for %s.' % metric)
        # Read the number after the operator word. The duration ("for 5m") is removed first, so its
        # number is never taken as the threshold.
        without_duration = _DURATION.sub(' ', t)
        op_words = _OPERATOR_WORDS[0][0] if operator == '>' else _OPERATOR_WORDS[1][0]
        after = op_words.search(without_duration)
        tail = without_duration[after.end():] if after else ''
        m = _THRESHOLD.search(tail)
        if not m:
            raise RuleError('I could not find the threshold, for example "above 70%".')
        threshold = int(m.group(1))

    d = _DURATION.search(t)
    duration = '%s%s' % (d.group(1), _UNIT[d.group(2)]) if d else None
    s = _SEVERITY.search(t)
    severity = s.group(1) if s else None
    return {'metric': metric, 'operator': operator, 'threshold': threshold,
            'for': duration, 'severity': severity}
