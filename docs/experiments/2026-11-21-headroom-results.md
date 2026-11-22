# LTO, native targeting and fixed-count load headroom

Completed primary matrices: **288/288 processor** and **72/72 NIC-to-RX** measurements qualified. Three repetitions of each build/path, profile and nominal load; all attempts are retained. Sender timing is recorded without disqualifying measurements.

Each speed replays the same one-million-update, 128,774-packet input. Only PCAP timestamps change; input size, ordered frames, initialized state and retained-trade limit stay fixed. Nominal loads are 1×/2×/5×/10×; the prepared commanded schedules are 1×/2×/5.05×/10.15×. Actual rates and pacing deviations appear in the tables and portable exports. A slow sender does not prove operation at its nominal target.

The processor matrix crosses GCC 14.2, Clang 19.1 and Rust 1.99.1 with control, LTO, native targeting and both. All 12 frozen builds passed native functional validation before measurements, and their binary hashes were verified again. The receive-only matrix fixes the published socket, corrected AF_XDP zero-copy and scalar DPDK implementations and reversible timestamp patches. These are RX-only probes; no bypass L1 processor is measured.

## Measured findings

All processor variants sustain the tested feed without detected target loss, but their tails differ substantially. Similar low-load medians do not establish equal high-load tail behavior.

| Control build | Profile | 1× p50 / p99.9 µs | 5× p50 / p99.9 µs | 10× p50 / p99.9 µs |
| --- | --- | ---: | ---: | ---: |
| gcc | S1 | 1.51 / 4.97 | 3.06 / 16.94 | 7.25 / 35.00 |
| gcc | S2 | 1.51 / 4.94 | 3.09 / 17.59 | 7.18 / 34.76 |
| clang | S1 | 1.36 / 4.45 | 2.83 / 15.53 | 6.65 / 31.80 |
| clang | S2 | 1.37 / 4.46 | 2.84 / 16.34 | 6.65 / 32.28 |
| rust | S1 | 1.52 / 5.45 | 3.15 / 2651.18 | 7.44 / 5219.64 |
| rust | S2 | 1.51 / 5.50 | 3.18 / 2188.12 | 7.42 / 4890.03 |

The current Rust implementation develops millisecond p99.9 at 5×/10× across the compiler flag variants while p50/p99 remain close to C++. Queue maxima and roughly 300-packet high-watermarks at 10× confirm substantial consumer backlog, compared with roughly 20 packets for GCC control. Both implementations already reserve order/trade hash-table capacity before RX. The pause mechanism is unresolved; assigning it to resizing, allocation, scheduling or the Rust language requires profiling. The result qualifies the earlier low-load C++/Rust comparison rather than generalizing it to high-load tails.

Compiler flags are not uniformly beneficial. Across all eight profile/load points, GCC full LTO increases median p99.9 by about 25–27%; native alone gives no improvement in this matrix, and native+LTO still regresses. Clang ThinLTO reduces the observed median p99.9 by about 2–4%. Rust flag effects are mixed and do not remove its high-load tail issue. These are observed changes on this build/hardware/workload, not universal compiler rules or statistical significance claims.

## Ingestion at low and high offered load

| Path | Profile | 1× p50 / p99.9 µs | 10× p50 / p99.9 µs | RX CPU % at 1× → 10× |
| --- | --- | ---: | ---: | ---: |
| os-unmoderated | S1 | 29.02 / 81.73 | 17.57 / 34.05 | 0.67 → 5.74 |
| os-unmoderated | S2 | 29.01 / 81.61 | 17.55 / 33.58 | 0.66 → 5.72 |
| af-xdp-unmoderated | S1 | 26.85 / 79.34 | 16.32 / 31.22 | 100.00 → 100.00 |
| af-xdp-unmoderated | S2 | 26.85 / 79.27 | 16.29 / 46.77 | 100.00 → 100.00 |
| dpdk-poll | S1 | 25.98 / 77.67 | 14.81 / 30.81 | 99.99 → 99.99 |
| dpdk-poll | S2 | 25.98 / 77.87 | 14.81 / 30.94 | 99.99 → 99.99 |

**Interpreting the lower p50 and p99.9 at 10×.** NIC-to-RX includes delivery and scheduling delays before userspace receives a packet. At sparse rates, idle-to-active transitions can contribute to these delays; denser traffic can keep receive paths active and allow kernel NAPI to process more work per activation. Reducing the usual delivery wait can lower p50; reducing the frequency or cost of long waits can also lower p99.9. These are possible mechanisms, not causes isolated by this study. See the kernel documentation on [CPU idle exit latency](https://docs.kernel.org/admin-guide/pm/cpuidle.html) and [NAPI processing](https://docs.kernel.org/networking/napi.html).

DPDK already busy-polls at 1× and shows nearly the same median reduction as sockets: about 11.18 µs versus 11.45 µs for S1. Receiver-CPU idle wakeups alone therefore cannot explain the common trend. Shared NIC/DMA/PCIe/memory behavior, and possible shared measurement effects, need separate investigation. Configured interrupt moderation was already disabled; one-packet receive calls still do not control every stage of packet delivery.

The nominal 10× point is approximately 92 Mbps average payload traffic, with 200 Mbps scheduled bursts, on a 1 Gbps link; the saturation boundary was not established. Queueing can outweigh delivery savings as service capacity is approached. Also, replaying the same packet count shortens the capture from about 23.2 to 2.32 seconds, changing exposure to background disturbances and potentially affecting p99.9. Application processing is measured separately: GCC control S1 RX-to-L1 p50 rises from 1.51 to 7.25 µs, and p99.9 from 4.97 to 35.00 µs.

Across the tested points, bypass reduces median NIC-to-RX by roughly 1–3 microseconds while consuming a polling core. Socket RX uses about 0.7% of one core at 1× and 5.7% at 10×; IRQ work elsewhere is additional. Tail improvements are not uniform: S2 10× AF_XDP has a median per-run p99.9 of 46.77 µs versus 33.58 µs for sockets, and S2 2× DPDK has 41.32 µs versus 33.18 µs for sockets. Repetition ranges are retained below.

The maximum selected PHC clock-read half-width is 2.435 µs. Small median path differences should be read with that uncertainty and the unverified physical-wire calibration in mind.

## Sender timing summary (report-only)

| Matrix | Attempts | Max rate error % | Max nominal stretch % | Max accumulated deadline shifts ms | Max application deadline lateness ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Processor | 288 | 0.693 | 0.698 | 74.227 | 7.948 |
| NIC-to-RX | 72 | 0.808 | 0.814 | 72.704 | 4.108 |

All attempts remain included. Fourteen processor trials and five NIC-to-RX trials exceed 0.5% rate error or nominal stretch; sender timing is report-only in this protocol. Raw deadline shifts use the commanded schedule; nominal elapsed stretch uses the separate target duration. Actual achieved rates are in every result.

The NIC-to-RX capture windows recorded three interface rx_length_errors (+3 rx_errors) and four DPDK ierrors. Sequence errors, socket/XSK drops, invalid XSK RX descriptors, DPDK imissed/rx_nombuf are zero; softnet drop/time-squeeze deltas in these RX-only capture windows are also zero. Complete target packet and hardware-stamp counts do not resolve the interface/device error increments. Their cause remains open.

The longer processor observation windows recorded 13 receiver-interface rx_length_errors (+13 rx_errors). The shared sender interface recorded 26 rx_length_errors and 10,879 rx_dropped across all traffic; source TX and qdisc drops were zero. Processor-window softnet drops were zero on both hosts; the shared sender recorded two time-squeeze increments across all CPUs. These broad counters are not attributed to the target feed, whose received packet, sequence and book checks all pass.

## Reading the results

Latency cells are medians of qualified independent per-run nearest-rank percentiles; each point has three attempts, and fewer qualified repetitions are marked in the tables. Ranges are across repetitions, not pooled samples or confidence intervals. Correctness, loss, packet counts, affinity and measurement integrity qualify runs; NIC-to-RX additionally requires complete hardware stamps and calibrated clock coverage. Rate error, nominal elapsed stretch, accumulated deadline shifts and maximum lateness never reject a primary trial.

Processor timing runs from recvmsg return to each sampled message’s L1 emit/no-update decision, including ring wait and preceding packet messages. NIC-to-RX timing runs from the hardware RX stamp mapped to MONOTONIC to userspace receipt, per packet. The processor expects 128,773 processed packets before its one-million-update target, excluding a trailing control packet; RX may already have received that control. The receive-only captures require all 128,774 input packets. This count difference is not inferred packet loss. The populations and NIC configurations differ; do not sum their percentiles.

## Compiler effects

The following ratios compare each flag variant’s median with its own compiler control at the same profile/load. Values below 1 indicate a smaller observed percentile. The range spans eight profile/load points, not repetition uncertainty; the detailed tables preserve individual repetition ranges. Three repetitions and randomized per-process hashes limit fine-grained claims.

| Compiler | Flags | p50 ratio range | p99.9 ratio range | Points with smaller median p99.9 |
| --- | --- | ---: | ---: | ---: |
| gcc | lto | 1.199–1.297 | 1.247–1.267 | 0/8 |
| gcc | native | 1.007–1.071 | 1.002–1.043 | 0/8 |
| gcc | native-lto | 1.139–1.220 | 1.179–1.209 | 0/8 |
| clang | lto | 0.973–0.988 | 0.961–0.978 | 8/8 |
| clang | native | 0.987–1.007 | 0.974–1.000 | 7/8 |
| clang | native-lto | 0.966–1.007 | 0.968–1.010 | 5/8 |
| rust | lto | 0.984–1.024 | 0.988–1.139 | 3/8 |
| rust | native | 1.012–1.038 | 0.984–1.043 | 2/8 |
| rust | native-lto | 0.984–1.023 | 0.909–1.039 | 4/8 |

## CPU, pacing and limits

The book thread busy-spins at all loads, so near-100% CPU is not evidence that useful processing is saturated. Processor CPU uses individual-thread /proc ticks sampled every 250 ms wholly inside first-to-last RX. Short runs have coarse utilization estimates and may report slightly above 100% because of tick/read-window quantization. Receive-only CPU uses the probes’ getrusage interval from first packet to loop finish; it excludes IRQ/softirq CPU on other cores.

The sender retains its original preloaded spin-pacing binary on CPU 8, with a temporary cpuset partition reserving CPU 8 and sibling 136. Nginx workers use a separate 64-CPU set. Per-CPU RCU/timer work remains; this is not boot-time full CPU isolation. Reported packet jitter is maximum application deadline lateness, not a full packet-jitter distribution or a hardware TX observation. Calibrated input timing compensates average drift without removing pauses.

The processor baseline retains 32 RSS queues and adaptive ixgbe moderation (rx-usecs=1 is the adaptive selector). Different per-run UDP ports may select different queues; per-trial IRQ/counter deltas are retained. The receive-only comparison uses one queue, moderation disabled, RX CPU 2 / kernel IRQ CPU 3 for OS and AF_XDP / clock reader CPU 15. DPDK polls directly without that kernel RX IRQ path. The link is 1 Gbps full duplex, not 10 Gbps.

NIC-to-RX exports retain PHC correlation uncertainty and loss/error counters. Physical-wire calibration remains unverified. Interface counters cover all traffic in the observation window; a counter change does not alone establish target-feed loss. See individual attempts for unresolved errors or clock-invalid captures.

These are offered-load points, not a maximum-capacity search or a production latency-SLO qualification. High-speed runs are shorter and cover fewer wall-clock disturbances. Synthetic workloads and implementation/hash-table differences limit generalization.

## Evidence and reproduction

- [Protocol and controls](2026-11-21-headroom-protocol.md).
- [Processor CSV](2026-11-21-headroom-processor-results.csv) and [JSON](2026-11-21-headroom-processor-results.json): latency, CPU, loss, pacing, build/input hashes and per-trial diagnostics.
- [NIC-to-RX CSV](2026-11-21-headroom-ingestion-results.csv) and [JSON](2026-11-21-headroom-ingestion-results.json): latency, CPU, hardware clock coverage, fixed probe/patch hashes and per-trial diagnostics.

The portable JSON/CSV exports retain every primary attempt, source/build/input fingerprints, exact-oracle check results and measurement controls. All planned trials were run once, without automatic retries. Raw captures, commands and inventories remain in the experiment archive and are not distributed. The protocol describes how to construct an equivalent study on another host; archived input hashes identify the exact measured workload.

All post-session audits verify restoration of the original driver, bridge/network ownership, coalescing, queues, RSS/IRQ masks, disabled timestamp generation and root-only PHC permissions. The sender wrapper verifies removal of its temporary cpuset after every trial.

Status: completed primary matrices.

Processor matrix: 288/288 qualified attempts. NIC-to-RX: 72/72.

All latency triplets below are **p50 / p99 / p99.9 in µs**, medians of qualified per-run percentiles. Profiles remain separate; samples are not pooled. † marks fewer than three qualified repetitions; incomplete runs do not contribute latency values. Qualification checks feed correctness/loss, counts and placement, with clock checks for NIC-to-RX. Sender timing is report-only: no rate, stretch or jitter disqualification. Nominal loads use commanded speeds 1/2/5.05/10.15x; interpret labels alongside achieved rates. It is not a latency-SLO pass.

## S1 processor RX-to-L1 decision

| Build | 1× | 2× | 5× | 10× | Qualified / planned |
| --- | ---: | ---: | ---: | ---: | ---: |
| gcc-control | 1.51 / 3.93 / 4.97 | 1.60 / 5.88 / 7.09 | 3.06 / 14.40 / 16.94 | 7.25 / 30.46 / 35.00 | 12/12 |
| gcc-lto | 1.81 / 4.87 / 6.24 | 1.97 / 7.47 / 8.95 | 3.87 / 18.03 / 21.13 | 9.30 / 38.55 / 43.99 | 12/12 |
| gcc-native | 1.52 / 3.97 / 4.98 | 1.68 / 6.16 / 7.39 | 3.27 / 15.00 / 17.48 | 7.36 / 30.71 / 35.30 | 12/12 |
| gcc-native-lto | 1.72 / 4.60 / 5.86 | 1.87 / 7.08 / 8.50 | 3.72 / 17.38 / 20.40 | 8.77 / 36.47 / 42.02 | 12/12 |
| clang-control | 1.36 / 3.52 / 4.45 | 1.46 / 5.34 / 6.43 | 2.83 / 13.24 / 15.53 | 6.65 / 27.77 / 31.80 | 12/12 |
| clang-lto | 1.34 / 3.43 / 4.32 | 1.44 / 5.21 / 6.29 | 2.76 / 12.91 / 15.09 | 6.56 / 27.25 / 31.08 | 12/12 |
| clang-native | 1.37 / 3.53 / 4.45 | 1.46 / 5.34 / 6.42 | 2.82 / 13.17 / 15.52 | 6.63 / 27.76 / 31.79 | 12/12 |
| clang-native-lto | 1.37 / 3.51 / 4.43 | 1.46 / 5.30 / 6.44 | 2.83 / 13.21 / 15.69 | 6.55 / 27.61 / 31.70 | 12/12 |
| rust-control | 1.52 / 4.00 / 5.45 | 1.63 / 6.13 / 8.90 | 3.15 / 15.28 / 2651.18 | 7.44 / 33.08 / 5219.64 | 12/12 |
| rust-lto | 1.51 / 3.99 / 5.53 | 1.62 / 6.08 / 8.82 | 3.10 / 15.05 / 2737.82 | 7.56 / 33.19 / 5288.32 | 12/12 |
| rust-native | 1.55 / 4.10 / 5.59 | 1.67 / 6.25 / 9.01 | 3.27 / 15.72 / 2666.01 | 7.72 / 33.99 / 5137.40 | 12/12 |
| rust-native-lto | 1.53 / 4.05 / 5.52 | 1.65 / 6.22 / 9.25 | 3.21 / 15.68 / 2409.68 | 7.32 / 32.36 / 5089.15 | 12/12 |

## S2 processor RX-to-L1 decision

| Build | 1× | 2× | 5× | 10× | Qualified / planned |
| --- | ---: | ---: | ---: | ---: | ---: |
| gcc-control | 1.51 / 3.93 / 4.94 | 1.62 / 5.92 / 7.08 | 3.09 / 15.19 / 17.59 | 7.18 / 30.09 / 34.76 | 12/12 |
| gcc-lto | 1.82 / 4.90 / 6.18 | 1.97 / 7.50 / 8.97 | 3.92 / 19.07 / 22.02 | 9.31 / 38.49 / 43.77 | 12/12 |
| gcc-native | 1.55 / 4.04 / 5.05 | 1.64 / 5.99 / 7.12 | 3.31 / 15.88 / 18.34 | 7.52 / 30.91 / 35.83 | 12/12 |
| gcc-native-lto | 1.74 / 4.64 / 5.87 | 1.90 / 7.16 / 8.56 | 3.75 / 18.36 / 21.11 | 8.76 / 36.45 / 42.02 | 12/12 |
| clang-control | 1.37 / 3.54 / 4.46 | 1.49 / 5.43 / 6.51 | 2.84 / 13.97 / 16.34 | 6.65 / 27.82 / 32.28 | 12/12 |
| clang-lto | 1.34 / 3.44 / 4.32 | 1.45 / 5.30 / 6.31 | 2.79 / 13.70 / 15.74 | 6.57 / 27.29 / 31.02 | 12/12 |
| clang-native | 1.36 / 3.51 / 4.39 | 1.47 / 5.36 / 6.42 | 2.81 / 13.80 / 15.91 | 6.61 / 27.63 / 31.62 | 12/12 |
| clang-native-lto | 1.37 / 3.55 / 4.46 | 1.44 / 5.24 / 6.31 | 2.80 / 13.70 / 15.81 | 6.56 / 27.40 / 31.25 | 12/12 |
| rust-control | 1.51 / 4.02 / 5.50 | 1.63 / 6.10 / 8.81 | 3.18 / 15.98 / 2188.12 | 7.42 / 32.70 / 4890.03 | 12/12 |
| rust-lto | 1.51 / 4.03 / 5.50 | 1.63 / 6.10 / 8.78 | 3.19 / 16.21 / 2493.15 | 7.60 / 33.85 / 4830.82 | 12/12 |
| rust-native | 1.55 / 4.10 / 5.56 | 1.65 / 6.19 / 8.73 | 3.23 / 16.33 / 2282.19 | 7.63 / 33.76 / 4894.82 | 12/12 |
| rust-native-lto | 1.53 / 4.08 / 5.61 | 1.65 / 6.17 / 8.71 | 3.18 / 16.31 / 2186.74 | 7.59 / 33.72 / 4968.45 | 12/12 |

## NIC-to-RX with kernel moderation disabled

| Path | Profile | Load | p50 / p99 / p99.9 µs | Per-run p99.9 range µs | RX CPU % | Process CPU % | Clock read half-width max µs | Qualified / planned |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| os-unmoderated | S1 | 1× | 29.02 / 69.51 / 81.73 | 81.56–81.80 | 0.67 | 0.97 | 2.38 | 3/3 |
| os-unmoderated | S1 | 2× | 28.86 / 30.30 / 33.96 | 32.86–67.33 | 1.17 | 1.48 | 2.38 | 3/3 |
| os-unmoderated | S1 | 5× | 18.46 / 32.49 / 33.61 | 33.38–33.63 | 3.02 | 3.32 | 2.38 | 3/3 |
| os-unmoderated | S1 | 10× | 17.57 / 31.28 / 34.05 | 33.47–57.68 | 5.74 | 6.04 | 2.43 | 3/3 |
| os-unmoderated | S2 | 1× | 29.01 / 69.23 / 81.61 | 81.58–81.76 | 0.66 | 0.96 | 2.40 | 3/3 |
| os-unmoderated | S2 | 2× | 28.87 / 30.38 / 33.18 | 33.03–69.69 | 1.17 | 1.40 | 2.38 | 3/3 |
| os-unmoderated | S2 | 5× | 18.66 / 32.78 / 33.77 | 33.06–33.98 | 3.05 | 3.34 | 2.39 | 3/3 |
| os-unmoderated | S2 | 10× | 17.55 / 31.16 / 33.58 | 32.89–52.89 | 5.72 | 6.01 | 2.43 | 3/3 |
| af-xdp-unmoderated | S1 | 1× | 26.85 / 67.21 / 79.34 | 79.15–79.37 | 100.00 | 100.17 | 2.38 | 3/3 |
| af-xdp-unmoderated | S1 | 2× | 26.83 / 28.48 / 31.30 | 31.27–66.72 | 100.00 | 100.17 | 2.38 | 3/3 |
| af-xdp-unmoderated | S1 | 5× | 16.85 / 30.93 / 31.53 | 31.47–31.53 | 100.00 | 100.16 | 2.38 | 3/3 |
| af-xdp-unmoderated | S1 | 10× | 16.32 / 29.96 / 31.22 | 31.21–31.36 | 100.00 | 100.16 | 2.44 | 3/3 |
| af-xdp-unmoderated | S2 | 1× | 26.85 / 67.15 / 79.27 | 79.25–79.44 | 100.00 | 100.17 | 2.38 | 3/3 |
| af-xdp-unmoderated | S2 | 2× | 26.83 / 28.41 / 31.35 | 31.26–31.55 | 100.00 | 100.16 | 2.38 | 3/3 |
| af-xdp-unmoderated | S2 | 5× | 16.88 / 30.87 / 31.44 | 31.43–31.54 | 100.00 | 100.17 | 2.38 | 3/3 |
| af-xdp-unmoderated | S2 | 10× | 16.29 / 30.07 / 46.77 | 31.20–47.84 | 100.00 | 100.16 | 2.44 | 3/3 |
| dpdk-poll | S1 | 1× | 25.98 / 66.30 / 77.67 | 77.59–77.74 | 99.99 | 100.16 | 2.32 | 3/3 |
| dpdk-poll | S1 | 2× | 25.98 / 29.91 / 30.71 | 30.68–30.97 | 99.99 | 100.16 | 2.33 | 3/3 |
| dpdk-poll | S1 | 5× | 15.47 / 30.33 / 30.83 | 30.82–30.86 | 99.99 | 100.15 | 2.32 | 3/3 |
| dpdk-poll | S1 | 10× | 14.81 / 29.86 / 30.81 | 30.77–30.93 | 99.99 | 100.15 | 2.32 | 3/3 |
| dpdk-poll | S2 | 1× | 25.98 / 66.19 / 77.87 | 77.59–77.89 | 99.99 | 100.16 | 2.33 | 3/3 |
| dpdk-poll | S2 | 2× | 25.98 / 29.98 / 41.32 | 30.88–61.42 | 99.99 | 100.16 | 2.33 | 3/3 |
| dpdk-poll | S2 | 5× | 15.45 / 30.35 / 30.84 | 30.78–30.96 | 99.99 | 100.15 | 2.33 | 3/3 |
| dpdk-poll | S2 | 10× | 14.81 / 29.92 / 30.94 | 30.83–31.25 | 99.99 | 100.15 | 2.33 | 3/3 |

## Processor CPU and queue diagnostics

| Build | Profile / load | RX CPU % | Book CPU % | Ring high-watermark range | Mean queue wait µs | Max queue wait range µs | Qualified / planned |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| clang-control | S1-x1 | 1.00 | 100.00 | 2–3 | 0.14 | 80.18–119.14 | 3/3 |
| clang-control | S1-x10 | 3.00 | 99.41 | 16–19 | 6.39 | 106.16–254.25 | 3/3 |
| clang-control | S1-x2 | 1.78 | 99.91 | 4–4 | 0.35 | 103.20–124.87 | 3/3 |
| clang-control | S1-x5 | 2.35 | 99.91 | 9–9 | 2.26 | 91.21–166.01 | 3/3 |
| clang-control | S2-x1 | 1.00 | 99.99 | 3–3 | 0.14 | 56.81–102.36 | 3/3 |
| clang-control | S2-x10 | 3.00 | 99.91 | 23–26 | 6.41 | 106.10–201.62 | 3/3 |
| clang-control | S2-x2 | 1.78 | 100.00 | 4–7 | 0.36 | 86.32–123.63 | 3/3 |
| clang-control | S2-x5 | 2.22 | 100.13 | 11–39 | 2.33 | 92.21–264.67 | 3/3 |
| clang-lto | S1-x1 | 1.00 | 99.95 | 3–5 | 0.14 | 79.69–104.63 | 3/3 |
| clang-lto | S1-x10 | 3.00 | 99.91 | 17–17 | 6.27 | 96.08–103.79 | 3/3 |
| clang-lto | S1-x2 | 1.74 | 100.00 | 4–5 | 0.35 | 83.06–112.98 | 3/3 |
| clang-lto | S1-x5 | 2.35 | 99.91 | 9–10 | 2.20 | 86.07–116.67 | 3/3 |
| clang-lto | S2-x1 | 1.00 | 100.00 | 3–3 | 0.14 | 100.60–105.57 | 3/3 |
| clang-lto | S2-x10 | 3.00 | 99.91 | 17–18 | 6.30 | 106.86–118.27 | 3/3 |
| clang-lto | S2-x2 | 1.78 | 99.91 | 4–5 | 0.35 | 93.13–184.53 | 3/3 |
| clang-lto | S2-x5 | 2.22 | 99.91 | 9–9 | 2.29 | 81.28–100.84 | 3/3 |
| clang-native | S1-x1 | 1.00 | 100.00 | 3–3 | 0.14 | 78.24–119.92 | 3/3 |
| clang-native | S1-x10 | 3.11 | 100.35 | 17–19 | 6.37 | 101.33–107.92 | 3/3 |
| clang-native | S1-x2 | 1.78 | 99.91 | 4–5 | 0.35 | 104.54–163.56 | 3/3 |
| clang-native | S1-x5 | 2.35 | 99.91 | 9–9 | 2.26 | 95.18–194.46 | 3/3 |
| clang-native | S2-x1 | 1.04 | 100.00 | 3–3 | 0.14 | 61.68–111.23 | 3/3 |
| clang-native | S2-x10 | 3.00 | 99.91 | 17–23 | 6.35 | 111.40–117.09 | 3/3 |
| clang-native | S2-x2 | 1.82 | 99.91 | 4–4 | 0.36 | 84.75–97.78 | 3/3 |
| clang-native | S2-x5 | 2.35 | 99.91 | 9–9 | 2.31 | 80.92–118.96 | 3/3 |
| clang-native-lto | S1-x1 | 1.04 | 99.95 | 3–3 | 0.14 | 91.91–119.68 | 3/3 |
| clang-native-lto | S1-x10 | 3.00 | 99.41 | 17–38 | 6.34 | 101.26–323.58 | 3/3 |
| clang-native-lto | S1-x2 | 1.78 | 100.00 | 4–4 | 0.35 | 84.80–104.96 | 3/3 |
| clang-native-lto | S1-x5 | 2.35 | 99.67 | 8–9 | 2.25 | 145.94–254.67 | 3/3 |
| clang-native-lto | S2-x1 | 1.04 | 99.95 | 3–3 | 0.14 | 66.28–265.43 | 3/3 |
| clang-native-lto | S2-x10 | 3.00 | 99.91 | 17–19 | 6.30 | 81.55–107.71 | 3/3 |
| clang-native-lto | S2-x2 | 1.78 | 100.00 | 4–8 | 0.35 | 96.18–220.46 | 3/3 |
| clang-native-lto | S2-x5 | 2.12 | 99.91 | 9–9 | 2.30 | 82.48–110.47 | 3/3 |
| gcc-control | S1-x1 | 1.04 | 99.95 | 3–4 | 0.14 | 95.33–121.05 | 3/3 |
| gcc-control | S1-x10 | 3.00 | 99.91 | 17–22 | 6.95 | 105.82–112.57 | 3/3 |
| gcc-control | S1-x2 | 1.86 | 100.00 | 4–17 | 0.38 | 92.00–103.14 | 3/3 |
| gcc-control | S1-x5 | 2.22 | 99.91 | 8–10 | 2.43 | 93.69–118.91 | 3/3 |
| gcc-control | S2-x1 | 1.03 | 99.99 | 3–3 | 0.15 | 69.73–80.42 | 3/3 |
| gcc-control | S2-x10 | 3.00 | 99.91 | 18–20 | 6.89 | 108.54–193.75 | 3/3 |
| gcc-control | S2-x2 | 1.78 | 99.91 | 4–5 | 0.38 | 102.99–216.56 | 3/3 |
| gcc-control | S2-x5 | 2.35 | 99.91 | 9–9 | 2.53 | 96.98–100.76 | 3/3 |
| gcc-lto | S1-x1 | 1.00 | 100.00 | 3–16 | 0.16 | 71.87–86.19 | 3/3 |
| gcc-lto | S1-x10 | 3.00 | 99.91 | 17–25 | 8.91 | 115.92–124.25 | 3/3 |
| gcc-lto | S1-x2 | 1.78 | 100.00 | 4–5 | 0.48 | 90.61–169.86 | 3/3 |
| gcc-lto | S1-x5 | 2.35 | 99.91 | 9–14 | 3.10 | 95.59–187.76 | 3/3 |
| gcc-lto | S2-x1 | 1.04 | 100.00 | 3–5 | 0.16 | 66.76–93.36 | 3/3 |
| gcc-lto | S2-x10 | 3.00 | 99.41 | 17–31 | 8.93 | 126.49–130.06 | 3/3 |
| gcc-lto | S2-x2 | 1.78 | 100.00 | 4–5 | 0.48 | 84.64–200.22 | 3/3 |
| gcc-lto | S2-x5 | 2.35 | 99.91 | 9–12 | 3.23 | 99.73–242.17 | 3/3 |
| gcc-native | S1-x1 | 1.00 | 99.95 | 3–3 | 0.15 | 85.09–102.74 | 3/3 |
| gcc-native | S1-x10 | 3.00 | 99.41 | 17–19 | 7.04 | 104.74–118.22 | 3/3 |
| gcc-native | S1-x2 | 1.78 | 99.91 | 4–7 | 0.40 | 81.71–99.24 | 3/3 |
| gcc-native | S1-x5 | 2.35 | 99.91 | 9–9 | 2.58 | 86.51–147.57 | 3/3 |
| gcc-native | S2-x1 | 1.04 | 100.04 | 3–8 | 0.15 | 79.66–161.80 | 3/3 |
| gcc-native | S2-x10 | 3.00 | 99.91 | 16–30 | 7.16 | 109.17–193.51 | 3/3 |
| gcc-native | S2-x2 | 1.78 | 99.91 | 4–7 | 0.39 | 102.42–214.52 | 3/3 |
| gcc-native | S2-x5 | 2.22 | 100.13 | 9–11 | 2.69 | 95.66–269.83 | 3/3 |
| gcc-native-lto | S1-x1 | 1.04 | 99.95 | 2–7 | 0.16 | 76.89–173.42 | 3/3 |
| gcc-native-lto | S1-x10 | 3.00 | 99.91 | 18–159 | 8.43 | 128.88–515.85 | 3/3 |
| gcc-native-lto | S1-x2 | 1.78 | 99.91 | 4–4 | 0.46 | 69.06–111.18 | 3/3 |
| gcc-native-lto | S1-x5 | 2.35 | 99.91 | 9–10 | 2.99 | 96.81–229.19 | 3/3 |
| gcc-native-lto | S2-x1 | 1.04 | 99.99 | 3–3 | 0.17 | 85.50–140.69 | 3/3 |
| gcc-native-lto | S2-x10 | 3.00 | 99.91 | 17–32 | 8.43 | 117.93–123.16 | 3/3 |
| gcc-native-lto | S2-x2 | 1.86 | 100.00 | 4–4 | 0.46 | 83.65–102.99 | 3/3 |
| gcc-native-lto | S2-x5 | 2.35 | 99.67 | 9–10 | 3.09 | 91.15–106.88 | 3/3 |
| rust-control | S1-x1 | 1.00 | 100.00 | 12–14 | 0.37 | 1143.41–1453.54 | 3/3 |
| rust-control | S1-x10 | 3.00 | 99.91 | 288–320 | 23.71 | 5925.45–6368.41 | 3/3 |
| rust-control | S1-x2 | 1.78 | 100.00 | 30–35 | 1.50 | 1915.97–2082.25 | 3/3 |
| rust-control | S1-x5 | 2.35 | 99.91 | 102–107 | 8.23 | 4177.78–4283.58 | 3/3 |
| rust-control | S2-x1 | 1.00 | 100.00 | 13–16 | 0.31 | 1313.50–1599.62 | 3/3 |
| rust-control | S2-x10 | 3.00 | 99.91 | 267–295 | 22.71 | 5309.60–5921.05 | 3/3 |
| rust-control | S2-x2 | 1.78 | 100.00 | 32–37 | 1.01 | 1761.88–2009.97 | 3/3 |
| rust-control | S2-x5 | 2.35 | 99.91 | 97–103 | 7.42 | 3100.79–4102.10 | 3/3 |
| rust-lto | S1-x1 | 1.01 | 100.00 | 14–15 | 0.39 | 1372.57–1519.72 | 3/3 |
| rust-lto | S1-x10 | 3.00 | 99.91 | 290–307 | 23.75 | 5827.70–6168.71 | 3/3 |
| rust-lto | S1-x2 | 1.78 | 100.00 | 28–35 | 1.31 | 1750.97–2160.57 | 3/3 |
| rust-lto | S1-x5 | 2.35 | 99.91 | 108–113 | 8.35 | 4298.81–4607.12 | 3/3 |
| rust-lto | S2-x1 | 1.00 | 100.00 | 12–17 | 0.31 | 1219.54–1708.51 | 3/3 |
| rust-lto | S2-x10 | 3.00 | 100.41 | 268–295 | 23.43 | 5491.36–6131.61 | 3/3 |
| rust-lto | S2-x2 | 1.78 | 100.00 | 32–37 | 1.00 | 1708.11–2031.77 | 3/3 |
| rust-lto | S2-x5 | 2.35 | 100.13 | 95–107 | 7.99 | 3728.77–4262.66 | 3/3 |
| rust-native | S1-x1 | 1.04 | 100.00 | 14–15 | 0.36 | 1394.39–1467.69 | 3/3 |
| rust-native | S1-x10 | 3.00 | 100.35 | 279–294 | 23.61 | 5628.19–5868.31 | 3/3 |
| rust-native | S1-x2 | 1.86 | 100.00 | 33–34 | 1.44 | 1816.37–1933.02 | 3/3 |
| rust-native | S1-x5 | 2.35 | 100.14 | 96–100 | 8.30 | 3889.99–4022.63 | 3/3 |
| rust-native | S2-x1 | 1.04 | 99.99 | 11–15 | 0.31 | 1112.52–1545.31 | 3/3 |
| rust-native | S2-x10 | 3.11 | 99.91 | 267–276 | 22.94 | 5373.74–5721.44 | 3/3 |
| rust-native | S2-x2 | 1.86 | 99.91 | 32–33 | 0.96 | 1821.28–1896.42 | 3/3 |
| rust-native | S2-x5 | 2.35 | 100.14 | 101–101 | 7.86 | 3622.29–4088.45 | 3/3 |
| rust-native-lto | S1-x1 | 1.00 | 99.95 | 13–16 | 0.39 | 1319.18–1653.89 | 3/3 |
| rust-native-lto | S1-x10 | 3.00 | 99.91 | 282–299 | 22.87 | 5616.46–5951.97 | 3/3 |
| rust-native-lto | S1-x2 | 1.78 | 100.00 | 33–40 | 1.47 | 1925.63–2010.50 | 3/3 |
| rust-native-lto | S1-x5 | 2.35 | 100.14 | 97–115 | 8.04 | 3841.66–4608.34 | 3/3 |
| rust-native-lto | S2-x1 | 1.04 | 100.00 | 14–31 | 0.31 | 1408.21–1459.03 | 3/3 |
| rust-native-lto | S2-x10 | 3.00 | 99.91 | 266–291 | 23.07 | 5397.14–5997.51 | 3/3 |
| rust-native-lto | S2-x2 | 1.86 | 100.00 | 32–34 | 0.97 | 1756.26–1862.97 | 3/3 |
| rust-native-lto | S2-x5 | 2.35 | 100.13 | 96–99 | 7.41 | 3351.94–3872.34 | 3/3 |

## Sender timing diagnostics (all primary attempts)

Rate error and elapsed stretch refer to nominal targets; deadline shifts refer to the commanded schedule. Packet jitter below is maximum application deadline lateness, not a hardware TX-jitter distribution. No timing value rejects a run.

| Matrix | Build / path | Profile / nominal load | Commanded speed | Achieved Mbps range | Max rate error % | Max target stretch % | Median deadline shifts ms | Max packet lateness µs |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Processor | clang-control | S1-x1 | 1× | 9.1862–9.1931 | 0.197 | 0.197 | 44.171 | 1503.950 |
| Processor | clang-control | S1-x10 | 10.15× | 91.7148–92.1679 | 0.357 | 0.359 | 33.440 | 1817.810 |
| Processor | clang-control | S1-x2 | 2× | 18.3455–18.3539 | 0.343 | 0.345 | 36.538 | 1658.702 |
| Processor | clang-control | S1-x5 | 5.05× | 46.0571–46.1156 | 0.204 | 0.000 | 39.171 | 1514.234 |
| Processor | clang-control | S2-x1 | 1× | 9.1794–9.1911 | 0.239 | 0.240 | 35.100 | 1486.426 |
| Processor | clang-control | S2-x10 | 10.15× | 91.4541–92.0684 | 0.608 | 0.612 | 34.791 | 1656.330 |
| Processor | clang-control | S2-x2 | 2× | 18.2943–18.3483 | 0.590 | 0.592 | 39.575 | 2293.101 |
| Processor | clang-control | S2-x5 | 5.05× | 45.9381–46.1918 | 0.402 | 0.150 | 36.034 | 1150.173 |
| Processor | clang-lto | S1-x1 | 1× | 9.1823–9.1911 | 0.240 | 0.240 | 38.578 | 1487.890 |
| Processor | clang-lto | S1-x10 | 10.15× | 91.8720–92.1644 | 0.186 | 0.187 | 32.197 | 596.851 |
| Processor | clang-lto | S1-x2 | 2× | 18.3299–18.3536 | 0.428 | 0.430 | 36.594 | 3981.119 |
| Processor | clang-lto | S1-x5 | 5.05× | 45.9242–46.0910 | 0.212 | 0.213 | 41.191 | 1622.279 |
| Processor | clang-lto | S2-x1 | 1× | 9.1814–9.1834 | 0.217 | 0.218 | 49.772 | 3968.941 |
| Processor | clang-lto | S2-x10 | 10.15× | 91.7244–92.2167 | 0.315 | 0.316 | 33.199 | 812.481 |
| Processor | clang-lto | S2-x2 | 2× | 18.3264–18.3385 | 0.415 | 0.417 | 42.236 | 1530.748 |
| Processor | clang-lto | S2-x5 | 5.05× | 45.9889–46.0705 | 0.138 | 0.039 | 40.760 | 837.508 |
| Processor | clang-native | S1-x1 | 1× | 9.1791–9.1920 | 0.275 | 0.275 | 41.993 | 3521.899 |
| Processor | clang-native | S1-x10 | 10.15× | 91.9291–92.1793 | 0.147 | 0.125 | 34.063 | 541.810 |
| Processor | clang-native | S1-x2 | 2× | 18.3221–18.3591 | 0.471 | 0.473 | 44.421 | 1103.555 |
| Processor | clang-native | S1-x5 | 5.05× | 45.9189–46.0855 | 0.224 | 0.224 | 39.935 | 808.676 |
| Processor | clang-native | S2-x1 | 1× | 9.1783–9.1915 | 0.252 | 0.252 | 47.131 | 7947.823 |
| Processor | clang-native | S2-x10 | 10.15× | 91.5509–91.8366 | 0.503 | 0.506 | 42.994 | 1542.119 |
| Processor | clang-native | S2-x2 | 2× | 18.3100–18.3400 | 0.504 | 0.506 | 52.903 | 1454.135 |
| Processor | clang-native | S2-x5 | 5.05× | 46.0045–46.0774 | 0.153 | 0.005 | 39.012 | 721.412 |
| Processor | clang-native-lto | S1-x1 | 1× | 9.1847–9.1946 | 0.214 | 0.214 | 41.345 | 3578.629 |
| Processor | clang-native-lto | S1-x10 | 10.15× | 91.6737–92.1916 | 0.402 | 0.403 | 30.603 | 657.141 |
| Processor | clang-native-lto | S1-x2 | 2× | 18.3157–18.3552 | 0.505 | 0.508 | 46.437 | 739.094 |
| Processor | clang-native-lto | S1-x5 | 5.05× | 45.9947–46.1186 | 0.210 | 0.059 | 39.634 | 1517.843 |
| Processor | clang-native-lto | S2-x1 | 1× | 9.1764–9.1888 | 0.272 | 0.273 | 44.873 | 1648.985 |
| Processor | clang-native-lto | S2-x10 | 10.15× | 91.6095–92.0643 | 0.440 | 0.442 | 37.011 | 1138.483 |
| Processor | clang-native-lto | S2-x2 | 2× | 18.3368–18.3568 | 0.359 | 0.360 | 37.536 | 1532.548 |
| Processor | clang-native-lto | S2-x5 | 5.05× | 46.0679–46.0734 | 0.144 | 0.000 | 39.628 | 1508.297 |
| Processor | gcc-control | S1-x1 | 1× | 9.1853–9.1921 | 0.207 | 0.207 | 35.009 | 4002.093 |
| Processor | gcc-control | S1-x10 | 10.15× | 91.8734–92.1368 | 0.185 | 0.185 | 37.873 | 1396.009 |
| Processor | gcc-control | S1-x2 | 2× | 18.3429–18.3569 | 0.358 | 0.359 | 39.953 | 977.012 |
| Processor | gcc-control | S1-x5 | 5.05× | 45.8864–46.1167 | 0.294 | 0.295 | 48.854 | 1679.396 |
| Processor | gcc-control | S2-x1 | 1× | 9.1784–9.1884 | 0.249 | 0.250 | 36.336 | 1492.709 |
| Processor | gcc-control | S2-x10 | 10.15× | 91.7563–92.1054 | 0.280 | 0.281 | 32.411 | 684.858 |
| Processor | gcc-control | S2-x2 | 2× | 18.3129–18.3522 | 0.488 | 0.491 | 44.569 | 1539.418 |
| Processor | gcc-control | S2-x5 | 5.05× | 46.0376–46.0954 | 0.192 | 0.000 | 39.920 | 1494.261 |
| Processor | gcc-lto | S1-x1 | 1× | 9.1816–9.1896 | 0.247 | 0.247 | 44.426 | 2113.677 |
| Processor | gcc-lto | S1-x10 | 10.15× | 92.0681–92.1832 | 0.152 | 0.000 | 32.640 | 700.406 |
| Processor | gcc-lto | S1-x2 | 2× | 18.3426–18.3571 | 0.359 | 0.360 | 36.516 | 1539.027 |
| Processor | gcc-lto | S1-x5 | 5.05× | 45.9189–46.0843 | 0.224 | 0.224 | 55.761 | 1492.238 |
| Processor | gcc-lto | S2-x1 | 1× | 9.1825–9.1859 | 0.205 | 0.206 | 41.565 | 4092.995 |
| Processor | gcc-lto | S2-x10 | 10.15× | 91.8371–91.9311 | 0.192 | 0.193 | 36.711 | 1548.417 |
| Processor | gcc-lto | S2-x2 | 2× | 18.3096–18.3344 | 0.506 | 0.509 | 57.257 | 1496.297 |
| Processor | gcc-lto | S2-x5 | 5.05× | 45.8649–46.1119 | 0.309 | 0.310 | 49.873 | 1501.789 |
| Processor | gcc-native | S1-x1 | 1× | 9.1802–9.1895 | 0.263 | 0.263 | 43.118 | 3735.284 |
| Processor | gcc-native | S1-x10 | 10.15× | 91.4058–92.0815 | 0.693 | 0.698 | 43.270 | 583.678 |
| Processor | gcc-native | S1-x2 | 2× | 18.3130–18.3563 | 0.520 | 0.523 | 39.784 | 1451.245 |
| Processor | gcc-native | S1-x5 | 5.05× | 45.9059–46.0705 | 0.252 | 0.253 | 41.138 | 4011.938 |
| Processor | gcc-native | S2-x1 | 1× | 9.1823–9.1881 | 0.208 | 0.208 | 45.776 | 1490.589 |
| Processor | gcc-native | S2-x10 | 10.15× | 91.5376–92.0858 | 0.518 | 0.520 | 33.216 | 744.182 |
| Processor | gcc-native | S2-x2 | 2× | 18.3106–18.3423 | 0.501 | 0.504 | 46.889 | 1570.759 |
| Processor | gcc-native | S2-x5 | 5.05× | 45.9491–46.0691 | 0.135 | 0.126 | 44.811 | 851.313 |
| Processor | gcc-native-lto | S1-x1 | 1× | 9.1877–9.1948 | 0.181 | 0.181 | 40.248 | 3651.142 |
| Processor | gcc-native-lto | S1-x10 | 10.15× | 92.0885–92.1440 | 0.109 | 0.000 | 32.749 | 986.353 |
| Processor | gcc-native-lto | S1-x2 | 2× | 18.3477–18.3595 | 0.332 | 0.333 | 35.094 | 1523.787 |
| Processor | gcc-native-lto | S1-x5 | 5.05× | 45.9640–46.0926 | 0.154 | 0.126 | 43.372 | 726.553 |
| Processor | gcc-native-lto | S2-x1 | 1× | 9.1839–9.1883 | 0.190 | 0.190 | 37.261 | 1627.390 |
| Processor | gcc-native-lto | S2-x10 | 10.15× | 91.9649–92.1754 | 0.175 | 0.053 | 32.742 | 1016.094 |
| Processor | gcc-native-lto | S2-x2 | 2× | 18.3360–18.3575 | 0.363 | 0.364 | 38.895 | 1671.332 |
| Processor | gcc-native-lto | S2-x5 | 5.05× | 45.9692–46.0810 | 0.161 | 0.082 | 39.131 | 1003.073 |
| Processor | rust-control | S1-x1 | 1× | 9.1849–9.1922 | 0.212 | 0.212 | 42.947 | 3511.997 |
| Processor | rust-control | S1-x10 | 10.15× | 91.9954–92.1529 | 0.119 | 0.052 | 32.874 | 827.119 |
| Processor | rust-control | S1-x2 | 2× | 18.3427–18.3607 | 0.359 | 0.360 | 39.273 | 1595.231 |
| Processor | rust-control | S1-x5 | 5.05× | 45.9248–46.1084 | 0.211 | 0.211 | 48.500 | 1080.640 |
| Processor | rust-control | S2-x1 | 1× | 9.1801–9.1876 | 0.231 | 0.232 | 49.708 | 3968.621 |
| Processor | rust-control | S2-x10 | 10.15× | 91.6142–92.0790 | 0.434 | 0.436 | 36.691 | 1556.334 |
| Processor | rust-control | S2-x2 | 2× | 18.3101–18.3483 | 0.504 | 0.506 | 42.530 | 1515.187 |
| Processor | rust-control | S2-x5 | 5.05× | 45.8579–46.0739 | 0.324 | 0.325 | 56.463 | 3521.674 |
| Processor | rust-lto | S1-x1 | 1× | 9.1750–9.1884 | 0.319 | 0.320 | 51.525 | 3935.691 |
| Processor | rust-lto | S1-x10 | 10.15× | 91.7322–92.2310 | 0.338 | 0.340 | 30.600 | 906.177 |
| Processor | rust-lto | S1-x2 | 2× | 18.3344–18.3524 | 0.404 | 0.405 | 41.869 | 4039.580 |
| Processor | rust-lto | S1-x5 | 5.05× | 45.9030–46.1052 | 0.258 | 0.259 | 53.390 | 1525.607 |
| Processor | rust-lto | S2-x1 | 1× | 9.1752–9.1894 | 0.284 | 0.285 | 34.229 | 2176.949 |
| Processor | rust-lto | S2-x10 | 10.15× | 91.9585–92.1521 | 0.150 | 0.061 | 31.929 | 1304.277 |
| Processor | rust-lto | S2-x2 | 2× | 18.3294–18.3327 | 0.399 | 0.400 | 45.958 | 3573.297 |
| Processor | rust-lto | S2-x5 | 5.05× | 45.9110–46.0757 | 0.209 | 0.209 | 42.953 | 1493.235 |
| Processor | rust-native | S1-x1 | 1× | 9.1885–9.1924 | 0.172 | 0.172 | 36.861 | 1527.670 |
| Processor | rust-native | S1-x10 | 10.15× | 92.0527–92.1293 | 0.093 | 0.000 | 32.266 | 765.169 |
| Processor | rust-native | S1-x2 | 2× | 18.3130–18.3519 | 0.520 | 0.523 | 46.991 | 1566.939 |
| Processor | rust-native | S1-x5 | 5.05× | 46.1036–46.1496 | 0.278 | 0.000 | 36.477 | 798.895 |
| Processor | rust-native | S2-x1 | 1× | 9.1818–9.1874 | 0.213 | 0.214 | 42.281 | 3963.271 |
| Processor | rust-native | S2-x10 | 10.15× | 91.4636–91.8367 | 0.598 | 0.602 | 45.771 | 1151.152 |
| Processor | rust-native | S2-x2 | 2× | 18.3130–18.3494 | 0.488 | 0.491 | 36.944 | 814.146 |
| Processor | rust-native | S2-x5 | 5.05× | 46.0943–46.0967 | 0.195 | 0.000 | 37.175 | 712.165 |
| Processor | rust-native-lto | S1-x1 | 1× | 9.1795–9.1899 | 0.270 | 0.271 | 56.823 | 1554.391 |
| Processor | rust-native-lto | S1-x10 | 10.15× | 91.7151–92.2438 | 0.357 | 0.358 | 41.930 | 1902.116 |
| Processor | rust-native-lto | S1-x2 | 2× | 18.3372–18.3487 | 0.389 | 0.390 | 41.380 | 2192.617 |
| Processor | rust-native-lto | S1-x5 | 5.05× | 45.9659–46.0797 | 0.126 | 0.122 | 41.377 | 760.859 |
| Processor | rust-native-lto | S2-x1 | 1× | 9.1806–9.1880 | 0.226 | 0.227 | 41.395 | 3920.010 |
| Processor | rust-native-lto | S2-x10 | 10.15× | 91.6365–92.0520 | 0.410 | 0.412 | 38.908 | 1522.838 |
| Processor | rust-native-lto | S2-x2 | 2× | 18.3085–18.3443 | 0.512 | 0.515 | 42.057 | 1508.917 |
| Processor | rust-native-lto | S2-x5 | 5.05× | 45.9193–46.0339 | 0.191 | 0.191 | 43.797 | 4622.645 |
| NIC-to-RX | af-xdp-unmoderated | S1-x1 | 1× | 9.1794–9.1940 | 0.271 | 0.272 | 31.391 | 3869.648 |
| NIC-to-RX | af-xdp-unmoderated | S1-x10 | 10.15× | 92.0213–92.1888 | 0.158 | 0.024 | 31.705 | 554.520 |
| NIC-to-RX | af-xdp-unmoderated | S1-x2 | 2× | 18.2941–18.3539 | 0.623 | 0.627 | 37.543 | 1015.103 |
| NIC-to-RX | af-xdp-unmoderated | S1-x5 | 5.05× | 46.0188–46.0685 | 0.101 | 0.007 | 42.942 | 1518.375 |
| NIC-to-RX | af-xdp-unmoderated | S2-x1 | 1× | 9.1729–9.1890 | 0.310 | 0.311 | 55.369 | 1636.513 |
| NIC-to-RX | af-xdp-unmoderated | S2-x10 | 10.15× | 91.5777–91.8468 | 0.474 | 0.476 | 39.744 | 744.121 |
| NIC-to-RX | af-xdp-unmoderated | S2-x2 | 2× | 18.3231–18.3403 | 0.433 | 0.435 | 39.992 | 4107.812 |
| NIC-to-RX | af-xdp-unmoderated | S2-x5 | 5.05× | 45.8859–46.0374 | 0.263 | 0.264 | 48.653 | 4002.113 |
| NIC-to-RX | dpdk-poll | S1-x1 | 1× | 9.1831–9.1871 | 0.231 | 0.231 | 49.727 | 3939.140 |
| NIC-to-RX | dpdk-poll | S1-x10 | 10.15× | 91.9392–92.1340 | 0.113 | 0.114 | 34.769 | 913.317 |
| NIC-to-RX | dpdk-poll | S1-x2 | 2× | 18.3297–18.3512 | 0.429 | 0.431 | 36.461 | 3997.419 |
| NIC-to-RX | dpdk-poll | S1-x5 | 5.05× | 45.8628–46.1029 | 0.346 | 0.347 | 45.505 | 928.615 |
| NIC-to-RX | dpdk-poll | S2-x1 | 1× | 9.1789–9.1868 | 0.244 | 0.244 | 55.053 | 1529.150 |
| NIC-to-RX | dpdk-poll | S2-x10 | 10.15× | 91.8389–91.9433 | 0.190 | 0.191 | 37.087 | 1540.395 |
| NIC-to-RX | dpdk-poll | S2-x2 | 2× | 18.2947–18.3466 | 0.587 | 0.591 | 45.316 | 1534.478 |
| NIC-to-RX | dpdk-poll | S2-x5 | 5.05× | 45.9924–46.1161 | 0.237 | 0.032 | 37.663 | 811.533 |
| NIC-to-RX | os-unmoderated | S1-x1 | 1× | 9.1803–9.1916 | 0.261 | 0.262 | 35.720 | 1407.547 |
| NIC-to-RX | os-unmoderated | S1-x10 | 10.15× | 91.3001–92.2313 | 0.808 | 0.814 | 32.567 | 873.645 |
| NIC-to-RX | os-unmoderated | S1-x2 | 2× | 18.3078–18.3518 | 0.548 | 0.552 | 50.982 | 1519.197 |
| NIC-to-RX | os-unmoderated | S1-x5 | 5.05× | 46.0364–46.1164 | 0.205 | 0.000 | 40.995 | 1022.774 |
| NIC-to-RX | os-unmoderated | S2-x1 | 1× | 9.1816–9.1888 | 0.215 | 0.216 | 48.528 | 1571.881 |
| NIC-to-RX | os-unmoderated | S2-x10 | 10.15× | 91.8555–92.0689 | 0.172 | 0.172 | 33.466 | 1048.175 |
| NIC-to-RX | os-unmoderated | S2-x2 | 2× | 18.3030–18.3440 | 0.542 | 0.546 | 46.751 | 4009.639 |
| NIC-to-RX | os-unmoderated | S2-x5 | 5.05× | 45.8481–46.1378 | 0.345 | 0.346 | 46.423 | 685.283 |

## Loss and receive-error counters (all attempts)

These counters have different scopes. Sequence errors and target counts check feed integrity; interface/device errors are diagnostics and can occur without missing target packets. Unsupported counters are absent rather than assumed zero.

| Matrix | Build / path | Profile / load | Counter totals |
| --- | --- | --- | --- |
| Processor | clang-control | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-control | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | clang-native-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-control | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | gcc-native-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-control | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S1-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S1-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S1-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S1-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S2-x1 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S2-x10 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S2-x2 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| Processor | rust-native-lto | S2-x5 | kernel_dropped_packets=0, missing_messages=0, ring_dropped_packets=0, sequence_errors=0, truncated_packets=0 |
| NIC-to-RX | af-xdp-unmoderated | S1-x1 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S1-x10 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S1-x2 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S1-x5 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S2-x1 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S2-x10 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S2-x2 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | af-xdp-unmoderated | S2-x5 | rx_dropped=0, rx_invalid_descs=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S1-x1 | ierrors=4, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S1-x10 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S1-x2 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S1-x5 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S2-x1 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S2-x10 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S2-x2 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | dpdk-poll | S2-x5 | ierrors=0, imissed=0, rx_nombuf=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S1-x1 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S1-x10 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S1-x2 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S1-x5 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S2-x1 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S2-x10 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S2-x2 | rx_dropped=0, sequence_errors=0 |
| NIC-to-RX | os-unmoderated | S2-x5 | rx_dropped=0, sequence_errors=0 |

## Incomplete or unqualified primary attempts

No unqualified primary attempts.
