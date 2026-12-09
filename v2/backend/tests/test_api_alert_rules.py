"""Tests for the alert rule writer. A fake kubectl runner stands in for the cluster.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.alert_rules import (MANAGED_LABEL, MANAGED_VALUE, MAX_RULES, RuleError, RuleWriter,  # noqa: E402
                             add_health, build_object, object_name, validate)

GOOD = dict(alert='DeploymentDown', expr='kube_deployment_status_replicas_available{deployment="x"} == 0',
            for_='2m', severity='critical', summary='Deployment x has no available replicas')


def managed_item(alert, labelled=True):
    labels = {'release': 'kube-prometheus-stack'}
    if labelled:
        labels[MANAGED_LABEL] = MANAGED_VALUE
    return {'metadata': {'name': object_name(alert), 'labels': labels},
            'spec': {'groups': [{'name': 'g', 'rules': [{'alert': alert, 'expr': 'up == 0'}]}]}}


class Fake:
    """Records kubectl calls and answers from a small table."""

    def __init__(self, items=(), get_item=None, create_ok=True, delete_ok=True):
        self.items = list(items)
        self.get_item = get_item
        self.create_ok = create_ok
        self.delete_ok = delete_ok
        self.calls = []

    def __call__(self, args, stdin=None):
        self.calls.append((args, stdin))
        if args[:1] == ['get'] and 'prometheusrules' in args and '-l' in args:
            return 0, json.dumps({'items': self.items}), ''
        if args[:1] == ['get'] and 'prometheusrule' in args:
            if self.get_item is None:
                return 1, '', 'not found'
            return 0, json.dumps(self.get_item), ''
        if args[:1] == ['create']:
            return (0 if self.create_ok else 1), '', ''
        if args[:1] == ['delete']:
            return (0 if self.delete_ok else 1), '', ''
        return 1, '', 'unexpected'


class Validation(unittest.TestCase):
    def test_good_rule_is_accepted(self):
        self.assertEqual(validate(**GOOD)['for'], '2m')

    def test_bad_alert_name(self):
        with self.assertRaises(RuleError):
            validate(**dict(GOOD, alert='bad name; drop'))

    def test_expression_brackets_must_balance(self):
        with self.assertRaises(RuleError):
            validate(**dict(GOOD, expr='sum(up == 0'))

    def test_expression_is_one_line_and_limited(self):
        with self.assertRaises(RuleError):
            validate(**dict(GOOD, expr='up\n== 0'))
        with self.assertRaises(RuleError):
            validate(**dict(GOOD, expr='up == 0 ' + 'a' * 600))

    def test_duration_format_and_maximum(self):
        for bad in ('2', 'two minutes', '90d', '25h'):
            with self.assertRaises(RuleError, msg=bad):
                validate(**dict(GOOD, for_=bad))

    def test_severity_is_a_fixed_list(self):
        with self.assertRaises(RuleError):
            validate(**dict(GOOD, severity='page-everyone'))


class Objects(unittest.TestCase):
    def test_object_name_is_a_lowercase_dns_label(self):
        self.assertEqual(object_name('DeploymentDown'), 'dash-deploymentdown')
        self.assertEqual(object_name('Node_Not_Ready'), 'dash-node-not-ready')

    def test_built_object_carries_release_and_managed_labels(self):
        obj = build_object(validate(**GOOD))
        self.assertEqual(obj['metadata']['labels']['release'], 'kube-prometheus-stack')
        self.assertEqual(obj['metadata']['labels'][MANAGED_LABEL], MANAGED_VALUE)
        self.assertEqual(obj['metadata']['namespace'], 'monitoring')
        rule = obj['spec']['groups'][0]['rules'][0]
        self.assertEqual(rule['alert'], 'DeploymentDown')
        self.assertEqual(rule['labels'], {'severity': 'critical', 'origin': 'runai-dashboard'})


class Writer(unittest.TestCase):
    def test_create_sends_the_object_to_kubectl(self):
        fake = Fake()
        RuleWriter('kubectl', 'downstream', run=fake).create(**GOOD)
        args, stdin = fake.calls[-1]
        self.assertEqual(args[:2], ['create', '-f'])
        self.assertEqual(json.loads(stdin)['kind'], 'PrometheusRule')

    def test_duplicate_alert_name_is_refused(self):
        fake = Fake(items=[managed_item('DeploymentDown')])
        with self.assertRaises(RuleError):
            RuleWriter('kubectl', 'downstream', run=fake).create(**GOOD)

    def test_cap_on_managed_rules(self):
        fake = Fake(items=[managed_item('Alert%d' % i) for i in range(MAX_RULES)])
        with self.assertRaises(RuleError):
            RuleWriter('kubectl', 'downstream', run=fake).create(**GOOD)

    def test_delete_refuses_rules_the_dashboard_did_not_create(self):
        fake = Fake(get_item=managed_item('DeploymentDown', labelled=False))
        with self.assertRaises(RuleError):
            RuleWriter('kubectl', 'downstream', run=fake).delete('DeploymentDown')
        self.assertFalse(any(args[:1] == ['delete'] for args, _ in fake.calls))

    def test_delete_removes_a_managed_rule(self):
        fake = Fake(get_item=managed_item('DeploymentDown'))
        RuleWriter('kubectl', 'downstream', run=fake).delete('DeploymentDown')
        self.assertTrue(any(args[:1] == ['delete'] for args, _ in fake.calls))

    def test_kubectl_errors_do_not_leak_stderr(self):
        def failing(args, stdin=None):
            return 1, '', '/home/secret/kubeconfig: certificate error'
        with self.assertRaises(RuleError) as ctx:
            RuleWriter('kubectl', 'downstream', run=failing).list()
        self.assertNotIn('kubeconfig', str(ctx.exception))

    def test_list_returns_one_row_per_alert(self):
        fake = Fake(items=[managed_item('DeploymentDown')])
        rows = RuleWriter('kubectl', 'downstream', run=fake).list()
        self.assertEqual([r['alert'] for r in rows], ['DeploymentDown'])


class Health(unittest.TestCase):
    def test_state_is_taken_from_prometheus_rules(self):
        rows = [{'alert': 'DeploymentDown', 'expr': 'x', 'for': '2m', 'severity': 'critical',
                 'summary': '', 'object': 'dash-deploymentdown'}]
        prom = {'groups': [{'rules': [{'type': 'alerting', 'name': 'DeploymentDown', 'state': 'pending',
                                       'health': 'ok', 'lastError': ''}]}]}
        self.assertEqual(add_health(rows, prom)[0]['state'], 'pending')

    def test_rule_not_yet_loaded_is_marked_so(self):
        rows = [{'alert': 'Missing', 'expr': 'x', 'for': '2m', 'severity': 'info', 'summary': '', 'object': 'o'}]
        self.assertEqual(add_health(rows, {})[0]['state'], 'not loaded')


if __name__ == '__main__':
    unittest.main()
