import unittest

from headroom_plan import make_plan, processor_builds, workloads
from run_rx_comparison import make_plan as receive_plan


class HeadroomPlanTests(unittest.TestCase):
    def test_speed_keeps_work_fixed_and_compresses_the_entire_schedule(self):
        cases = workloads()
        self.assertEqual(len(cases), 8)
        for p in cases:
            factor = p['load_multiplier']
            self.assertEqual(p['updates'], 1_000_000)
            self.assertEqual(p['replay_speed'], factor)
            self.assertEqual(p['background_mbps'], 8 * factor)
            self.assertEqual(p['burst_mbps'], 20 * factor)
            burst, period = (10, 100) if p['profile'] == 'S1' else (25, 250)
            self.assertEqual((p['burst_ms'], p['burst_every_ms']),
                             (burst / factor, period / factor))
            self.assertEqual(p['events_per_packet'], 8)

    def test_factorial_separates_native_and_lto_for_every_compiler(self):
        builds = processor_builds()
        self.assertEqual(len(builds), 12)
        for family in ['gcc', 'clang', 'rust']:
            selected = [p for p in builds if p['compiler_family'] == family]
            self.assertEqual(len(selected), 4)
            self.assertEqual(sum(p['native_target'] for p in selected), 2)
            self.assertTrue(all(p['build_on_receiver'] for p in selected))
        rust = [p for p in builds if p['compiler_family'] == 'rust']
        self.assertEqual({p['environment']['CARGO_PROFILE_RELEASE_LTO'] for p in rust}, {'false', 'thin'})
        self.assertEqual({p['environment']['CARGO_PROFILE_RELEASE_CODEGEN_UNITS'] for p in rust}, {'16'})

    def test_each_repetition_has_every_build_load_profile_once(self):
        plan = make_plan()
        self.assertEqual(plan, make_plan())
        self.assertNotEqual(plan['processor_trials'], make_plan(seed=45)['processor_trials'])
        self.assertEqual(len(plan['processor_trials']), 288)
        self.assertEqual(len(plan['ingestion_trials']), 72)
        for key, per_round in [('processor_trials', 96), ('ingestion_trials', 24)]:
            self.assertEqual(len({t['name'] for t in plan[key]}), per_round * 3)
            for repetition in [1, 2, 3]:
                self.assertEqual(len({(t['variant'], t['workload']) for t in plan[key]
                                      if t['round'] == repetition}), per_round)

    def test_rejects_ambiguous_or_unrepresentable_loads(self):
        for multipliers in [[], [1, 1], [0], [2.5], [True], [101]]:
            with self.subTest(multipliers=multipliers), self.assertRaises(ValueError):
                workloads(multipliers)
        with self.assertRaises(ValueError):
            workloads(base_updates=100_000_001)
        with self.assertRaises(ValueError):
            make_plan(rounds=0)

    def test_receive_recipe_matches_the_independent_coordinator_order(self):
        plan = make_plan()
        actual = receive_plan(plan['ingestion_variants'], plan['workloads'],
                              plan['rounds'], plan['shuffle_seed'])
        self.assertEqual([r['name'] for r in actual],
                         [r['name'] for r in plan['ingestion_trials']])


if __name__ == '__main__':
    unittest.main()
