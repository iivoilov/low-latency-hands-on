import unittest

from run_rx_comparison import cpu_percent, make_plan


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


if __name__ == '__main__':
    unittest.main()
