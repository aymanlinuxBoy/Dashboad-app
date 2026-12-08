"""Tests for the disk health report. A fake query function stands in for Prometheus.

Run from the backend directory:  .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.disk_health import build_disk_health  # noqa: E402

NAMES = [{'metric': {'instance': '176.57.189.45:9100', 'nodename': 'vmi3565261'}, 'value': [0, '1']}]
INST = {'instance': '176.57.189.45:9100'}


def sample(metric, value):
    return {'metric': metric, 'value': [0, str(value)]}


def fake(table, fail=()):
    def query(expr):
        for prefix in fail:
            if expr.startswith(prefix):
                raise OSError('prometheus down')
        for prefix, rows in table.items():
            if expr.startswith(prefix):
                return rows
        return []
    return query


class DiskHealth(unittest.TestCase):
    def test_space_and_inodes_per_mount(self):
        m = dict(INST, mountpoint='/', fstype='ext4', device='sda1')
        table = {
            'node_uname_info': NAMES,
            'node_filesystem_size_bytes': [sample(m, 100 * 2**30)],
            'node_filesystem_avail_bytes': [sample(m, 25 * 2**30)],
            'node_filesystem_files{': [sample(m, 1000)],
            'node_filesystem_files_free{': [sample(m, 400)],
        }
        row = build_disk_health(fake(table), now=0)['filesystems'][0]
        self.assertEqual(row['node'], 'vmi3565261')
        self.assertEqual(row['mount'], '/')
        self.assertEqual(row['sizeGiB'], 100.0)
        self.assertEqual(row['freeGiB'], 25.0)
        self.assertEqual(row['usedPct'], 75.0)
        self.assertEqual(row['inodesUsedPct'], 60.0)

    def test_latency_is_time_per_operation_in_milliseconds(self):
        d = {'instance': '176.57.189.45:9100', 'device': 'sda'}
        table = {
            'node_uname_info': NAMES,
            'sum by (instance, device) (rate(node_disk_read_time_seconds_total': [sample(d, 0.02)],
            'sum by (instance, device) (rate(node_disk_reads_completed_total': [sample(d, 100)],
            'sum by (instance, device) (rate(node_disk_write_time_seconds_total': [sample(d, 0.5)],
            'sum by (instance, device) (rate(node_disk_writes_completed_total': [sample(d, 250)],
        }
        row = build_disk_health(fake(table), now=0)['devices'][0]
        self.assertEqual(row['readLatencyMs'], 0.2)
        self.assertEqual(row['writeLatencyMs'], 2.0)

    def test_idle_device_has_no_latency_instead_of_a_division_error(self):
        d = {'instance': '176.57.189.45:9100', 'device': 'sdb'}
        table = {
            'sum by (instance, device) (rate(node_disk_read_time_seconds_total': [sample(d, 0)],
            'sum by (instance, device) (rate(node_disk_reads_completed_total': [sample(d, 0)],
        }
        row = build_disk_health(fake(table), now=0)['devices'][0]
        self.assertIsNone(row['readLatencyMs'])
        self.assertIsNone(row['writeLatencyMs'])

    def test_queue_depth_and_in_flight_io(self):
        d = {'instance': '176.57.189.45:9100', 'device': 'sda'}
        table = {
            'sum by (instance, device) (rate(node_disk_io_time_weighted_seconds_total': [sample(d, 2.5)],
            'sum by (instance, device) (node_disk_io_now': [sample(d, 3)],
        }
        row = build_disk_health(fake(table), now=0)['devices'][0]
        self.assertEqual(row['queueDepth'], 2.5)
        self.assertEqual(row['ioInFlight'], 3.0)

    def test_iowait_per_node(self):
        table = {
            'node_uname_info': NAMES,
            'avg by (instance)': [sample(INST, 1.25)],
        }
        self.assertEqual(build_disk_health(fake(table), now=0)['cpuIowait'],
                         [{'node': 'vmi3565261', 'iowaitPct': 1.2}])

    def test_volume_managers_are_reported_as_unavailable(self):
        report = build_disk_health(fake({}), now=0)
        self.assertEqual(len(report['unavailable']), 1)
        self.assertIn('LVM', report['unavailable'][0]['name'])

    def test_failed_query_keeps_other_sections(self):
        table = {'node_uname_info': NAMES, 'node_filesystem_size_bytes': [
            sample(dict(INST, mountpoint='/', fstype='ext4'), 2**30)]}
        report = build_disk_health(fake(table, fail=('node_disk_read_time',)), now=0)
        self.assertEqual(len(report['filesystems']), 1)
        self.assertNotIn('filesystem-space', report['errors'])

    def test_only_real_disks_and_filesystems_are_queried(self):
        seen = []

        def query(expr):
            seen.append(expr)
            return []
        build_disk_health(query, now=0)
        disk_queries = [e for e in seen if 'node_disk_' in e or 'node_filesystem_' in e]
        self.assertTrue(disk_queries)
        for expr in disk_queries:
            self.assertTrue('fstype=~' in expr or 'device=~' in expr or 'node_disk_io_now' in expr, expr)


if __name__ == '__main__':
    unittest.main()
