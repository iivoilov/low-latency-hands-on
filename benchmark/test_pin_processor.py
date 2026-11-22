"""Check launch ordering and per-thread affinity using a fabricated two-thread child."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from pin_processor import snapshot, steady_cpu_usage


LAUNCHER = Path(__file__).with_name('pin_processor.py')
CHILD = """
import threading,time
done=threading.Event()
worker=threading.Thread(target=done.wait)
worker.start()
print('READY port=12345',flush=True)
time.sleep(0.8)
done.set()
worker.join()
print('finished',flush=True)
"""


class LauncherTests(unittest.TestCase):
    def launch(self, *flags):
        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / 'affinity.json'
            process = subprocess.Popen([sys.executable, str(LAUNCHER), '--metadata', str(metadata),
                                        *map(str, flags), '--', sys.executable, '-u', '-c', CHILD],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(process.stdout.readline(), 'READY port=12345\n')
                initial = json.loads(metadata.read_text())  # Must exist before READY is forwarded.
                stdout, stderr = process.communicate(timeout=4)
                self.assertEqual(process.returncode, 0, stderr)
                self.assertIn('finished', stdout)
                return initial, json.loads(metadata.read_text())
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_pins_distinct_roles_before_forwarding_ready(self):
        cpus = sorted(os.sched_getaffinity(0))
        rx, l2 = cpus[0], cpus[-1]
        initial, final = self.launch('--rx-cpu', rx, '--l2-cpu', l2)
        self.assertNotEqual(initial['roles']['rx']['tid'], initial['roles']['l2']['tid'])
        for role, cpu in [('rx', rx), ('l2', l2)]:
            self.assertEqual(initial['roles'][role]['initial']['allowed_cpus'], [cpu])
            self.assertEqual(final['roles'][role]['last']['allowed_cpus'], [cpu])
            self.assertGreater(final['roles'][role]['observations'], 0)

    def test_observer_pinning_preserves_child_default_mask(self):
        allowed = sorted(os.sched_getaffinity(0))
        initial, final = self.launch('--observer-cpu', allowed[-1])
        for role in ('rx', 'l2'):
            self.assertEqual(initial['roles'][role]['initial']['allowed_cpus'], allowed)
            self.assertEqual(final['roles'][role]['last']['allowed_cpus'], allowed)

    def test_rejects_cpu_outside_inherited_mask(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(LAUNCHER), '--metadata', directory + '/affinity.json',
                                     '--rx-cpu', str(max(os.sched_getaffinity(0)) + 1),
                                     '--', sys.executable, '-c', 'raise Exception("must not launch")'],
                                    capture_output=True, text=True, timeout=3)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('outside the inherited allowed set', result.stderr)
            self.assertNotIn('must not launch', result.stderr)

    def test_startup_cpu_controls_initial_allocation_mask(self):
        cpu = min(os.sched_getaffinity(0))
        initial, final = self.launch('--startup-cpu', cpu)
        for role in ('rx', 'l2'):
            self.assertEqual(initial['roles'][role]['initial']['allowed_cpus'], [cpu])
        self.assertEqual(final['startup_cpu'], cpu)

    def test_rejects_unexpected_thread_count(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(LAUNCHER), '--metadata', directory + '/affinity.json',
                                     '--', sys.executable, '-u', '-c',
                                     "import time; print('READY port=12345',flush=True); time.sleep(5)"],
                                    capture_output=True, text=True, timeout=4)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('READY port=', result.stdout)
            self.assertIn('exactly one RX worker', result.stderr)

    def test_cpu_accounting_uses_reported_receive_bounds(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'processor.json'
            metadata = Path(directory) / 'affinity.json'
            code = CHILD.replace('time.sleep(0.8)',
                'first=time.monotonic_ns(); time.sleep(0.8); last=time.monotonic_ns(); '
                f'__import__("pathlib").Path({str(report)!r}).write_text('
                '__import__("json").dumps({"first_rx_monotonic_ns":first,"last_rx_monotonic_ns":last}))')
            p = subprocess.run([sys.executable, str(LAUNCHER), '--metadata', str(metadata),
                                '--cpu-report', str(report), '--', sys.executable, '-u', '-c', code],
                               capture_output=True, text=True, timeout=4)
            self.assertEqual(p.returncode, 0, p.stderr)
            bounds = json.loads(report.read_text())
            cpu = json.loads(metadata.read_text())['cpu_accounting']
            self.assertFalse(cpu['error'])
            for role in ['rx', 'l2']:
                usage = cpu['roles'][role]
                self.assertGreaterEqual(usage['samples'], 2)
                self.assertGreaterEqual(usage['start_monotonic_ns'], bounds['first_rx_monotonic_ns'])
                self.assertLessEqual(usage['end_monotonic_ns'], bounds['last_rx_monotonic_ns'])


class SteadyCpuTests(unittest.TestCase):
    def test_busy_leader_and_sleeping_worker_have_distinct_cpu_counters(self):
        code = '''import os,threading,time,json
done=threading.Event(); worker=threading.Thread(target=done.wait); worker.start()
print(json.dumps({'leader':os.getpid(),'worker':worker.native_id}),flush=True)
until=time.monotonic()+1
while time.monotonic()<until: pass
done.set(); worker.join()
'''
        child = subprocess.Popen([sys.executable, '-u', '-c', code], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        try:
            tids = json.loads(child.stdout.readline())
            time.sleep(.3)
            leader = snapshot(tids['leader'], tids['leader'])
            worker = snapshot(tids['worker'], tids['leader'])
            self.assertGreater(leader['user_cpu_ticks'], worker['user_cpu_ticks'])
            child.communicate(timeout=3)
            self.assertEqual(child.returncode, 0)
        finally:
            if child.poll() is None:
                child.kill(); child.communicate()

    def test_uses_only_samples_within_rx_interval(self):
        samples = [{'sample_monotonic_ns': ns, 'user_cpu_ticks': ticks, 'system_cpu_ticks': 0}
                   for ns, ticks in [(0, 0), (1_000_000_000, 500),
                                     (2_000_000_000, 600), (3_000_000_000, 1000)]]
        usage = steady_cpu_usage(samples, 1_000_000_000, 2_000_000_000, 100)
        self.assertEqual(usage['cpu_percent'], 100)
        self.assertEqual(usage['wall_ns'], 1_000_000_000)
        self.assertEqual(usage['samples'], 2)

    def test_short_or_missing_traffic_is_not_reported_as_zero_cpu(self):
        self.assertIsNone(steady_cpu_usage([], 0, 0, 100))
        self.assertIsNone(steady_cpu_usage([{'sample_monotonic_ns': 10}], 0, 20, 100))


if __name__ == '__main__':
    unittest.main()
