#!/usr/bin/env python3
"""Speed up a prepared nanosecond PCAP without changing any packet bytes."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from fractions import Fraction


def scale_records(data, speed):
    if isinstance(speed, bool):
        raise ValueError('Speed must be a finite number in 1..100')
    try:
        speed = Fraction(str(speed))
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError('Speed must be a finite number in 1..100') from error
    if not 1 <= speed <= 100:
        raise ValueError('Speed must be a finite number in 1..100')
    if len(data) < 24 or data[:4] != b'\x4d\x3c\xb2\xa1':
        raise ValueError('Need the prepared little-endian nanosecond classic PCAP')
    result = bytearray(data)
    offset, origin, previous, count = 24, None, None, 0
    frames = hashlib.sha256()
    while offset < len(data):
        if len(data) - offset < 16:
            raise ValueError('Truncated PCAP record header')
        sec, ns, captured, original = struct.unpack_from('<IIII', data, offset)
        end = offset + 16 + captured
        if ns >= 1_000_000_000 or not captured or captured != original or end > len(data):
            raise ValueError('Invalid or truncated PCAP record')
        timestamp = sec * 1_000_000_000 + ns
        if previous is not None and timestamp < previous:
            raise ValueError('PCAP timestamps must be nondecreasing')
        if origin is None:
            origin = timestamp
        scaled = origin + (timestamp - origin) * speed.denominator // speed.numerator
        struct.pack_into('<II', result, offset, *divmod(scaled, 1_000_000_000))
        # Include lengths as well as bytes to fingerprint ordered frame boundaries.
        frames.update(data[offset + 8:end])
        offset, previous, count = end, timestamp, count + 1
    if not count:
        raise ValueError('Empty PCAP')
    return bytes(result), {'packets': count, 'original_duration_ns': previous - origin,
                           'duration_ns': (previous - origin) * speed.denominator // speed.numerator,
                           'ordered_frames_sha256': frames.hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--speed', type=Fraction, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest_path = args.output.with_suffix('.json')
    if args.output == manifest_path or args.output.exists() or manifest_path.exists():
        parser.error('Use a fresh PCAP/JSON destination')
    source = args.source.read_bytes()
    data, evidence = scale_records(source, args.speed)
    manifest = json.loads(args.source.with_suffix('.json').read_text())
    if evidence['packets'] != manifest['packets'] or evidence['original_duration_ns'] != manifest['duration_ns']:
        parser.error('Source manifest count/duration differs from PCAP')
    if evidence['duration_ns'] <= 0:
        parser.error('Scaled schedule must have positive duration')
    schedule_keys = ['duration_ns', 'finite_average_mbps', 'background_mbps',
                     'burst_mbps', 'cycle_average_mbps', 'burst_ms', 'burst_every_ms']
    manifest['replay_time_scale'] = {'version': 1, 'speed': float(args.speed),
                                    'speed_numerator': args.speed.numerator,
                                    'speed_denominator': args.speed.denominator,
                                    'source_pcap_sha256': hashlib.sha256(source).hexdigest(),
                                    'source_schedule': {key: manifest[key] for key in schedule_keys},
                                    **evidence,
                                    'packet_policy': 'All ordered frame bytes and payload time fields unchanged; only PCAP record timestamps scaled, rounded down by less than one nanosecond.'}
    manifest['pcap'] = args.output.name
    manifest['duration_ns'] = evidence['duration_ns']
    manifest['finite_average_mbps'] = manifest['payload_bytes'] * 8000 / evidence['duration_ns']
    for key in ['background_mbps', 'burst_mbps', 'cycle_average_mbps']:
        manifest[key] *= float(args.speed)
    for key in ['burst_ms', 'burst_every_ms']:
        manifest[key] /= float(args.speed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as stream:
        stream.write(data)
    with manifest_path.open('x') as stream:
        json.dump(manifest, stream, indent=2)
        stream.write('\n')
    print(json.dumps({'pcap': str(args.output), 'sha256': hashlib.sha256(data).hexdigest(), **evidence}))


if __name__ == '__main__':
    main()
