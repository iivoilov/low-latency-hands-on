#!/usr/bin/env python3
"""Compare already-built NIC-to-userspace probes using one shuffled protocol.

Each configured session command owns its privileged setup/cleanup. This runner
starts traffic only after READY, keeps every attempt, and never retries a trial.
Host-specific connection/configuration belongs in a separate operator JSON file.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import random
import re
import select
import subprocess

from analyze_wire_capture import analyze
from run_remote_cpp import remote, ssh


def make_plan(variants, profiles, rounds, seed):
    rng = random.Random(seed)
    plan = []
    for repetition in range(1, rounds + 1):
        cases = [(variant, profile) for variant in variants for profile in profiles]
        rng.shuffle(cases)
        for variant, profile in cases:
            name = f'r{repetition:02d}-{variant["name"]}-{profile["name"]}'
            if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
                raise ValueError('Use simple variant/profile names')
            plan.append({'name': name, 'round': repetition, 'variant': variant, 'profile': profile})
    return plan


def cpu_percent(report, scope):
    wall = report.get('measurement_wall_ns', 0)
    if not wall:
        return None
    return (report[scope + '_user_us'] + report[scope + '_system_us']) * 100000 / wall


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if config.get('rounds', 3) < 1:
        parser.error('Need a positive round count')
    plan = make_plan(config['variants'], config['profiles'], config.get('rounds', 3), config.get('seed', 44))
    args.output.mkdir(parents=True, exist_ok=False)
    context = {'config': config, 'plan': plan, 'results': []}
    (args.output / 'context.json').write_text(json.dumps(context, indent=2) + '\n')
    sender_hash = remote(config['sender_host'], ['sha256sum', config['sender_binary']]).split()[0]
    context['sender_binary_sha256'] = sender_hash
    for trial in plan:
        directory = args.output / trial['name']
        directory.mkdir()
        profile, variant = trial['profile'], trial['variant']
        pcap = Path(profile['pcap'])
        workload = json.loads(pcap.with_suffix('.json').read_text())
        digest = hashlib.sha256(pcap.read_bytes()).hexdigest()
        sender_pcap = PurePosixPath(config['sender_root']) / pcap.as_posix()
        if pcap.is_absolute() or '..' in pcap.parts:
            raise ValueError('Workload path must be relative')
        if remote(config['sender_host'], ['sha256sum', sender_pcap]).split()[0] != digest:
            raise ValueError('Sender workload checksum differs')
        remote_prefix = PurePosixPath(config['remote_output_root']) / trial['name'] / 'capture'
        replacements = {'prefix': str(remote_prefix), 'packets': str(workload['packets']),
                        'path': variant['path'], 'rx_usecs': str(variant.get('rx_usecs', 1))}
        command = [str(value).format_map(replacements) for value in config['session_command']]
        record = {**trial, 'pcap_sha256': digest, 'workload': workload, 'receiver_command': command, 'valid': False}
        receiver = subprocess.Popen(ssh(config['receiver_host'], command), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
        ready = ''
        timeout = math.ceil(workload['duration_ns'] / 1e9 * 2 + 160)
        try:
            if not select.select([receiver.stdout], [], [], 130)[0]:
                raise RuntimeError('Receiver did not become ready')
            ready = receiver.stdout.readline()
            match = re.match(r'READY port=(\d+)', ready)
            if not match or match.group(1) != '30001':
                raise RuntimeError('Unexpected receiver startup: ' + ready)
            sender_command = [config['sender_binary'], sender_pcap, '--interface', config['sender_ipv4'],
                              '--port', match.group(1), '--spin']
            record['sender_command'] = list(map(str, sender_command))
            sent = subprocess.run(ssh(config['sender_host'], sender_command), capture_output=True,
                                  text=True, timeout=timeout)
            stdout, stderr = receiver.communicate(timeout=timeout)
            record.update(receiver_exit=receiver.returncode, sender_exit=sent.returncode,
                          receiver_stdout=ready + stdout, receiver_stderr=stderr,
                          sender_stdout=sent.stdout, sender_stderr=sent.stderr)
            reports = [json.loads(line) for line in stdout.splitlines() if line.startswith('{')]
            report = next(r for r in reports if 'receive_valid' in r)
            record['receive'] = report
            for suffix in ['-packets.csv', '-clocks.csv', '-capture.json', '-session.json']:
                subprocess.run(['scp', '-q', f'{config["receiver_host"]}:{remote_prefix}{suffix}',
                                str(directory / 'capture') + suffix], check=True)
            analysis = analyze(directory / 'capture')
            session = json.loads((directory / 'capture-session.json').read_text())
            record.update(analysis=analysis, session=session,
                          rx_cpu_percent=cpu_percent(report, 'rx'),
                          process_cpu_percent=cpu_percent(report, 'process'))
            record['valid'] = bool(receiver.returncode == sent.returncode == 0 and report['receive_valid'] and
                                   analysis['measurement_valid'] and report['packets'] == workload['packets'] and
                                   report['pitch_messages'] == workload['pitch_messages'] and
                                   not session['restore_errors'] and all(session['restored'].values()))
            if variant['path'] == 'af_xdp':
                record['valid'] &= report['zerocopy'] and report['wakeup'] == 'need' and report['batch_limit'] == 1
            if variant['path'] == 'dpdk':
                record['valid'] &= report['rx_burst_size'] == 1 and report['timestamp_offload_advertised']
        except Exception as error:
            record['error'] = repr(error)
        finally:
            if receiver.poll() is None:
                # The remote supervisor has its own bounded cleanup and saves its
                # session record even if the client disconnects or setup fails.
                stdout, stderr = receiver.communicate(timeout=260)
                record.update(receiver_exit=receiver.returncode, receiver_stdout=ready + stdout,
                              receiver_stderr=stderr)
            if 'session' not in record:
                copied = subprocess.run(['scp', '-q', f'{config["receiver_host"]}:{remote_prefix}-session.json',
                                         str(directory / 'capture-session.json')], capture_output=True, text=True)
                if copied.returncode == 0:
                    record['session'] = json.loads((directory / 'capture-session.json').read_text())
                else:
                    record['session_copy_error'] = copied.stderr
            (directory / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
            context['results'].append(record)
            (args.output / 'context.json').write_text(json.dumps(context, indent=2) + '\n')
        print(json.dumps({'name': trial['name'], 'valid': record['valid'], 'error': record.get('error'),
                          'latency': record.get('analysis', {}).get('hardware_to_user_ns'),
                          'rx_cpu_percent': record.get('rx_cpu_percent')}), flush=True)
        if not record['valid'] and not config.get('continue_on_invalid', False):
            raise RuntimeError('Invalid trial retained; stopped without retry')
    if any(not r['valid'] for r in context['results']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
