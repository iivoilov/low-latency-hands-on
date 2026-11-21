import copy
import json
import unittest

from summarize_rx_comparison import export_trial, summarize


class ReviewedExportTests(unittest.TestCase):
    def trial(self):
        return {'name': 'r01-os-S1', 'round': 1, 'variant': {'name': 'os', 'path': 'os'},
                'profile': {'name': 'S1', 'pcap': '/private/workload.pcap'},
                'pcap_sha256': 'abc', 'workload': {'packets': 10}, 'valid': True,
                'receiver_stdout': 'private-address', 'receiver_command': ['/private/binary'],
                'receive': {'packets': 10, 'sequence_errors': 0, 'rx_dropped': 0},
                'analysis': {'hardware_to_user_ns': {'p50_ns': 1000, 'p99_ns': 2000, 'p99_9_ns': 3000},
                             'hardware_mapping': {'read_half_width_ns': {'max_ns': 500}}},
                'rx_cpu_percent': 1, 'process_cpu_percent': 2,
                'sender_stdout': 'actual_mbps=9.2 schedule_slip_ns=500 max_lateness_ns=100',
                'session': {'restored': {'driver': True}, 'restore_errors': [],
                            'before_capture': {'device': {'-S': {'stdout': 'rx_errors: 2\nrx_packets: 5\n'}}},
                            'after_capture': {'device': {'-S': {'stdout': 'rx_errors: 3\nrx_packets: 15\n'}}}}}

    def test_export_retains_physical_errors_without_copying_private_context(self):
        output = export_trial(self.trial())
        self.assertEqual(output['nic_error_deltas'], {'rx_errors': 1})
        self.assertEqual(output['receive_drop_counters'], {'rx_dropped': 0})
        self.assertEqual(output['p99_9_us'], 3)
        self.assertEqual(output['max_clock_read_half_width_us'], .5)
        self.assertEqual(output['packet_count_shortfall'], 0)
        self.assertEqual(output['actual_mbps'], 9.2)
        self.assertNotIn('private', json.dumps(output))
        self.assertTrue(output['restore_verified'])

    def test_failed_attempt_counts_remain_visible_and_do_not_supply_percentiles(self):
        one = self.trial()
        two = copy.deepcopy(one)
        two['valid'] = False
        two['receive']['packets'] = 8
        two['analysis']['hardware_to_user_ns']['p50_ns'] = 1_000_000
        exported = [export_trial(one), export_trial(two)]
        summary = summarize(exported)[0]
        self.assertEqual(summary['attempts'], 2)
        self.assertEqual(summary['qualified'], 1)
        self.assertEqual(summary['p50_us'], 1)
        self.assertEqual(exported[1]['packet_count_shortfall'], 2)


if __name__ == '__main__':
    unittest.main()
