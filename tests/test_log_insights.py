"""Tests for log aggregation: all-namespace queries, the log analyzer and the optional AI review.
Standard library only; no cluster or Loki needed.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote_plus

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('app_v2', ROOT / 'app-v2.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


def loki_stream(entries):
    """entries: (namespace, pod, message) tuples in the shape the Loki gateway returns."""
    values = []
    for i, (ns, pod, msg) in enumerate(entries):
        raw = json.dumps({'message': msg, 'kubernetes': {'namespace_name': ns, 'pod_name': pod,
                                                         'container_name': 'c'}})
        values.append(['%d' % (1_700_000_000_000_000_000 + i), raw])
    return json.dumps({'status': 'success', 'data': {'result': [{'values': values}]}})


class FakeCompleted:
    def __init__(self, stdout):
        self.returncode, self.stdout = 0, stdout


class AllNamespaceQuery(unittest.TestCase):
    def setUp(self):
        self.loki = app.Loki('kubectl', 'upstream', 'downstream')

    def run_query(self, ns_prefix, stdout, **kw):
        with mock.patch.object(app.subprocess, 'run', return_value=FakeCompleted(stdout)) as run:
            result = self.loki.query(ns_prefix, **kw)
        logql = unquote_plus(run.call_args[0][0][-1])
        return result, logql

    def test_all_namespaces_has_no_namespace_or_line_filter(self):
        stdout = loki_stream([('logging', 'loki-gw', 'hello'), ('runai', 'scheduler', 'ERROR boom')])
        result, logql = self.run_query(None, stdout, cluster='local')
        self.assertIn('{cluster="local"}', logql)
        self.assertNotIn('|=', logql)
        namespaces = {l['namespace'] for l in result['lines']}
        self.assertEqual(namespaces, {'logging', 'runai'})  # not limited to the runai prefix
        self.assertEqual(result['namespacePrefix'], '*')

    def test_prefix_query_keeps_runai_filter(self):
        stdout = loki_stream([('runai', 'a', 'x'), ('logging', 'b', 'y')])
        result, logql = self.run_query('runai', stdout, cluster='downstream')
        self.assertIn('|= "runai"', logql)
        self.assertEqual({l['namespace'] for l in result['lines']}, {'runai'})

    def test_invalid_namespace_still_rejected(self):
        with self.assertRaises(ValueError):
            self.loki.query('Bad Namespace!', cluster='local')


class Signatures(unittest.TestCase):
    def test_ids_numbers_and_addresses_collapse(self):
        a = app.log_signature('timeout after 30s calling 10.0.0.5:8080 request 3f2a9c1b8e7d')
        b = app.log_signature('timeout after 45s calling 10.0.1.9:8080 request 9ab01c77f0e2')
        self.assertEqual(a, b)

    def test_timestamps_collapse(self):
        a = app.log_signature('time=2026-12-02T00:44:35.536Z level=ERROR msg="Scrape commit failed"')
        b = app.log_signature('time=2026-12-02T01:02:11.004Z level=ERROR msg="Scrape commit failed"')
        c = app.log_signature('E1202 00:44:32.936053 1 controller.go:495] "Reconciler error"')
        d = app.log_signature('E1202 09:10:01.000001 1 controller.go:495] "Reconciler error"')
        self.assertEqual(a, b)
        self.assertEqual(c, d)

    def test_different_messages_stay_apart(self):
        self.assertNotEqual(app.log_signature('disk full'), app.log_signature('connection refused'))


class Analyzer(unittest.TestCase):
    def line(self, level, msg, pod='p1', ns='runai', t='2026-12-02T10:00:00Z'):
        return {'time': t, 'namespace': ns, 'pod': pod, 'level': level, 'message': msg}

    def test_groups_and_matches_known_patterns(self):
        lines = [self.line('ERROR', 'connection refused to 10.0.0.1:443', pod='a'),
                 self.line('ERROR', 'connection refused to 10.0.0.2:443', pod='b'),
                 self.line('WARN', 'cache warm-up slow'),
                 self.line('INFO', 'all good')]
        pods = [{'namespace': 'runai', 'pod': 'a', 'lines': 5, 'errors': 1}]
        report = app.analyze_logs(lines, pods, 'downstream', 'all namespaces', 60)
        self.assertEqual(report['problemLines'], 3)
        top = report['findings'][0]
        self.assertEqual(top['title'], 'Connection refused')
        self.assertEqual(top['count'], 2)
        self.assertEqual(top['pods'], ['a', 'b'])
        self.assertEqual(top['severity'], 'warning')
        self.assertEqual(report['hotspots'][0]['pod'], 'a')

    def test_critical_findings_sort_first(self):
        lines = [self.line('WARN', 'slow start'), self.line('FATAL', 'panic: nil pointer')]
        report = app.analyze_logs(lines, [], 'downstream', 'runai', 60)
        self.assertEqual(report['findings'][0]['severity'], 'critical')

    def test_empty_input(self):
        report = app.analyze_logs([], [], 'upstream', 'all namespaces', 60)
        self.assertEqual(report['findings'], [])
        self.assertEqual(report['hotspots'], [])


class AiReview(unittest.TestCase):
    def test_disabled_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            agent = app.LogAgent()
        self.assertFalse(agent.enabled)

    def test_insights_without_key_return_rule_findings_only(self):
        fake_loki = mock.Mock()
        fake_loki.query.return_value = {
            'lines': [{'time': '2026-12-02T10:00:00Z', 'namespace': 'runai', 'pod': 'p', 'level': 'ERROR',
                       'message': 'out of memory'}],
            'pods': [{'namespace': 'runai', 'pod': 'p', 'lines': 1, 'errors': 1}],
            'cluster': 'downstream', 'windowMinutes': 60}
        with mock.patch.dict(os.environ, {}, clear=True):
            insights = app.LogInsights(fake_loki, app.LogAgent())
            report = insights.report('downstream', 'downstream', 'runai', '', False, 100)
        self.assertEqual(report['ai'], {'enabled': False})
        self.assertEqual(report['findings'][0]['title'], 'Out of memory')
        self.assertEqual(report['findings'][0]['severity'], 'critical')

    def test_review_failure_keeps_rule_findings(self):
        fake_loki = mock.Mock()
        fake_loki.query.return_value = {'lines': [], 'pods': [], 'cluster': 'local', 'windowMinutes': 60}
        agent = app.LogAgent()
        agent.key = 'test-key'
        with mock.patch.object(agent, 'review', side_effect=OSError('offline')):
            report = app.LogInsights(fake_loki, agent).report('upstream', 'local', None, '', False, 100)
        self.assertTrue(report['ai']['enabled'])
        self.assertIn('AI review failed', report['ai']['error'])
        self.assertEqual(report['namespace'], 'all namespaces')

    def test_redaction_removes_emails_ips_and_tokens(self):
        text = app.redact('user bob@example.com from 10.1.2.3 token=abc123 Bearer xyz')
        self.assertNotIn('bob@example.com', text)
        self.assertNotIn('10.1.2.3', text)
        self.assertNotIn('abc123', text)
        self.assertNotIn('xyz', text)


if __name__ == '__main__':
    unittest.main()
