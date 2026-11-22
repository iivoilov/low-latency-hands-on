#!/usr/bin/env python3
"""Render the article's reviewed RX summary with optional matplotlib."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path)
    parser.add_argument('output_prefix', type=Path)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    data = json.loads(args.results.read_text())
    if data['attempted_trials'] != data['planned_trials']:
        raise ValueError('Finish the planned matrix before rendering its summary')
    variants = [
        ('os-adaptive', 'OS socket · adaptive'),
        ('af-xdp-adaptive', 'AF_XDP · adaptive'),
        ('dpdk-poll', 'DPDK · scalar polling'),
        ('os-unmoderated', 'OS socket · moderation off'),
        ('af-xdp-unmoderated', 'AF_XDP · moderation off')]
    lookup = {(r['variant'], r['profile']): r for r in data['summary']}
    plt.rcParams.update({'font.size': 10, 'svg.hashsalt': 'nic-rx'})
    figure, axes = plt.subplots(1, 2, figsize=(10.8, 4.4), sharey=True,
                                gridspec_kw={'width_ratios': [1.6, 1]})
    for profile, offset, color in [('S1', -.13, '#0072b2'), ('S2', .13, '#d55e00')]:
        for index, (variant, label) in enumerate(variants):
            row = lookup[(variant, profile)]
            if row['qualified'] != 3 or row['attempts'] != 3:
                raise ValueError('This figure requires three qualified trials for each configuration')
            y = index + offset
            for axis, key in zip(axes, ['p99_9_us', 'rx_cpu_percent']):
                value = row[key]
                low, high = row[key + '_range']
                axis.errorbar(value, y, xerr=[[value - low], [high - value]], fmt='o',
                              color=color, capsize=3, markersize=5,
                              label=profile if index == 0 else None)
            if profile == 'S1':
                axes[1].annotate(f'{row["rx_cpu_percent"]:.2f}%',
                                 (row['rx_cpu_percent'], index), xytext=(6, -3),
                                 textcoords='offset points', fontsize=9)
    axes[0].set_yticks(range(len(variants)), [label for _, label in variants])
    axes[0].invert_yaxis()
    axes[0].set(xlabel='NIC-to-RX p99.9 (µs)', xlim=(0, 155))
    axes[1].set(xlabel='RX thread CPU (% of one core)', xlim=(0, 125))
    for axis in axes:
        axis.grid(axis='x', alpha=.22)
        axis.set_axisbelow(True)
        axis.spines[['top', 'right']].set_visible(False)
    axes[0].legend(loc='lower right', frameon=False, ncol=2)
    figure.suptitle('Intel X550: receive latency and CPU cost at modest offered load', fontsize=12)
    figure.text(.5, .025,
                'Median of three per-run values; bars show repetition range. '
                '1 Gbps link, ~9.2 Mbps payload. Clock uncertainty is separate.',
                ha='center', fontsize=8)
    figure.tight_layout(rect=(0, .065, 1, .94))
    figure.savefig(args.output_prefix.with_suffix('.svg'), metadata={'Date': None})
    figure.savefig(args.output_prefix.with_suffix('.png'), dpi=170)


if __name__ == '__main__':
    main()
