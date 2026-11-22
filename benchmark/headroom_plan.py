#!/usr/bin/env python3
"""Write a reproducible compiler/load experiment plan; never configure hosts."""
import argparse
import itertools
import json
from pathlib import Path
import random


def workloads(multipliers=(1, 2, 5, 10), base_updates=1_000_000):
    if not multipliers or len(set(multipliers)) != len(multipliers):
        raise ValueError('Load multipliers must be nonempty and unique')
    if any(type(m) is not int or not 1 <= m <= 100 for m in multipliers):
        raise ValueError('Replay speeds must be integers in 1..100')
    if type(base_updates) is not int or base_updates < 1:
        raise ValueError('Base update count must be positive')
    result = []
    for multiplier, (profile, burst_ms, period_ms) in itertools.product(
            multipliers, [('S1', 10, 100), ('S2', 25, 250)]):
        count = base_updates
        if count > 100_000_000:
            raise ValueError('Update count exceeds the existing generator limit')
        result.append({'name': f'{profile}-x{multiplier}', 'profile': profile,
                       'load_multiplier': multiplier, 'updates': count,
                       'replay_speed': multiplier,
                       'background_mbps': 8 * multiplier, 'burst_mbps': 20 * multiplier,
                       'cycle_average_mbps': 9.2 * multiplier,
                       'source_burst_ms': burst_ms, 'source_burst_every_ms': period_ms,
                       'burst_ms': burst_ms / multiplier,
                       'burst_every_ms': period_ms / multiplier,
                       'seed': 44, 'events_per_packet': 8, 'levels_per_side': 10,
                       'orders_per_level': 3, 'unit': 1})
    return result


def processor_builds():
    result = []
    for family, native, lto in itertools.product(['gcc', 'clang', 'rust'], [False, True], [False, True]):
        change = ('native-lto' if lto else 'native') if native else ('lto' if lto else 'control')
        build = {'name': f'{family}-{change}', 'compiler_family': family,
                 'native_target': native, 'build_on_receiver': True}
        if family == 'rust':
            build['environment'] = {'CARGO_PROFILE_RELEASE_LTO': 'thin' if lto else 'false',
                                    'CARGO_PROFILE_RELEASE_CODEGEN_UNITS': '16',
                                    'CARGO_PROFILE_RELEASE_OPT_LEVEL': '3',
                                    'RUSTFLAGS': '-C target-cpu=native' if native else ''}
            build['lto_mode'] = 'cross-crate thin' if lto else 'current release default (local ThinLTO)'
        else:
            build['flags'] = ['-O3', '-DNDEBUG']
            if native:
                build['flags'].append('-march=native')
            if lto:
                build['flags'].append('-flto=4' if family == 'gcc' else '-flto=thin')
            build['lto_mode'] = ('full' if family == 'gcc' else 'thin') if lto else 'none'
        result.append(build)
    return result


def make_plan(rounds=3, seed=20261121):
    if type(rounds) is not int or rounds < 1:
        raise ValueError('Need a positive repetition count')
    profiles, builds = workloads(), processor_builds()
    receive_paths = [{'name': 'os-unmoderated', 'path': 'os', 'rx_usecs': 0},
                     {'name': 'af-xdp-unmoderated', 'path': 'af_xdp', 'rx_usecs': 0},
                     {'name': 'dpdk-poll', 'path': 'dpdk'}]
    def trials(variants):
        # Each independent matrix has its own seeded order, matching the
        # receive-only coordinator when it runs from the saved configuration.
        rng = random.Random(seed)
        result = []
        for repetition in range(1, rounds + 1):
            cases = list(itertools.product(variants, profiles))
            rng.shuffle(cases)
            result.extend({'name': f'r{repetition:02d}-{v["name"]}-{p["name"]}',
                           'round': repetition, 'variant': v['name'], 'workload': p['name']}
                          for v, p in cases)
        return result
    return {'status': 'planned, not measured', 'rounds': rounds, 'shuffle_seed': seed,
            'load_definition': 'Replay the same ordered packet bytes and fixed update count at 1x/2x/5x/10x speed. Divide every relative PCAP timestamp by speed, compressing run duration and burst duration/period. Retain input/frame hashes and verify achieved send timing.',
            'workloads': profiles, 'processor_builds': builds,
            'processor_trials': trials(builds), 'ingestion_variants': receive_paths,
            'ingestion_trials': trials(receive_paths),
            'controls': {'fresh_1x': True, 'max_live_orders': 1_000_000,
                         'max_trades': 1_000_000, 'verify_trade_capacity_against_wire_oracle': True,
                         'sender_binary_fixed': True, 'automatic_retries': False,
                         'sender_timing_policy': 'report-only; achieved rate, stretch and maximum lateness do not disqualify trials',
                         'ingestion_application_and_driver_builds_fixed': True},
            'required_metrics': ['p50', 'p99', 'p99.9', 'loss', 'achieved_payload_rate',
                                 'packet_rate', 'sender_schedule_slip', 'RX and process CPU',
                                 'queue wait/depth where available', 'NIC/softnet counters',
                                 'clock uncertainty for NIC-to-RX', 'correctness and placement'],
            'headroom_rule': 'Qualify correctness, loss and measurement integrity; report sender timing without disqualification. Interpret nominal load labels alongside achieved rates. A loss-free nominal 10x point is not a maximum-throughput result.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--seed', type=int, default=20261121)
    args = parser.parse_args()
    plan = make_plan(args.rounds, args.seed)
    with args.output.open('x') as stream:
        json.dump(plan, stream, indent=2); stream.write('\n')
    print(json.dumps({'processor_trials': len(plan['processor_trials']),
                      'ingestion_trials': len(plan['ingestion_trials']),
                      'status': plan['status']}))


if __name__ == '__main__':
    main()
