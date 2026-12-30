"""Alert rules created from the dashboard. Each rule is one PrometheusRule object in the monitoring
namespace, labelled release=kube-prometheus-stack (so Prometheus loads it) and
app.kubernetes.io/managed-by=runai-dashboard (so this module is the only one that changes it).

The dashboard keeps rule changes separate from its read-only Kubernetes client.
RuleWriter limits changes to:
- creating or deleting objects that carry the managed-by label; nothing else in monitoring is touched,
- a fixed set of fields, each checked (names, durations, severity, length, balanced brackets),
- a cap on how many rules the dashboard manages.
"""
import json
import re
import subprocess

from dashboard_core.kube_types import Endpoints, endpoints_of

MANAGED_LABEL = 'app.kubernetes.io/managed-by'
MANAGED_VALUE = 'runai-dashboard'
MAX_RULES = 50
# Set on every rule the dashboard creates, so Alertmanager can route warnings from these rules only.
ORIGIN_LABEL = 'origin'
ORIGIN_VALUE = 'runai-dashboard'
SEVERITIES = ('critical', 'warning', 'info')
ALERT_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,60}$')
DURATION_RE = re.compile(r'^([0-9]{1,4})(s|m|h)$')
EXPR_MAX = 500
SUMMARY_MAX = 200


class RuleError(ValueError):
    """A problem the browser can be shown. Never contains kubectl output, which can hold paths."""


def _balanced(expr):
    pairs = {')': '(', ']': '[', '}': '{'}
    stack = []
    quote = None
    for ch in expr:
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in '"\'`':
            quote = ch
        elif ch in '([{':
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack and quote is None


def validate(alert, expr, for_, severity, summary):
    """Returns the cleaned fields or raises RuleError."""
    alert = (alert or '').strip()
    expr = (expr or '').strip()
    for_ = (for_ or '').strip()
    summary = (summary or '').strip()
    if not ALERT_RE.match(alert):
        raise RuleError('Alert name: start with a letter, then letters, digits or underscores (up to 61 characters).')
    if not expr or len(expr) > EXPR_MAX or '\n' in expr:
        raise RuleError('Expression: one line, 1 to %d characters.' % EXPR_MAX)
    if not _balanced(expr):
        raise RuleError('Expression: brackets or quotes are not balanced.')
    m = DURATION_RE.match(for_)
    if not m:
        raise RuleError('For: a duration such as 30s, 2m or 1h.')
    seconds = int(m.group(1)) * {'s': 1, 'm': 60, 'h': 3600}[m.group(2)]
    if seconds > 24 * 3600:
        raise RuleError('For: at most 24h.')
    if severity not in SEVERITIES:
        raise RuleError('Severity: critical, warning or info.')
    if len(summary) > SUMMARY_MAX or '\n' in summary:
        raise RuleError('Summary: one line, up to %d characters.' % SUMMARY_MAX)
    return {'alert': alert, 'expr': expr, 'for': for_, 'severity': severity, 'summary': summary}


def object_name(alert):
    """'DeploymentDown' -> 'dash-deploymentdown'. Kubernetes object names are lowercase."""
    slug = re.sub(r'[^a-z0-9]+', '-', alert.lower()).strip('-')
    return ('dash-' + slug)[:63].rstrip('-')


def build_object(fields, endpoints=None):
    endpoints = endpoints or Endpoints()
    name = object_name(fields['alert'])
    return {
        'apiVersion': 'monitoring.coreos.com/v1',
        'kind': 'PrometheusRule',
        'metadata': {
            'name': name,
            'namespace': endpoints.rule_namespace,
            'labels': dict({'release': endpoints.rule_release}, **{MANAGED_LABEL: MANAGED_VALUE}),
        },
        'spec': {'groups': [{
            'name': name,
            'rules': [{
                'alert': fields['alert'],
                'expr': fields['expr'],
                'for': fields['for'],
                'labels': {'severity': fields['severity'], ORIGIN_LABEL: ORIGIN_VALUE},
                'annotations': {'summary': fields['summary']},
            }],
        }]},
    }


def _alerts_in(items):
    """Flattens PrometheusRule objects to one row per alert rule."""
    rows = []
    for item in items:
        for group in (item.get('spec') or {}).get('groups') or []:
            for rule in group.get('rules') or []:
                if 'alert' not in rule:
                    continue
                rows.append({
                    'alert': rule['alert'],
                    'expr': rule.get('expr', ''),
                    'for': rule.get('for', ''),
                    'severity': (rule.get('labels') or {}).get('severity', ''),
                    'summary': (rule.get('annotations') or {}).get('summary', ''),
                    'object': item['metadata']['name'],
                })
    return rows


class RuleWriter:
    """Talks to kubectl. `run(args, stdin=None)` returns (returncode, stdout, stderr)."""

    def __init__(self, kubectl, context, run=None, endpoints=None):
        self.kubectl = kubectl
        self.context = context
        self.endpoints = endpoints or Endpoints()
        self._run = run or self._kubectl

    def _kubectl(self, args, stdin=None):
        cmd = [self.kubectl, '--context', self.context, '--request-timeout=15s'] + args
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired):
            raise RuleError('kubectl did not run or timed out.')
        return p.returncode, p.stdout, p.stderr

    def _managed_items(self):
        code, out, _ = self._run(['get', 'prometheusrules', '-n', self.endpoints.rule_namespace,
                                  '-l', '%s=%s' % (MANAGED_LABEL, MANAGED_VALUE), '-o', 'json'])
        if code != 0:
            raise RuleError('Could not read alert rules. Check the dashboard ServiceAccount permissions.')
        return json.loads(out).get('items', [])

    def list(self):
        return _alerts_in(self._managed_items())

    def create(self, alert, expr, for_, severity, summary):
        fields = validate(alert, expr, for_, severity, summary)
        items = self._managed_items()
        if len(items) >= MAX_RULES:
            raise RuleError('The dashboard already manages %d alert rules. Delete one first.' % MAX_RULES)
        if any(row['alert'] == fields['alert'] for row in _alerts_in(items)):
            raise RuleError('An alert named %s already exists.' % fields['alert'])
        obj = build_object(fields, self.endpoints)
        code, _, _ = self._run(['create', '-f', '-'], stdin=json.dumps(obj))
        if code != 0:
            raise RuleError('Could not create the alert rule. Check the expression and the dashboard permissions.')
        return fields

    def delete(self, alert):
        """Deletes the rule only if its object carries the managed-by label."""
        name = object_name(alert)
        code, out, _ = self._run(['get', 'prometheusrule', name, '-n', self.endpoints.rule_namespace, '-o', 'json'])
        if code != 0:
            raise RuleError('Alert rule not found.')
        labels = (json.loads(out).get('metadata') or {}).get('labels') or {}
        if labels.get(MANAGED_LABEL) != MANAGED_VALUE:
            raise RuleError('This rule was not created by the dashboard, so it is not changed here.')
        code, _, _ = self._run(['delete', 'prometheusrule', name, '-n', self.endpoints.rule_namespace, '--wait=false'])
        if code != 0:
            raise RuleError('Could not delete the alert rule.')


def add_health(rows, prometheus_rules):
    """Adds state and health from Prometheus' /api/v1/rules. `prometheus_rules` is that response's data."""
    by_name = {}
    for group in (prometheus_rules or {}).get('groups', []):
        for rule in group.get('rules', []):
            if rule.get('type') == 'alerting':
                by_name[rule.get('name')] = rule
    out = []
    for row in rows:
        live = by_name.get(row['alert'], {})
        out.append(dict(row, state=live.get('state', 'not loaded'), health=live.get('health', 'unknown'),
                        lastError=live.get('lastError', '')))
    return out


def writer_for(kube):
    return RuleWriter(kube.kubectl, kube.context, endpoints=endpoints_of(kube))


def list_with_health(kube):
    """Keep managed rules visible if Prometheus cannot supply their status."""
    rows = writer_for(kube).list()
    errors = {}
    try:
        prom = json.loads(kube._raw_text(endpoints_of(kube).prometheus.proxy('/api/v1/rules'))).get('data', {})
        rows = add_health(rows, prom)
    except Exception:
        errors['health'] = 'Prometheus rule status is not reachable. Rules are listed without state.'
        rows = add_health(rows, {})
    return {'rules': rows, 'errors': errors}
