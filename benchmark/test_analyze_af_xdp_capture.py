import csv
from pathlib import Path
import tempfile
import unittest

from analyze_af_xdp_capture import analyze


class XdpStageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.prefix = Path(self.directory.name) / 'capture'
        self.packets = [{'hardware_phc_ns': 1200, 'user_monotonic_ns': 11280, 'sequence': 1},
                        {'hardware_phc_ns': 1500, 'user_monotonic_ns': 11610, 'sequence': 2}]
        self.markers = [{**self.packets[0], 'xdp_monotonic_ns': 11230, 'queue': 17, 'cpu': 24},
                        {**self.packets[1], 'xdp_monotonic_ns': 11600, 'queue': 17, 'cpu': 24}]
        self.clocks = [{'hardware_phc_ns': 1000, 'monotonic_before_ns': 10990, 'monotonic_after_ns': 11010},
                       {'hardware_phc_ns': 2000, 'monotonic_before_ns': 11990, 'monotonic_after_ns': 12010}]

    def write(self):
        for suffix, data in [('-packets.csv', self.packets), ('-xdp.csv', self.markers),
                             ('-clocks.csv', self.clocks)]:
            with Path(str(self.prefix) + suffix).open('w') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(data[0]))
                writer.writeheader()
                writer.writerows(data)

    def test_correlates_each_packet_before_computing_component_percentiles(self):
        self.write()
        result = analyze(self.prefix)
        self.assertEqual(result['nic_to_xdp_ns']['p50_ns'], 30)
        self.assertEqual(result['nic_to_xdp_ns']['p99_ns'], 100)
        self.assertEqual(result['xdp_to_user_ns']['p50_ns'], 10)
        self.assertEqual(result['xdp_to_user_ns']['p99_ns'], 50)
        self.assertEqual(result['xdp_cpus'], {'24': 2})
        self.assertEqual(result['rx_queues'], {'17': 2})

    def test_rejects_marker_from_different_packet_or_capture(self):
        for key in ('hardware_phc_ns', 'user_monotonic_ns', 'sequence'):
            with self.subTest(key=key):
                self.markers[0][key] += 1
                self.write()
                with self.assertRaisesRegex(ValueError, 'disagrees'):
                    analyze(self.prefix)
                self.markers[0][key] -= 1

    def test_rejects_marker_after_userspace_endpoint(self):
        self.markers[0]['xdp_monotonic_ns'] = self.markers[0]['user_monotonic_ns'] + 1
        self.write()
        with self.assertRaisesRegex(ValueError, 'after userspace'):
            analyze(self.prefix)

    def test_rejects_incomplete_marker_population(self):
        self.markers.pop()
        self.write()
        with self.assertRaisesRegex(ValueError, 'every captured packet'):
            analyze(self.prefix)

    def test_rejects_missing_hardware_timestamp(self):
        self.markers[0]['hardware_phc_ns'] = self.packets[0]['hardware_phc_ns'] = 0
        self.write()
        with self.assertRaisesRegex(ValueError, 'Missing timestamp'):
            analyze(self.prefix)


if __name__ == '__main__':
    unittest.main()
