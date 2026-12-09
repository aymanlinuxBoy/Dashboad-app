"""Tests for node alert rules built from plain choices. No cluster needed.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.alert_rules import RuleError  # noqa: E402
from api.node_alerts import build, parse_phrase  # noqa: E402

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


class PhraseParser(unittest.TestCase):
    def test_cpu_sentence(self):
        self.assertEqual(parse_phrase('alert me when CPU above 70% for 5m critical'),
                         {'metric': 'cpu', 'operator': '>', 'threshold': 70, 'for': '5m', 'severity': 'critical'})

    def test_memory_below_with_words(self):
        r = parse_phrase('tell me if memory is below 20 percent for 10 minutes')
        self.assertEqual((r['metric'], r['operator'], r['threshold'], r['for']), ('memory', '<', 20, '10m'))
        self.assertIsNone(r['severity'])

    def test_more_than_and_hours(self):
        r = parse_phrase('cpu more than 85 for 1 hour')
        self.assertEqual((r['operator'], r['threshold'], r['for']), ('>', 85, '1h'))

    def test_seconds_and_severity_word_last(self):
        r = parse_phrase('memory above 50 for 30 seconds warning')
        self.assertEqual((r['for'], r['severity']), ('30s', 'warning'))

    def test_not_ready_needs_no_threshold(self):
        r = parse_phrase('notify when the node is not ready for 2m, critical')
        self.assertEqual((r['metric'], r['threshold'], r['for'], r['severity']), ('ready', None, '2m', 'critical'))

    def test_duration_is_not_read_as_threshold(self):
        with self.assertRaises(RuleError):
            parse_phrase('cpu above for 5m')
        r = parse_phrase('cpu above 60 for 5m')
        self.assertEqual((r['threshold'], r['for']), (60, '5m'))

    def test_missing_metric_is_an_error(self):
        with self.assertRaises(RuleError):
            parse_phrase('alert when disk is full')

    def test_missing_operator_is_an_error(self):
        with self.assertRaises(RuleError):
            parse_phrase('CPU is busy')

    def test_empty_or_long_text_is_refused(self):
        with self.assertRaises(RuleError):
            parse_phrase('   ')
        with self.assertRaises(RuleError):
            parse_phrase('cpu above 70 ' + 'x' * 300)


if __name__ == '__main__':
    unittest.main()
