#!/usr/bin/env python3
"""Export reviewed RX metrics without copying private connection/session data."""
import argparse
import csv
import json
from pathlib import Path
import re
import statistics


def nic_error_deltas(session):
    def counters(phase):
        text = session.get(phase, {}).get('device', {}).get('-S', {}).get('stdout', '')
        return {m[1]: int(m[2]) for m in re.finditer(r'^\s*([\w]+):\s*(\d+)\s*$', text, re.M)}
    before, after = counters('before_capture'), counters('after_capture')
    return {key: after[key] - value for key, value in before.items()
            if key in after and after[key] != value and
            any(word in key for word in ['error', 'drop', 'miss', 'fail', 'no_buffer', 'no_dma'])}


def export_trial(record):
    receive = record.get('receive', {})
    analysis = record.get('analysis', {})
    mapping = analysis.get('hardware_mapping') or {}
    latency = analysis.get('hardware_to_user_ns', {})
    session = record.get('session', {})
    sender = record.get('sender_stdout', '')
    output = {key: record[key] for key in ['name', 'round']}
    output.update(variant=record['variant']['name'], path=record['variant']['path'],
                  profile=record['profile']['name'], qualified=bool(record['valid']),
                  pcap_sha256=record['pcap_sha256'], expected_packets=record['workload']['packets'],
                  nic_error_deltas=nic_error_deltas(session),
                  receive_diagnostics={key: receive[key] for key in [
                      'zerocopy', 'wakeup', 'batch_limit', 'frames', 'rx_burst_size',
                      'timestamp_offload_advertised', 'poll_calls', 'required_wakeups',
                      'max_rx_pending', 'min_fill_available', 'rx_voluntary_switches',
                      'rx_involuntary_switches'] if key in receive},
                  restore_verified=bool(session.get('restored')) and not session.get('restore_errors') and
                      all(session.get('restored', {}).values()))
    for key in ['packets', 'pitch_messages', 'hardware_timestamps', 'sequence_errors']:
        output[key] = receive.get(key)
    output['packet_count_shortfall'] = (max(0, output['expected_packets'] - output['packets'])
                                        if output['packets'] is not None else None)
    output['receive_drop_counters'] = {key: receive[key] for key in [
        'rx_dropped', 'rx_invalid_descs', 'rx_ring_full', 'rx_fill_ring_empty_descs',
        'imissed', 'ierrors', 'rx_nombuf'] if key in receive}
    for name in ['p50', 'p99', 'p99_9', 'max']:
        value = latency.get(name + '_ns')
        output[name + '_us'] = value / 1000 if value is not None else None
    for name, source in [('clock_read_half_width', 'read_half_width_ns'),
                         ('interpolated_half_width', 'interpolated_half_width_ns'),
                         ('interpolation_residual', 'leave_one_out_residual_abs_ns')]:
        value = mapping.get(source, {}).get('max_ns')
        output['max_' + name + '_us'] = value / 1000 if value is not None else None
    output['clock_diagnostics'] = {key: mapping[key] for key in [
        'missing_hardware_timestamps', 'outside_calibration_interval',
        'negative_latency_estimates', 'negative_beyond_bracket'] if key in mapping}
    for name in ['rx_cpu_percent', 'process_cpu_percent']:
        output[name] = record.get(name)
    for name in ['actual_mbps', 'schedule_slip_ns', 'max_lateness_ns']:
        match = re.search(r'\b' + name + r'=([\d.]+)', sender)
        output[name] = float(match[1]) if match else None
    return output


def summarize(trials):
    rows = []
    for variant, profile in sorted({(t['variant'], t['profile']) for t in trials}):
        attempts = [t for t in trials if (t['variant'], t['profile']) == (variant, profile)]
        valid = [t for t in attempts if t['qualified']]
        row = {'variant': variant, 'profile': profile, 'attempts': len(attempts), 'qualified': len(valid)}
        for key in ['p50_us', 'p99_us', 'p99_9_us', 'rx_cpu_percent', 'process_cpu_percent']:
            values = [t[key] for t in valid]
            row[key] = statistics.median(values) if values else None
            row[key + '_range'] = [min(values), max(values)] if values else None
        for key in ['max_clock_read_half_width_us', 'max_interpolated_half_width_us',
                    'max_interpolation_residual_us']:
            row[key] = max((t[key] for t in valid), default=None)
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', type=Path, required=True)
    parser.add_argument('--date', required=True, help='Experiment date, YYYY-MM-DD')
    parser.add_argument('--identity', type=Path, required=True,
                        help='Reviewed source/binary/driver and compiler/library identity JSON')
    parser.add_argument('--output-prefix', type=Path, required=True)
    args = parser.parse_args()
    context = json.loads(args.context.read_text())
    identity = json.loads(args.identity.read_text())
    trials = [export_trial(record) for record in context['results']]
    if not trials:
        raise ValueError('No attempted trials to export')
    workloads = {}
    for record in context['results']:
        workloads[record['profile']['name']] = {
            key: record['workload'][key] for key in [
                'format_version', 'source', 'rate_basis', 'background_mbps', 'burst_mbps',
                'burst_ms', 'burst_every_ms', 'updates', 'initialization_messages',
                'pitch_messages', 'packets', 'payload_bytes', 'duration_ns', 'finite_average_mbps',
                'levels_per_side', 'orders_per_level', 'events_per_packet', 'unit', 'seed']
            if key in record['workload']}
        if 'symbols' in record['workload']:
            workloads[record['profile']['name']]['symbol_count'] = len(record['workload']['symbols'])
    output = {'date': args.date, 'metric': 'NIC hardware RX timestamp to userspace CLOCK_MONOTONIC',
              'units': 'microseconds unless named otherwise',
              'aggregation': 'Median of per-run nearest-rank percentiles; no pooling of profiles',
              'planned_trials': len(context['plan']), 'attempted_trials': len(trials),
              'qualified_trials': sum(t['qualified'] for t in trials),
              'sender_binary_sha256': context['sender_binary_sha256'],
              'workloads': workloads,
              'identities': {key: identity[key] for key in [
                  'sources', 'binaries', 'source_archives', 'patch_sha256', 'drivers',
                  'compiler', 'compiler_flags', 'libraries', 'protocol'] if key in identity},
              'summary': summarize(trials), 'trials': trials}
    if 'aggregation_provenance' in context:
        output['aggregation_provenance'] = {key: context['aggregation_provenance'][key]
            for key in ['original_context_records', 'completed_per_trial_records',
                        'coordinator_exit', 'traffic_repeated'] if key in context['aggregation_provenance']}
    args.output_prefix.with_suffix('.json').write_text(json.dumps(output, indent=2) + '\n')
    with args.output_prefix.with_suffix('.csv').open('w') as stream:
        fields = [key for key in trials[0] if key not in ['nic_error_deltas', 'receive_diagnostics',
                                                       'receive_drop_counters', 'clock_diagnostics']]
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader(); writer.writerows(trials)


if __name__ == '__main__':
    main()
