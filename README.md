# Low-Latency Hands-On: C++ and Rust Market Data Benchmarks

An open-source C++20 and Rust market-data processor and a repeatable Linux
latency benchmark lab. It builds L2 order books and L1 bid/ask/last state from
Cboe PITCH-style UDP multicast traffic. Experiments compare application
processing and, separately, NIC-to-RX ingestion through Linux UDP sockets,
AF_XDP zero-copy and DPDK, reporting latency tails, packet loss and CPU cost.

## Measured findings

Results from 16–22 November 2026:

| Finding | What the experiments establish | Evidence |
| --- | --- | --- |
| **A benchmark lab for evaluating changes.** | Frozen workloads, controlled CPU placement, repeated trials, source/input hashes and independent wire-oracle checks make optimizations inspectable. Correctness, loss and latency are checked together. | [Methods and runners](benchmark/README.md) |
| **C++ and Rust achieve similar low-load application latency.** | In the 16 November combined variants, median per-run p50 is **1.35–1.52 µs** and p99.9 **3.57–4.56 µs**. At this load, Rust is close to GCC C++; Clang C++ has lower tails. Higher-load tails differ in the headroom study below. | [C++/Rust results and controls](benchmark/README.md#native-ring-and-quantity-comparison-2026-11-16) |
| **Tuned Linux sockets are competitive with AF_XDP and DPDK at this load.** | Observed NIC-to-RX medians differ by only **about 2–3 µs**. Polling AF_XDP/DPDK occupy **~100% of an RX core**, versus **~0.7%** for the blocking socket RX thread. | [OS vs AF_XDP vs DPDK](docs/articles/nic-to-rx.md) |
| **Interrupt moderation materially changes the tail.** | Disabling adaptive moderation moves socket p99.9 from **~132 to ~82 µs** and AF_XDP from **~129 to ~80 µs**, close to scalar DPDK's **~78 µs**. Values are S1 medians across three repetitions. | [Ingest-time tables](#ingest-time-research-nic-to-rx) |
| **Compiler flags need measurement.** | GCC full LTO worsens median per-run p99.9 by **25–27%**; Clang ThinLTO improves it by **2–4%** across eight profile/load points. Native targeting and combinations give mixed results. | [Flags and headroom report](docs/experiments/2026-11-21-headroom-results.md) |
| **Optimization gains depend on context and need not combine.** | Rust's quantity-only gain did not survive combining it with ring changes. A separate decoder microbenchmark reversed its result when message order changed. | [Combined changes](benchmark/README.md#native-ring-and-quantity-comparison-2026-11-16), [decoder ordering](docs/experiments/2026-11-14-decoder-breakdown.md) |

The receiver comparisons use synthetic 503-stock workloads on a Ryzen 9 9950X,
with a 1 Gbps link. Earlier studies use about 9.2 Mbps offered payload load; the
new headroom study tests nominal 1×/2×/5×/10× speeds, about 9.2–92 Mbps average
payload load, keeping the update and packet counts fixed. Application timings are
**RX-to-L1 decision**; ingestion timings are **NIC-to-RX**, measured in separate
experiments; the decoder result is a separate local WSL2 microbenchmark.
RX CPU percentages exclude IRQ/softirq work elsewhere. Clock-read
half-width reaches 2.435 µs across these ingestion studies, so a small median difference
is not a precisely isolated speedup. This establishes useful configurations and
tradeoffs, without a universal language/API ranking or a throughput limit.

[Machine-readable findings and evidence](docs/research-findings.json) link each
conclusion to its data, timing boundary and limitations. Detailed tables below
retain per-profile results, repetition ranges and unresolved interface errors.

[Measured findings](#measured-findings) · [Run locally](#build-and-run) ·
[Application latency](#measured-application-latency) ·
[Compiler flags and headroom](#compiler-flags-and-load-headroom) ·
[Ingest time research](#ingest-time-research-nic-to-rx) ·
[Experiments](docs/experiments/README.md) · [AI-assisted development](#ai-assisted-development) ·
[External comparisons](docs/comparisons.md)

## From feed to market state

**PITCH** is Cboe's binary market-data protocol. **L2**, or market depth,
aggregates outstanding buy and sell quantities at each price. **L1** summarizes
the best bid, best ask and last trade. **UDP multicast** sends a stream to a
network group that multiple receivers can subscribe to.

Three programs make the experiments repeatable:

1. `prepare_feed` creates a deterministic synthetic PITCH workload, a packet
   capture (PCAP) with scheduled send times, and an expected final L2 book.
2. `play_feed` preloads it and sends the packets over multicast. Delayed sends
   stretch the schedule; achieved rate and schedule slip are reported.
3. `processor_cpp` or `processor_rust` receives whole packets, decodes messages,
   updates L2/trades/metadata and decides whether L1 changed.

Both receivers use Linux sockets and two threads. A bounded
single-producer/single-consumer queue transfers packet ownership from reception
to one book-owning thread. Queue and timing storage are allocated before RX;
book-node allocations remain inside the timed work. Overflow drops the new
packet, preserving unread data. Benchmarks stop on loss. Independent wire
reconstruction checks final L1/L2 state and decision counts in the published matrices.

The receivers cover [U.S. equities multicast PITCH](docs/pitch-l1.md); the
synthetic generator exercises a smaller subset. Optional
[gap retransmission and snapshot recovery](docs/recovery.md) and a
[market monitor](monitoring/README.md) are implemented in both languages and
stay disabled in benchmark comparisons. Separate RX probes compare stock Linux
sockets, native AF_XDP zero-copy and scalar DPDK with NIC hardware timestamps.
Their [ingest-time results](#ingest-time-research-nic-to-rx) measure reception;
the full C++/Rust book processors continue to use sockets.

## Measured application latency

**p50** is the median; **p99** and **p99.9** are the times within which 99% and
99.9% of sampled updates finish. They describe the tail, not a worst-case bound.
Each run uses nearest-rank percentiles; summaries take the median of three
per-run percentiles, without pooling samples.

![Application latency: GCC C++, Clang C++ and Rust, p50/p99/p99.9](docs/images/application-latency.svg)

*16 November 2026, S1 combined variant. Bars show medians; whiskers show the full
three-run range. [JSON](docs/experiments/2026-11-16-ring-quantity-ryzen-results.json),
[CSV](docs/experiments/2026-11-16-ring-quantity-ryzen-results.csv).
Timing: `CLOCK_MONOTONIC` immediately after successful `recvmsg` return through
each message's L1 emit/no-update decision, including queue wait, decoding,
state updates and earlier messages in the same packet.*

The receiver was a Ryzen 9 9950X, Debian 13 / Linux 6.12.117, with 1 Gbps r8169
Ethernet; a separate EPYC 7742 sent the stream. RX CPU 2 and book CPU 3 share L3.
Affinity was verified, but cores were not isolated from OS work. Builds were
GCC 14.2 O3, Clang 19.1 O3 and Rust 1.99.1 release, without native targeting
or cross-crate LTO. Rust's `lto=false` control retains local ThinLTO. Containers and keyed hashing differ between languages, so this compares
implementations and toolchains rather than isolating a language effect.

Both profiles use seed 44, 503 symbols, 30,180 initialization adds and 1,000,000
measured updates. S1 uses 8 Mbps background / 20 Mbps peak, with 10 ms bursts
every 100 ms; S2 uses 25 ms every 250 ms. Rates count PITCH UDP payload bits.
The cycle average is 9.2 Mbps; this limited offered load does not establish
capacity. Activity is synthetic, not fitted to real exchange traffic.

The 16 November study validated 54 new trials covering ring-only, quantity-only and
combined changes, reusing 18 earlier controls after runtime-source checks.
The chart selects the combined variant implemented in current source. The
[earlier 503-stock table](docs/experiments/2026-11-16-sp500.md) is the pre-change
control. Historical L2-only timings use a different endpoint and stay separate.

## Compiler flags and load headroom

**360 fresh primary trials:** 288 processor and 72 OS/AF_XDP/DPDK NIC-to-RX
measurements, all with complete target-feed counts and no detected feed loss.
Each nominal 1×/2×/5×/10× speed replays the **same one million updates and 128,774
packets**, with three repetitions per point. The processor matrix crosses GCC,
Clang and Rust with control, LTO, native targeting and both flags; RX-only builds
remain fixed. Actual achieved rates and sender slip are retained without timing
rejection; the report identifies the calibrated commanded schedules separately.

At nominal 10×, C++ control p99.9 is **~32–35 µs**, while Rust control
reaches **~4.9–5.2 ms**, despite similar p50/p99 and exact final-state agreement.
The Rust tail mechanism remains unresolved; these are implementation-specific
observations. Ingestion p50 differs by only **~1–3 µs**, with polling paths using
**~100% RX CPU**, versus **~0.7–5.7%** for sockets over the tested load range.
Tail benefits vary, and this sweep does not establish maximum capacity.

[Full report: compiler effects, headroom tables and interpretation](docs/experiments/2026-11-21-headroom-results.md) ·
[Protocol](docs/experiments/2026-11-21-headroom-protocol.md) ·
[Processor JSON](docs/experiments/2026-11-21-headroom-processor-results.json) ·
[NIC-to-RX JSON](docs/experiments/2026-11-21-headroom-ingestion-results.json)

## Ingest time research: NIC to RX

How much time passes between the NIC timestamping a packet and userspace
receiving it? The [core ingestion article](docs/articles/nic-to-rx.md) compares
three working receive paths with a common timing contract: hardware RX timestamp
to the first `CLOCK_MONOTONIC` read after `recvmsg()`, AF_XDP RX-ring acquisition,
or `rte_eth_rx_burst()`. Each receive operation returns at most one packet.

**21 November 2026:** 30 fresh trials cover two frozen 503-stock workloads,
three repetitions and five receive configurations. All have complete target-feed
counts and hardware timestamps: 128,774 packets and 1,030,205 PITCH messages per
run, including initialization and controls. These RX-only probes do not update
an order book. Their per-packet percentiles cannot be added to the per-message
application percentiles above to obtain NIC-to-L1 latency.

The receiver is a Ryzen 9 9950X with an Intel X550T, Debian 13 / Linux
6.12.117. The NIC negotiates **1 Gbps full duplex**, despite its 10GbE capability;
actual offered payload rate is about 9.2 Mbps. All probes use GCC 14.2 O2,
one hardware RX queue and fixed RX/IRQ/clock-reader placement. AF_XDP uses
verified native zero-copy with conditional FILL wakeups; the timestamped DPDK
configuration uses scalar RX. Experimental, reversible ixgbe instrumentation
exposes bypass timestamps; the socket path uses the stock driver.

The tables show **S1**, medians of three per-run nearest-rank percentiles.
Latency is **µs**; RX CPU is percent of one core. S2, repetition ranges, process
CPU, achieved rates and all per-trial data are in the article.

**Baseline: adaptive interrupt moderation for kernel paths; polling for DPDK.**

| Receive path | p50 | p99 | p99.9 | RX CPU | Detected feed loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| OS socket | 29.1 | 123.5 | 131.9 | 0.64% | 0 |
| AF_XDP zero-copy | 26.9 | 118.7 | 128.8 | ~100% | 0 |
| DPDK scalar RX | 26.0 | 66.0 | 77.9 | ~100% | 0 |

**Tuning experiment: kernel RX interrupt moderation disabled.**

| Receive path | p50 | p99 | p99.9 | RX CPU | Detected feed loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| OS socket | 29.0 | 69.4 | 81.8 | 0.66% | 0 |
| AF_XDP zero-copy | 26.8 | 66.9 | 79.5 | ~100% | 0 |

At this load, disabling moderation brings socket and AF_XDP tails close to the
DPDK result. The blocking socket RX thread uses much less CPU than the polling
receivers. RX/process accounting excludes IRQ/softirq work on other CPUs, so
it is not total machine CPU cost. Clock-read half-width reaches 2.385 µs;
the few-microsecond median gaps do not isolate an API advantage.

Zero detected target-feed loss does not qualify an error-free link: diagnostics
record six interface-wide kernel RX length errors and one DPDK RX error, with
unestablished cause. Exact physical-wire calibration, maximum throughput and
NIC-to-L1 remain unmeasured. These are configuration/workload results rather
than a universal API ranking.

[Read the article](docs/articles/nic-to-rx.md) ·
[Reproduction and reversible patches](docs/articles/nic-to-rx-reproduction.md) ·
[Per-trial JSON](docs/articles/nic-to-rx-results.json) ·
[CSV](docs/articles/nic-to-rx-results.csv)

## Experiments that changed the interpretation

![Historical decoder experiment: gains and regressions depend on message order](docs/images/decoder-ordering.svg)

*The [14 November decoder study](docs/experiments/2026-11-14-decoder-breakdown.md)
compares a bulk-copy packed decoder against a byte decoder, keeping the same
five order layouts and backing bytes. Values are changes in medians of nine
paired batch-average decode times, not message latency percentiles. This was
an i9-13900K / WSL2 / GCC 12.2 microbenchmark, not a network receiver result
or a measurement of today's zero-copy decoder. [JSON](docs/experiments/2026-11-14-decoder-breakdown-results.json).*

Message order alone changed packed decoding from 21.5% slower to 19.8% faster.
The full report retains near-parity cases, regressions and a separate diagnostic;
branch-prediction effects are an interpretation, without hardware-counter proof.

The [native ring/quantity study](benchmark/README.md#native-ring-and-quantity-comparison-2026-11-16)
found a small Rust quantity-only gain that did not survive combining the changes.
Its earlier controls were not interleaved with new trials, limiting interpretation
of small differences. [Affinity](docs/experiments/2026-11-12-cpu-affinity.md)
and [SipHash hardening](docs/experiments/2026-11-13-siphash.md) are earlier studies:
they inform design choices without supplying current-source latency claims.

[External references](docs/comparisons.md) include LMAX Disruptor, Aeron, DPDK
and published ITCH/order-book benchmarks. Their handoff, round-trip, forwarding
and batch-processing boundaries differ. No defensible direct latency comparison
was found; they inform architecture and experimental methods.

## AI-assisted development

Codex researched techniques, implemented changes, tested them and ran benchmarks;
the engineer directed scope and reviewed conclusions. This attribution is
maintainer-confirmed. The linked artifacts establish the experiments, rather
than independently documenting every human/agent interaction.

Two episodes show the division of work. The decoder investigation extended
paired tests, checked decoded fields and inspected compiler output; contradictory
ordering results prevented a blanket speedup claim. The ring/quantity study
measured each change separately and together, checked final state against wire
oracles, and retained mixed and negative outcomes. The engineer chose to reuse
the earlier validated controls, and that limitation stays explicit.

AI accelerated exploration and implementation; architecture, correctness and
interpretation remain the engineer's responsibility. [Evidence and attribution](docs/development.md).

## Build and run

Linux, CMake 3.20+, a C++20 compiler and Python 3 are sufficient for the core:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
ctest --test-dir build --output-on-failure
```

For Rust, install a toolchain and run `python3 benchmark/build_rust.py`.
Dependencies are pinned in `Cargo.lock`. [Usage](docs/usage.md) includes Rust tests
and a complete two-terminal loopback example. Network tests require multicast
sockets; offline-only tests use `ctest --test-dir build -LE network --output-on-failure`.
Run the network label separately where sockets are allowed.

[Workload recipes](simulator/play_files/README.md) reproduce synthetic fixtures.
Exact 503-stock bytes also require the original dated vendor input, which is
not distributed; a fresh download is a different input. Reviewed JSON/CSV
per-run results and hashes are published; raw captures and build snapshots are
not. [Benchmark prerequisites](benchmark/README.md), [source navigation](docs/structure.md)
and [figure regeneration](docs/images/README.md) provide the next steps.

[MIT license](LICENSE); SipHash-derived code retains its
[CC0 attribution](docs/licenses/SipHash-CC0.txt). The
[inspiring engineering article](https://deepengineering.net/p/from-nic-to-p99-engineering-low-latency)
guides experiments; its latency targets are not results of this project.
