"""Tests for the node network report. A fake query function stands in for Prometheus.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.network import build_network  # noqa: E402

NODES = [{'metric': {'instance': '176.57.189.45:9100', 'nodename': 'vmi3565261'}, 'value': [0, '1']},
         {'metric': {'instance': '173.249.48.125:9100', 'nodename': 'vmi3577894'}, 'value': [0, '1']}]


def sample(metric, value):
    return {'metric': metric, 'value': [0, str(value)]}


def fake(table, fail=()):
    """table maps the start of a PromQL expression to its samples. Expressions in `fail` raise."""
    def query(expr):
        for prefix in fail:
            if expr.startswith(prefix):
                raise OSError('prometheus down')
        for prefix, rows in table.items():
            if expr.startswith(prefix):
                return rows
        return []
    return query


class NodeNetwork(unittest.TestCase):
    def test_nic_state_throughput_and_speed(self):
        table = {
            'node_uname_info': NODES,
            'node_network_up': [sample({'instance': '176.57.189.45:9100', 'device': 'eth0'}, 1)],
            'node_network_carrier': [sample({'instance': '176.57.189.45:9100', 'device': 'eth0'}, 1)],
            # Virtual NICs report -1; the report must show "unknown", not a negative speed.
            'node_network_speed_bytes': [sample({'instance': '176.57.189.45:9100', 'device': 'eth0'}, -125000)],
            'sum by (instance, device) (rate(node_network_receive_bytes_total': [
                # PromQL already multiplies by 8, so the sample is bits per second.
                sample({'instance': '176.57.189.45:9100', 'device': 'eth0'}, 100_000_000)],
            'sum by (instance, device) (rate(node_network_transmit_bytes_total': [
                sample({'instance': '176.57.189.45:9100', 'device': 'eth0'}, 10_000_000)],
        }
        report = build_network(fake(table), now=0)
        nic = report['nics'][0]
        self.assertEqual(nic['node'], 'vmi3565261')
        self.assertEqual(nic['device'], 'eth0')
        self.assertTrue(nic['up'])
        self.assertTrue(nic['carrier'])
        self.assertIsNone(nic['speedMbps'])
        self.assertEqual(nic['rxMbps'], 100.0)   # 12.5 MB/s = 100 Mbit/s
        self.assertEqual(nic['txMbps'], 10.0)
        self.assertEqual(report['errors'], {})

    def test_speed_is_reported_when_known(self):
        table = {
            'node_network_speed_bytes': [sample({'instance': '10.0.0.1:9100', 'device': 'eth1'}, 1250000000)],
        }
        nic = build_network(fake(table), now=0)['nics'][0]
        self.assertEqual(nic['speedMbps'], 10000)

    def test_no_bonds_is_an_empty_list_not_an_error(self):
        report = build_network(fake({'node_uname_info': NODES}), now=0)
        self.assertEqual(report['bonds'], [])
        self.assertEqual(report['errors'], {})

    def test_bond_slaves_and_active_are_joined(self):
        table = {
            'node_bonding_slaves': [sample({'instance': '10.0.0.1:9100', 'master': 'bond0'}, 2)],
            'node_bonding_active': [sample({'instance': '10.0.0.1:9100', 'master': 'bond0'}, 1)],
        }
        bond = build_network(fake(table), now=0)['bonds'][0]
        self.assertEqual(bond, {'node': '10.0.0.1', 'bond': 'bond0', 'slaves': 2, 'activeSlaves': 1})

    def test_latency_rows_come_from_probes(self):
        table = {
            'probe_success': [sample({'job': 'node-latency', 'node': 'vmi3577894',
                                      'instance': '173.249.48.125'}, 1)],
            'probe_icmp_duration_seconds': [sample({'job': 'node-latency', 'node': 'vmi3577894',
                                                    'instance': '173.249.48.125', 'phase': 'rtt'}, 0.0019652)],
        }
        row = build_network(fake(table), now=0)['latency'][0]
        self.assertEqual(row, {'node': 'vmi3577894', 'target': '173.249.48.125',
                               'reachable': True, 'rttMs': 1.97})

    def test_one_failed_query_keeps_the_other_sections(self):
        table = {
            'node_uname_info': NODES,
            'node_network_up': [sample({'instance': '173.249.48.125:9100', 'device': 'eth0'}, 1)],
        }
        report = build_network(fake(table, fail=('probe_success', 'probe_icmp_duration_seconds')), now=0)
        self.assertEqual(report['nics'][0]['node'], 'vmi3577894')
        self.assertIn('latency', report['errors'])
        self.assertNotIn('nic-state', report['errors'])

    def test_queries_only_physical_nics(self):
        seen = []

        def query(expr):
            seen.append(expr)
            return []
        build_network(query, now=0)
        nic_queries = [e for e in seen if 'node_network_' in e]
        self.assertTrue(nic_queries)
        for expr in nic_queries:
            self.assertIn('device=~"(en|eth|eno|ens|enp|bond|team).*"', expr)


if __name__ == '__main__':
    unittest.main()
