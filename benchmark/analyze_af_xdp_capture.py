#!/usr/bin/env python3
"""Split an instrumented AF_XDP capture at its XDP monotonic timestamp."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from analyze_wire_capture import Mapping, summary


def rows(path):
    with path.open() as stream:
        return [{key: int(value) for key, value in row.items()}
                for row in csv.DictReader(stream)]


def analyze(prefix):
    prefix = str(prefix)
    packets = rows(Path(prefix + '-packets.csv'))
    markers = rows(Path(prefix + '-xdp.csv'))
    if not markers or len(markers) != len(packets):
        raise ValueError('XDP markers must cover every captured packet')
    mapping = Mapping(rows(Path(prefix + '-clocks.csv')))
    before, after = [], []
    for packet, marker in zip(packets, markers):
        for key in ('hardware_phc_ns', 'user_monotonic_ns', 'sequence'):
            if packet[key] != marker[key]:
                raise ValueError('XDP marker disagrees with packet: ' + key)
        hardware = marker['hardware_phc_ns']
        xdp, user = marker['xdp_monotonic_ns'], marker['user_monotonic_ns']
        if not hardware or not xdp or xdp > user:
            raise ValueError('Missing timestamp or XDP marker after userspace RX')
        before.append(mapping.latency(hardware, xdp)[0])
        after.append(user - xdp)
    return {'nic_to_xdp_ns': summary(before), 'xdp_to_user_ns': summary(after),
            'xdp_cpus': dict(Counter(str(m['cpu']) for m in markers)),
            'rx_queues': dict(Counter(str(m['queue']) for m in markers)),
            'note': 'XDP marker follows hardware timestamp retrieval and precedes redirect. '
                    'NIC-to-XDP inherits clock-mapping uncertainty; XDP-to-user uses '
                    'MONOTONIC directly. Component percentiles are not additive.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prefix', type=Path)
    args = parser.parse_args()
    result = analyze(args.prefix)
    Path(str(args.prefix) + '-xdp-analysis.json').write_text(
        json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
