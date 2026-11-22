"""Shared sender placement and offered-schedule qualification."""
import math
import re


def pin_sender(command, cpu):
    if cpu is None:
        return list(command)
    if type(cpu) is not int or cpu < 0:
        raise ValueError('Sender CPU must be a nonnegative integer')
    return ['taskset', '--cpu-list', str(cpu), *map(str, command)]


def validate_reference(workload, target):
    for key in ['packets', 'payload_bytes', 'updates']:
        if key not in workload or workload[key] != target.get(key):
            raise ValueError('Sender reference must have the same ' + key)
    frames = workload.get('replay_time_scale', {}).get('ordered_frames_sha256')
    if not frames or frames != target.get('replay_time_scale', {}).get('ordered_frames_sha256'):
        raise ValueError('Sender reference must have identical ordered packet frames')


def qualify_sender(stdout, workload, limits=None, *, target=None):
    limits = limits or {}
    if target is not None:
        validate_reference(workload, target)
    reference = target if target is not None else workload
    metrics = {}
    for key in ['sent_packets', 'actual_mbps', 'schedule_slip_ns', 'max_lateness_ns',
                'elapsed_seconds']:
        match = re.search(r'\b' + key + r'=([\d.eE+-]+)', stdout)
        metrics[key] = (float(match[1]) if key in ['actual_mbps', 'elapsed_seconds'] else int(match[1])) if match else None
    expected = reference['finite_average_mbps']
    actual = metrics['actual_mbps']
    metrics['relative_rate_error'] = abs(actual / expected - 1) if actual is not None else None
    slip = metrics['schedule_slip_ns']
    metrics['reported_schedule_slip_fraction'] = slip / workload['duration_ns'] if slip is not None else None
    if target is not None:
        elapsed = metrics['elapsed_seconds']
        slip = max(0, elapsed * 1e9 - reference['duration_ns']) if elapsed is not None else None
        metrics['target_elapsed_stretch_ns'] = slip
    metrics['schedule_slip_fraction'] = slip / reference['duration_ns'] if slip is not None else None
    checks = {'packet_count': metrics['sent_packets'] == workload['packets']}
    for name, value, limit in [('rate', metrics['relative_rate_error'], limits.get('max_rate_error_fraction')),
                               ('slip', metrics['schedule_slip_fraction'], limits.get('max_schedule_slip_fraction')),
                               ('lateness', metrics['max_lateness_ns'], limits.get('max_lateness_ns'))]:
        if limit is not None:
            if not math.isfinite(limit) or limit < 0:
                raise ValueError('Sender timing limits must be finite and nonnegative')
            checks[name] = value is not None and math.isfinite(value) and 0 <= value <= limit
    return {**metrics, 'expected_mbps': expected, 'scheduled_mbps': workload['finite_average_mbps'],
            'stretch_reference': 'nominal target elapsed duration' if target is not None else 'reported deadline shifts',
            'limits': limits, 'checks': checks,
            'qualified': all(checks.values())}
