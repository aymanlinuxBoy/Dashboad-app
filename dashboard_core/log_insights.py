"""Group and redact log samples for rule-based and optional AI analysis."""
import json
import os
import re
import time
from urllib.request import Request, urlopen

from .cache import StaleCache

# Known failure patterns for the log agent: (regex, title, severity, recommendation). First match wins.
LOG_PATTERNS = [
    (r'out of memory|oomkill|cannot allocate memory', 'Out of memory', 'critical',
     'Raise the container memory limit or reduce its load. Check the pod for OOMKilled restarts on the Kubernetes tab.'),
    (r'no space left on device|\bENOSPC\b', 'Disk full', 'critical',
     'Free space or expand the volume. Check the Storage tab for the node or PVC that is filling up.'),
    (r'\bpanic\b|\bfatal\b', 'Panic or fatal error', 'critical',
     'Open the pod logs at the time shown for the stack trace. Repeated fatals usually mean a crash loop; check the restart count.'),
    (r'connection refused', 'Connection refused', 'warning',
     'The target is not listening. Check that the dependent service and its pods are running and the port is correct.'),
    (r'timed out|timeout|deadline exceeded', 'Timeouts', 'warning',
     'Something downstream is slow or unreachable. Check the target pod health and node load; repeated timeouts often mean an overloaded node.'),
    (r'x509|certificate|tls handshake', 'Certificate or TLS error', 'warning',
     'Check certificate expiry and the CA that the client trusts.'),
    (r'forbidden|unauthori[sz]ed|permission denied|\b40[13]\b', 'Authorization failure', 'warning',
     'Check the service account RBAC and any token or secret the component uses.'),
    (r'no such host|name resolution', 'DNS resolution failure', 'warning',
     'Check the CoreDNS pods and the service name the component is calling.'),
]
SEVERITY_RANK = {'critical': 0, 'warning': 1, 'info': 2}
_SIG_TIME = re.compile(r'\d{4}[-/]\d{2}[-/]\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?|\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b')
_SIG_UUID = re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', re.I)
_SIG_IP = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b')
_SIG_HEX = re.compile(r'\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b', re.I)
_SIG_NUM = re.compile(r'\d+(?:\.\d+)?')
_REDACT = [(re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+'), '<email>'),
           (re.compile(r'(?i)\b(bearer\s+|token[=:]\s*|password[=:]\s*|secret[=:]\s*)\S+'), r'\1<redacted>'),
           (_SIG_IP, '<ip>')]


def log_signature(message):
    """Collapses ids, addresses and numbers so that one repeated error becomes one group."""
    s = _SIG_TIME.sub('<time>', message[:400])
    s = _SIG_UUID.sub('<id>', s)
    s = _SIG_IP.sub('<ip>', s)
    s = _SIG_HEX.sub('<id>', s)
    s = _SIG_NUM.sub('<n>', s)
    return s.strip()[:160]


def redact(text):
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


def analyze_logs(lines, pods, cluster, namespace, minutes):
    """Rule-based pass over fetched log lines: groups warnings and errors by signature, matches
    known failure patterns, and ranks the pods with the most errors."""
    problems = [l for l in lines if l['level'] in ('ERROR', 'FATAL', 'WARN')]
    groups = {}
    for l in problems:
        g = groups.setdefault(log_signature(l['message']), {
            'count': 0, 'errorLines': 0, 'pods': set(), 'namespaces': set(), 'sample': l['message'][:240],
            'firstSeen': l['time'], 'lastSeen': l['time']})
        g['count'] += 1
        g['errorLines'] += l['level'] in ('ERROR', 'FATAL')
        g['pods'].add(l['pod'])
        g['namespaces'].add(l['namespace'])
        g['firstSeen'] = min(g['firstSeen'], l['time'])
        g['lastSeen'] = max(g['lastSeen'], l['time'])

    findings = []
    for g in groups.values():
        match = next((p for p in LOG_PATTERNS if re.search(p[0], g['sample'], re.I)), None)
        if match:
            title, severity, advice = match[1], match[2], match[3]
        elif g['errorLines']:
            title, severity = 'Repeated errors', 'warning'
            advice = 'Open the affected pod logs at the last-seen time and read the error for the component that failed.'
        else:
            title, severity = 'Repeated warnings', 'info'
            advice = 'Usually harmless on its own. Watch whether the count grows.'
        findings.append({'severity': severity, 'title': title, 'count': g['count'],
                         'pods': sorted(g['pods'])[:8], 'namespaces': sorted(g['namespaces']),
                         'sample': g['sample'], 'firstSeen': g['firstSeen'], 'lastSeen': g['lastSeen'],
                         'recommendation': advice})
    findings.sort(key=lambda f: (SEVERITY_RANK[f['severity']], -f['count']))

    hotspots = [{'namespace': p['namespace'], 'pod': p['pod'], 'lines': p['lines'], 'errors': p['errors']}
                for p in pods if p['errors'] > 0][:5]
    return {'updatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'cluster': cluster,
            'namespace': namespace, 'windowMinutes': minutes, 'sampleLines': len(lines),
            'problemLines': len(problems), 'findings': findings[:12], 'hotspots': hotspots}


LOG_AGENT_SYSTEM = (
    'You review log digests from a Run:ai GPU cluster and its Kubernetes control plane. The digest lists '
    'grouped warning and error messages with counts, pods and namespaces, plus rule-based findings. '
    'Reply in plain text with at most six numbered recommendations. For each one, state the problem, the pod '
    'or namespace involved, and the single most useful next check. Say when the evidence is too thin to '
    'conclude. Use only pods and messages that appear in the digest.')


class LogAgent:
    """Optional LLM review on top of the rule-based findings. It is off unless ANTHROPIC_API_KEY is set.
    It sends a redacted digest of grouped messages, never raw log lines."""

    URL = 'https://api.anthropic.com/v1/messages'

    def __init__(self):
        self.key = os.environ.get('ANTHROPIC_API_KEY', '').strip()
        self.model = os.environ.get('LOG_AGENT_MODEL', 'claude-sonnet-5-5')

    @property
    def enabled(self):
        return bool(self.key)

    def review(self, report):
        digest = {'cluster': report['cluster'], 'namespace': report['namespace'],
                  'windowMinutes': report['windowMinutes'], 'sampleLines': report['sampleLines'],
                  'problemLines': report['problemLines'],
                  'findings': [{'severity': f['severity'], 'title': f['title'], 'count': f['count'],
                                'pods': f['pods'], 'namespaces': f['namespaces'],
                                'sample': redact(f['sample'][:160]), 'ruleAdvice': f['recommendation']}
                               for f in report['findings'][:10]],
                  'hotspots': report['hotspots']}
        body = json.dumps({'model': self.model, 'max_tokens': 800, 'system': LOG_AGENT_SYSTEM,
                           'messages': [{'role': 'user', 'content': json.dumps(digest)}]}).encode()
        req = Request(self.URL, data=body, method='POST', headers={
            'x-api-key': self.key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
        with urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        text = ''.join(b.get('text', '') for b in data.get('content', []) if b.get('type') == 'text')
        return {'model': self.model, 'text': text.strip()}


class LogInsights(StaleCache):
    """Log analysis endpoint: fetches the lines, runs the rule-based pass, then the optional LLM review.
    Cached briefly, so repeated clicks do not re-query Loki or re-run the model."""

    def __init__(self, loki, agent):
        self._init_cache()
        self.loki, self.agent = loki, agent

    def report(self, view, loki_cluster, ns_prefix, text, exact, limit):
        key = ('insights', view, ns_prefix, text, exact, limit)
        return self._cached(key, 60, lambda: self._build(view, loki_cluster, ns_prefix, text, exact, limit))

    def _build(self, view, loki_cluster, ns_prefix, text, exact, limit):
        logs = self.loki.query(ns_prefix, text, limit=limit, exact=exact, cluster=loki_cluster)
        report = analyze_logs(logs['lines'], logs['pods'], logs['cluster'],
                              ns_prefix or 'all namespaces', logs['windowMinutes'])
        report['view'] = view
        if not self.agent.enabled:
            report['ai'] = {'enabled': False}
        else:
            try:
                report['ai'] = dict(self.agent.review(report), enabled=True)
            except Exception as e:  # the rule-based findings still stand
                report['ai'] = {'enabled': True, 'error': 'AI review failed: %s' % type(e).__name__}
        return report
