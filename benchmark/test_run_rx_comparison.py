import unittest
import json
from pathlib import Path
import tempfile

from run_rx_comparison import cpu_percent, make_plan, restoration_verified, write_json_atomic


class ComparisonProtocolTests(unittest.TestCase):
    def test_every_round_contains_each_path_and_workload_once(self):
        variants = [{'name': name} for name in ['os', 'af-xdp', 'dpdk']]
        profiles = [{'name': name} for name in ['S1', 'S2']]
        plan = make_plan(variants, profiles, 3, 44)
        self.assertEqual(plan, make_plan(variants, profiles, 3, 44))
        self.assertNotEqual(plan, make_plan(variants, profiles, 3, 45))
        self.assertEqual(len({r['name'] for r in plan}), 18)
        expected = {(v['name'], p['name']) for v in variants for p in profiles}
        for repetition in range(1, 4):
            self.assertEqual({(r['variant']['name'], r['profile']['name'])
                              for r in plan if r['round'] == repetition}, expected)

    def test_output_names_cannot_escape_trial_directory(self):
        with self.assertRaises(ValueError):
            make_plan([{'name': '../os'}], [{'name': 'S1'}], 1, 44)

    def test_cpu_uses_microseconds_over_nanoseconds_and_one_core(self):
        report = {'measurement_wall_ns': 2_000_000_000,
                  'rx_user_us': 1_900_000, 'rx_system_us': 100_000,
                  'process_user_us': 2_000_000, 'process_system_us': 200_000}
        self.assertEqual(cpu_percent(report, 'rx'), 100)
        self.assertEqual(cpu_percent(report, 'process'), 110)
        self.assertIsNone(cpu_percent({'measurement_wall_ns': 0}, 'rx'))

    def test_failed_index_serialization_preserves_last_complete_index(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'context.json'
            write_json_atomic(path, {'completed': 1})
            with self.assertRaises(TypeError):
                write_json_atomic(path, {'completed': object()})
            self.assertEqual(json.loads(path.read_text()), {'completed': 1})
            self.assertFalse(path.with_name('context.json.tmp').exists())
            write_json_atomic(path, {'completed': 2})
            self.assertEqual(json.loads(path.read_text()), {'completed': 2})

    def test_loss_can_continue_only_with_an_explicit_successful_restore_audit(self):
        record = {'valid': False, 'session': {'restored': {'driver': True, 'network': True},
                                             'restore_errors': []}}
        self.assertTrue(restoration_verified(record))
        record['session']['restored']['network'] = False
        self.assertFalse(restoration_verified(record))
        self.assertFalse(restoration_verified({'session': {'restored': {'driver': True}}}))
        self.assertFalse(restoration_verified({}))


if __name__ == '__main__':
    unittest.main()
