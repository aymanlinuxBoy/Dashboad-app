"""Tests for node alert rules built from plain choices. No cluster needed.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.alert_rules import RuleError  # noqa: E402
from api.node_alerts import build  # noqa: E402

NAMES = {'vmi3565261': '176.57.189.45:9100', 'gpu-node-1': '10.0.0.5:9100'}


class NodeAlerts(unittest.TestCase):
    def test_cpu_rule_is_scoped_to_the_node_instance(self):
        f = build(NAMES, 'vmi3565261', 'cpu', '>', 70, '5m', 'critical')
        self.assertIn('instance="176.57.189.45:9100"', f['expr'])
        self.assertTrue(f['expr'].endswith('> 70'))
        self.assertEqual(f['alert'], 'NodeCpuAbove70_vmi3565261')
        self.assertEqual(f['for'], '5m')
        self.assertEqual(f['severity'], 'critical')

    def test_memory_rule_below_threshold(self):
        f = build(NAMES, 'vmi3565261', 'memory', '<', 20, '10m', 'warning')
        self.assertIn('node_memory_MemAvailable_bytes{instance="176.57.189.45:9100"}', f['expr'])
        self.assertTrue(f['expr'].endswith('< 20'))
        self.assertEqual(f['alert'], 'NodeMemoryBelow20_vmi3565261')

    def test_not_ready_ignores_operator_and_threshold(self):
        f = build(NAMES, 'gpu-node-1', 'ready', None, None, '2m', 'critical')
        self.assertEqual(f['expr'], 'kube_node_status_condition{node="gpu-node-1",condition="Ready",status="true"} == 0')
        self.assertEqual(f['alert'], 'NodeNotReady_gpu_node_1')

    def test_hyphenated_node_name_gives_a_valid_alert_name(self):
        f = build(NAMES, 'gpu-node-1', 'cpu', '>', 50, '5m', 'warning')
        self.assertEqual(f['alert'], 'NodeCpuAbove50_gpu_node_1')

    def test_unknown_node_is_refused(self):
        with self.assertRaises(RuleError):
            build(NAMES, 'no-such-node', 'cpu', '>', 70, '5m', 'critical')

    def test_threshold_must_be_a_whole_number_from_0_to_100(self):
        for bad in (-1, 101, 70.5, '70', True, None):
            with self.assertRaises(RuleError, msg=repr(bad)):
                build(NAMES, 'vmi3565261', 'cpu', '>', bad, '5m', 'critical')

    def test_operator_and_metric_are_fixed_lists(self):
        with self.assertRaises(RuleError):
            build(NAMES, 'vmi3565261', 'cpu', '>=', 70, '5m', 'critical')
        with self.assertRaises(RuleError):
            build(NAMES, 'vmi3565261', 'disk; drop', '>', 70, '5m', 'critical')

    def test_duration_and_severity_use_the_alert_rule_checks(self):
        with self.assertRaises(RuleError):
            build(NAMES, 'vmi3565261', 'cpu', '>', 70, 'soon', 'critical')
        with self.assertRaises(RuleError):
            build(NAMES, 'vmi3565261', 'cpu', '>', 70, '5m', 'page-everyone')


if __name__ == '__main__':
    unittest.main()
