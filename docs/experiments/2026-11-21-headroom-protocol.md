# Compiler flags and fixed-count load headroom: protocol

[Results and complete tables](2026-11-21-headroom-results.md) report 288/288 valid
processor and 72/72 valid NIC-to-RX measurements. The matrices are separate;
three repetitions and two profiles are used at every build/path/load point.
Summaries are medians of per-run nearest-rank percentiles, with repetition
ranges; profiles and packet/message populations are not pooled.

## Compiler matrix

Each compiler uses the same processor sources across control, LTO, receiver-native
and LTO+native builds. Native binaries are built and run on the Ryzen receiver.
The sender binary is fixed across all trials. Build flags, CPU features, versions,
source/binary hashes, sizes and observed build times are retained in the JSON.

| Toolchain | Control | LTO variable | Native variable |
| --- | --- | --- | --- |
| GCC | O3, default CPU target | `-flto=4` at compile/link | `-march=native` |
| Clang | O3, default CPU target | `-flto=thin` at compile/link | `-march=native` |
| Rust | Current release: opt-level 3, `lto=false`, 16 codegen units | Cross-crate `lto=thin`, same codegen units | `-C target-cpu=native` |

Rust `lto=false` retains local ThinLTO and is deliberately the current-profile
control, not a claim that every form of LTO is disabled. Do not conflate LTO with
a change to one codegen unit. Native targets are machine-specific. Record actual
compile/link commands, toolchain versions, selected CPU features, source/binary
hashes and build time/size. Validate every build before timing. The sender binary
stays fixed. PGO, CPU isolation, power settings and source-level optimizations
are separate variables.

References: [GCC LTO](https://gcc.gnu.org/onlinedocs/gcc/Optimize-Options.html),
[GCC CPU targeting](https://gcc.gnu.org/onlinedocs/gcc/x86-Options.html),
[Cargo profiles](https://doc.rust-lang.org/cargo/reference/profiles.html#lto),
[Rust target CPU](https://doc.rust-lang.org/rustc/codegen-options/index.html#target-cpu).

## Load definition

Every speed replays the same one-million-update input: 503 symbols, seed 44,
30,180 initialization adds, 128,774 packets and 246,211 retained executions.
Only PCAP record timestamps change; ordered frames and payload time fields remain
identical. The retained-trade and live-order limits stay at 1,000,000; the packet
ring remains 4096 slots. Source and ordered-frame hashes establish equivalence.

| Nominal speed | Background / burst payload Mbps | Cycle average Mbps | Approximate duration |
| --- | ---: | ---: | ---: |
| 1x | 8 / 20 | 9.2 | 23.2 s |
| 2x | 16 / 40 | 18.4 | 11.6 s |
| 5x | 40 / 100 | 46 | 4.64 s |
| 10x | 80 / 200 | 92 | 2.32 s |

The complete schedule accelerates. S1's 10/100 ms burst duration/period becomes
1/10 ms at 10x; S2's 25/250 ms becomes 2.5/25 ms. No packets or retained state are added.
The link is 1 Gbps full duplex; rates count decimal PITCH UDP payload bits.

The measured study uses commanded speeds 1/2/5.05/10.15 for nominal 1/2/5/10.
The calibrated schedules change input timestamps only. Actual rates, nominal
elapsed stretch, raw accumulated deadline shifts and maximum application deadline
lateness remain separate fields. Timing is report-only; no rate/stretch/jitter
limit rejects a primary trial. These observations are not hardware TX timestamps.
Within-burst wire timing was not independently validated.

## Measurement controls

The receiver is a Ryzen 9 9950X, Debian 13, Linux 6.12.117, Intel X550T at 1 Gbps.
The sender is an EPYC 7742 shared server, pinned to CPU 8 with a temporary cpuset
partition reserving 8/136; unrelated nginx workers share a separate 64-CPU set.
Per-CPU kernel RCU/timer work remains. This is not boot-time full CPU isolation.

- Processor: RX 2 / book 3 / observer 15, startup allocations on 3; 32 RSS queues,
  adaptive ixgbe moderation (`rx-usecs=1`), no hardware timestamping.
- NIC-to-RX: RX 2 / clock reader 15; one queue, 512 descriptors, `rx-usecs=0`;
  kernel queue IRQ 3 for OS/AF_XDP. DPDK polls directly. All receive calls return
  at most one packet. AF_XDP native zero-copy is verified, with conditional
  FILL wakeups; DPDK uses the fixed timestamped scalar RX implementation.
- All 12 processor builds pass native functional validation before timing.
  Frozen probes and reversible driver patches are unchanged in the RX matrix;
  see [NIC-to-RX reproduction](../articles/nic-to-rx-reproduction.md).
- Processor and RX-only matrices run serially. Each privileged session restores
  driver/bridge ownership, NIC settings, RSS/IRQ masks, timestamp configuration
  and PHC permissions before another trial.

Processor latency is MONOTONIC recvmsg-return to sampled L1 emit/no-update
decision, including queue wait and earlier messages in the packet. NIC-to-RX
uses the hardware RX timestamp correlated to receiver MONOTONIC. Complete
hardware stamps, clock coverage and uncertainty are retained. Do not add the
stage percentiles to estimate NIC-to-L1.

Processor CPU uses individual-thread `/proc/TGID/task/TID/stat` counters sampled
every 250 ms wholly within first-to-last RX. Startup, READY wait and report I/O
are excluded; up to one sample interval per edge is omitted. Tick resolution
limits short-run precision. RX-only CPU uses getrusage from first packet to loop
finish. IRQ/softirq CPU elsewhere is excluded. The book worker spins at all loads;
100% CPU alone does not establish useful-processing saturation.

## Reproduction tools

Write the shuffled 12-build/288-trial and 3-path/72-trial plans:

```sh
python3 benchmark/headroom_plan.py --output /tmp/headroom-plan.json
```

Given an existing prepared `source.pcap` and matching JSON manifest, create a
nominal reference and its calibrated commanded schedule without modifying frames:

```sh
python3 benchmark/scale_pcap_time.py source.pcap --speed 10 \
  --output simulator/play_files/headroom/S1-target10x.pcap
python3 benchmark/scale_pcap_time.py source.pcap --speed 10.15 \
  --output simulator/play_files/headroom/S1-commanded10x.pcap
```

Existing outputs are refused. Prepared workloads are not distributed; a new reference
universe is a new input snapshot, whose hashes should be recorded separately.

[Processor runner](../../benchmark/run_remote_cpp.py) supports `--max-trades 1000000`,
`--observe-cpu`, optional sender pinning and `--sender-target-manifest` for the
nominal reference. The
[RX coordinator](../../benchmark/run_rx_comparison.py) accepts `target_manifest`
per profile. Configure your own host aliases, checkout paths and interface
addresses as described in the [runner guide](../../benchmark/README.md).
Omit optional sender timing-limit flags/configuration for this study's report-only
policy. Preserve every attempt without automatic retries.

Qualification requires complete expected counts, exact independent wire-oracle
L1/L2 agreement, no detected target loss, correct placement and measurement
integrity. RX-only also requires hardware-stamp and clock coverage. Interface
and host-wide counters cover all traffic; errors are retained without assuming
they belong to the benchmark stream. No production latency SLO or maximum
throughput is established. Faster fixed-count runs cover less wall-clock time.
