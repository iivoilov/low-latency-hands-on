import unittest

from sender_timing import pin_sender, qualify_sender


class SenderTimingTests(unittest.TestCase):
    def test_report_only_records_slow_late_sender_without_rejection(self):
        workload = {'packets': 100, 'duration_ns': 1_000_000_000, 'finite_average_mbps': 100}
        report = qualify_sender(
            'sent_packets=100 actual_mbps=90 elapsed_seconds=1.111111 '
            'schedule_slip_ns=111111000 max_lateness_ns=4000000', workload)
        self.assertTrue(report['qualified'])
        self.assertEqual(report['checks'], {'packet_count': True})
        self.assertAlmostEqual(report['relative_rate_error'], .1)
        self.assertEqual(report['schedule_slip_ns'], 111111000)
        self.assertEqual(report['max_lateness_ns'], 4000000)
        self.assertFalse(qualify_sender('sent_packets=99', workload)['qualified'])

    def test_complete_packets_do_not_qualify_an_underdriven_or_late_sender(self):
        workload = {'packets': 100, 'duration_ns': 1_000_000_000, 'finite_average_mbps': 92}
        limits = {'max_rate_error_fraction': .005, 'max_schedule_slip_fraction': .005,
                  'max_lateness_ns': 100_000}
        good = 'sent_packets=100 actual_mbps=91.9 schedule_slip_ns=1000000 max_lateness_ns=50000'
        self.assertTrue(qualify_sender(good, workload, limits)['qualified'])
        for bad in [good.replace('91.9', '85'), good.replace('slip_ns=1000000', 'slip_ns=6000000'),
                    good.replace('lateness_ns=50000', 'lateness_ns=100001'),
                    good.replace('packets=100', 'packets=99'), 'sent_packets=100']:
            with self.subTest(bad=bad):
                self.assertFalse(qualify_sender(bad, workload, limits)['qualified'])

    def test_pinning_is_explicit_and_invalid_limits_are_rejected(self):
        self.assertEqual(pin_sender(['play', 'feed'], None), ['play', 'feed'])
        self.assertEqual(pin_sender(['play', 'feed'], 8), ['taskset', '--cpu-list', '8', 'play', 'feed'])
        for cpu in [-1, True, 2.5]:
            with self.assertRaises(ValueError):
                pin_sender(['play'], cpu)
        for limit in [-.1, float('nan'), float('inf')]:
            with self.assertRaises(ValueError):
                qualify_sender('', {'packets': 1, 'duration_ns': 1, 'finite_average_mbps': 1},
                               {'max_rate_error_fraction': limit})

    def test_calibrated_schedule_is_qualified_against_the_nominal_target(self):
        common = {'packets': 100, 'payload_bytes': 1000, 'updates': 800,
                  'replay_time_scale': {'ordered_frames_sha256': 'same-frames'}}
        scheduled = {**common, 'duration_ns': 995_000_000, 'finite_average_mbps': 100.5}
        target = {**common, 'duration_ns': 1_000_000_000, 'finite_average_mbps': 100}
        limits = {'max_rate_error_fraction': .005, 'max_schedule_slip_fraction': .005}
        text = 'sent_packets=100 actual_mbps=99.75 elapsed_seconds=1.0025 schedule_slip_ns=7500000 max_lateness_ns=200000'
        report = qualify_sender(text, scheduled, limits, target=target)
        self.assertTrue(report['qualified'])
        self.assertAlmostEqual(report['schedule_slip_fraction'], .0025)
        self.assertGreater(report['reported_schedule_slip_fraction'], .005)
        self.assertFalse(qualify_sender(text.replace('1.0025', '1.006'), scheduled, limits, target=target)['qualified'])
        self.assertFalse(qualify_sender(text.replace(' elapsed_seconds=1.0025', ''), scheduled, limits, target=target)['qualified'])

    def test_reference_cannot_mask_a_different_packet_population(self):
        common = {'packets': 100, 'payload_bytes': 1000, 'updates': 800,
                  'duration_ns': 1_000_000_000, 'finite_average_mbps': 100,
                  'replay_time_scale': {'ordered_frames_sha256': 'same-frames'}}
        for changed in [{'packets': 101}, {'payload_bytes': 1001}, {'updates': 801},
                        {'replay_time_scale': {'ordered_frames_sha256': 'different'}}]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                qualify_sender('', common, target={**common, **changed})
