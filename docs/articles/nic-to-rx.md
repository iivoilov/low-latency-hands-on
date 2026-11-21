# Measuring low-latency traffic ingestion: OS sockets, AF_XDP and DPDK

Choosing a receive API means choosing a delivery path and a CPU budget. We
compare three working receivers on the same Intel X550: a blocking Linux UDP
socket, native AF_XDP zero-copy, and a DPDK scalar poll-mode receiver. Each
measures from the packet's NIC hardware timestamp to the first userspace clock
read after receiving it.

The experiment asks how much latency each complete receive configuration adds
under a repeatable, modest-rate market-data workload. It also measures the cost
of keeping a core busy and the effect of disabling interrupt moderation. This
is a receive-stage benchmark; the probes validate PITCH framing and sequence
numbers but do not maintain an order book.

## One timing contract

For every packet:

```text
latency = userspace CLOCK_MONOTONIC endpoint
        - NIC RX timestamp mapped into CLOCK_MONOTONIC
```

| Path | Userspace endpoint | Delivery mechanism |
| --- | --- | --- |
| OS socket | Immediately after `recvmsg()` returns, before parsing ancillary data | Blocking UDP socket, stock ixgbe |
| AF_XDP | Immediately after a successful RX-ring descriptor acquisition | Native XDP redirect into registered UMEM, verified zero-copy |
| DPDK | Immediately after `rte_eth_rx_burst()` returns | Scalar ixgbe PMD polling the hardware RX queue |

Each receive operation returns at most **one packet**, so a burst cannot give
multiple packets a shared application timestamp. Validation and buffer recycling
follow the endpoint. Their cost can delay the next packet and therefore belongs
to the tested receive loop. Capture storage is reserved before reception and
written afterward.

The socket enables hardware RX timestamp generation and receives raw hardware
timestamps through `SO_TIMESTAMPING`. Linux distinguishes these from software
timestamps taken as packets enter the receive stack. We use hardware timestamps
as the common start for all three paths. [Linux timestamping documentation](https://docs.kernel.org/networking/timestamping.html)

The NIC clock and `CLOCK_MONOTONIC` have different epochs. A separate thread
collects `MONOTONIC → device clock → MONOTONIC` brackets roughly every 100 ms,
choosing the shortest of 25 reads. Offline analysis interpolates between bracket
midpoints. Linux paths read the current PHC; DPDK reads the raw NIC counter
matching its packet timestamps. No clock is steered. A capture requires anchors
before its first and after its last packet; analysis refuses extrapolation.

This measures a receiver-local interval, so sender/receiver clock synchronization
is unnecessary. The NIC's precise MAC/PHY timestamp position has not been
calibrated against an external wire reference. We call the interval **NIC-to-RX**.
Clock-read half-widths and interpolation residuals accompany the results;
residuals do not establish a certified total error bound.

## A receive loop that respects AF_XDP ownership

The AF_XDP socket binds with `XDP_ZEROCOPY | XDP_USE_NEED_WAKEUP`; startup fails
unless `XDP_OPTIONS_ZEROCOPY` confirms the actual mode. The XDP program attaches
in native driver mode, filters the benchmark multicast flow and redirects queue
0 through its XSK map. There is one RX consumer and one FILL producer.

The registered, prefaulted UMEM contains 4,096 frames of 4 KiB. FILL is populated
before traffic starts. After reading and validating a frame, the receiver releases
the RX descriptor and returns that frame to FILL. This is an RX-only socket: it
does not submit TX descriptors, and there are no TX completions to drain.

The empty-ring policy follows the kernel's producer-ring wakeup contract:

```cpp
const auto count = xsk_ring_cons__peek(&rx, 1, &index);
if (!count) {
    if (xsk_ring_prod__needs_wakeup(&fill)) {
        pollfd p{fd, POLLIN, 0};
        poll(&p, 1, 0);  // Check errors in the complete implementation.
    }
    continue;
}
// Timestamp, consume, release RX ownership, then recycle the frame to FILL.
```

An empty RX ring alone does not request a syscall. The FILL flag says when the
kernel needs an explicit wakeup to continue reception, for example after running
out of receive buffers. The complete implementation retains that wakeup while
spinning on RX. These are the documented `XDP_USE_NEED_WAKEUP` semantics.
[Linux AF_XDP documentation](https://docs.kernel.org/networking/af_xdp.html#xdp-use-need-wakeup-bind-flag)

This user loop continuously checks the AF_XDP ring. It does **not** continuously
poll the NIC in kernel space: ixgbe/NAPI still handles delivery to that ring.
No socket NAPI busy-poll option is enabled in this experiment. DPDK's loop
directly polls its PMD, while the OS receiver blocks waiting for a datagram.
Kernel NAPI busy polling is a distinct mechanism, described in the
[NAPI documentation](https://docs.kernel.org/networking/napi.html#busy-polling).

## Timestamp support and reversible driver changes

The OS path uses the installed stock driver. For these exact software versions,
the AF_XDP and DPDK paths require experimental instrumentation to expose the
X550's per-packet hardware RX trailer:

| Component | Measured source and instrumentation |
| --- | --- |
| Linux AF_XDP | Debian `linux-source-6.12` **6.12.117-1**, [ixgbe timestamp patch](../../benchmark/patches/ixgbe-6.12.117-xdp-rx-timestamp.patch) |
| DPDK | Official **24.11.8**, [build correction](../../benchmark/patches/dpdk-24.11.8-meson-ixgbe-base.patch) and [ixgbe timestamp patch](../../benchmark/patches/dpdk-24.11.8-ixgbe-rx-timestamp.patch) |

The Linux patch supplies the existing XDP RX timestamp metadata interface. The
XDP program places the timestamp and status in 16 bytes of metadata preceding
the packet; userspace consumes it without an extra per-packet syscall. The
driver removes the timestamp trailer from packet data and preserves ordinary
stack timestamp handling.

The DPDK patch advertises RX timestamp support on X550 PFs, extracts the trailer
in the scalar receive path and fills the standard mbuf timestamp field and
validity flag. `rte_eth_read_clock()` exposes the matching raw counter. Capture
does not call a clock-resetting timesync setup API. It uses neither vector RX nor
scatter/LRO. DPDK documents distinct ixgbe vector RX constraints and feature
limitations; these results qualify the scalar timestamp-enabled configuration.
[DPDK 24.11 ixgbe documentation](https://doc.dpdk.org/guides-24.11/nics/ixgbe.html)

The patches are version-pinned, with source fingerprints and forward/reverse
checks. Builds are isolated; the installed kernel module and distribution
libraries remain intact. A bounded trial supervisor restores normal NIC ownership
and settings after each run. The [reproduction guide](nic-to-rx-reproduction.md)
describes applying/removing the patches and running the shared protocol.

## Hardware, traffic and controls

The receiver is a Ryzen 9 9950X running Debian 13 and kernel
`6.12.117+deb13-amd64`, with one NUMA node. The dedicated X550T
(`8086:15d1`) negotiates **1 Gbps full duplex**, MTU 1500, on this LAN. The
controller's 10GbE capability does not make these 10Gbps measurements. A separate
native Linux machine replays traffic through the same LAN.

All three probes use GCC 14.2.0, `-O2 -DNDEBUG -march=corei7`, the same sender
binary and frozen packet files. AF_XDP uses libxdp 1.5.4 and libbpf 1.5.0;
DPDK uses 24.11.8. Each has one hardware RX queue with 512 RX
descriptors. AF_XDP's userspace rings contain 4,096 entries; socket buffering,
UMEM and DPDK mbufs retain their API-specific implementations.

The RX thread is pinned to CPU 2, kernel queue IRQ to CPU 3, and clock reader to
CPU 15. CPUs 2 and 3 share an L3 domain; CPU 15 is in the other L3 domain. No
exclusive CPU isolation or BIOS tuning is applied. The receiver uses the
`amd-pstate-epp` powersave governor with performance EPP. CPU and IRQ assignments
are part of the tested configuration, rather than evidence of an optimal placement.

| Profile | Background / burst payload rate | Burst length / period | Packet samples per run |
| --- | --- | --- | ---: |
| S1 | 8 / 20 Mbps | 10 / 100 ms | 128,774 |
| S2 | 8 / 20 Mbps | 25 / 250 ms | 128,774 |

Each deterministic seed-44 file initializes 503 symbols and then generates one
million market updates: 1,030,205 total PITCH messages including initialization
and controls. The timing population is **all 128,774 packets**, including those
initialization/control packets, with no packet warmup exclusion. One million
messages does not mean one million independent latency samples. Payload bytes,
packet lengths and schedules are identical across paths for a given profile.
The intended whole-file payload rate is about 9.20 Mbps. The sender spin-paces
preloaded packets and stretches late deadlines instead of creating catch-up
bursts; actual rate and schedule slip are retained per trial.
The shared native Linux sender (EPYC 7742) inherits CPU placement rather than
being pinned. Identical files therefore do not imply identical actual arrival
times across repetitions.
UDP payloads range from 8 to 292 bytes, averaging about 207.4 bytes; Ethernet,
IP/UDP and timestamp-trailer overhead are outside the stated payload rates.

There are three shuffled repetitions of each path/profile configuration, using
seed 20261121 for trial order. A second experiment disables kernel interrupt
moderation. The baseline kernel setting, `rx-usecs=1`, selects ixgbe's **adaptive
moderation**, rather than a fixed one-microsecond delay; `0` disables moderation.
This distinction follows the [ixgbe coalescing implementation](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/net/ethernet/intel/ixgbe/ixgbe_ethtool.c).
TX coalescing is zero. DPDK polls independently of kernel RX interrupts.

## Results

<!-- COMMON_RX_RESULTS -->
Measurements on 21 November 2026: **30/30 fresh matrix trials qualify for target-feed latency**,
with three repetitions for each configuration/profile. Every run receives all
**128,774 packets**, all **1,030,205 PITCH messages**, and a hardware timestamp
for every packet. There are zero detected target-feed sequence gaps or
socket/descriptor/mempool losses. All restoration checks pass. Three separate
smoke captures validated setup beforehand and are not reused in this matrix.

Latency values below are **µs**; percentages are fractions of one CPU core.

**Baseline: adaptive moderation for the kernel paths; scalar polling for DPDK.**

| Path | Profile | p50 | p99 | p99.9 | Per-run p99.9 range | RX CPU | Process CPU |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| OS socket | S1 | 29.1 | 123.5 | 131.9 | 131.7–132.5 | 0.64% | 0.94% |
| OS socket | S2 | 29.2 | 123.6 | 132.2 | 132.1–133.8 | 0.65% | 0.95% |
| AF_XDP zero-copy | S1 | 26.9 | 118.7 | 128.8 | 128.6–128.9 | 100.00% | 100.17% |
| AF_XDP zero-copy | S2 | 27.0 | 118.7 | 128.8 | 128.6–128.9 | 100.00% | 100.17% |
| DPDK scalar RX | S1 | 26.0 | 66.0 | 77.9 | 77.7–78.0 | 100.00% | 100.16% |
| DPDK scalar RX | S2 | 26.0 | 66.1 | 77.9 | 77.8–78.1 | 99.99% | 100.16% |

**Tuning experiment: kernel RX interrupt moderation disabled.**

| Path | Profile | p50 | p99 | p99.9 | Per-run p99.9 range | RX CPU | Process CPU |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| OS socket | S1 | 29.0 | 69.4 | 81.8 | 81.6–81.8 | 0.66% | 0.96% |
| OS socket | S2 | 29.0 | 69.4 | 81.7 | 81.7–81.8 | 0.66% | 0.94% |
| AF_XDP zero-copy | S1 | 26.8 | 66.9 | 79.5 | 79.4–79.5 | 100.00% | 100.16% |
| AF_XDP zero-copy | S2 | 26.9 | 66.9 | 79.5 | 79.3–79.5 | 100.00% | 100.17% |

The median gaps between paths are only a few microseconds. The repeated tail
difference is much larger: disabling moderation moves socket/AF_XDP p99.9 into
roughly the same 78–82 µs band observed for scalar DPDK here. The blocking
socket receiver uses about 0.65% of an RX core, while AF_XDP and DPDK each
occupy essentially a whole RX core. These results favor comparing complete
latency/CPU configurations over ranking APIs by their medians.

| Path | Largest clock-read half-width | Largest interpolated half-width | Largest leave-one-out residual |
| --- | ---: | ---: | ---: |
| OS socket | 2.385 | 2.385 | 0.046 |
| AF_XDP | 2.385 | 2.385 | 0.047 |
| DPDK | 2.325 | 2.320 | 0.026 |

Clock mappings cover every packet without extrapolation or negative latency
estimates. The few-microsecond median gaps are comparable to the combined
clock-read half-width scale, so they do not establish a precisely isolated API
gain. The substantially larger moderation-related tail difference exceeds that
read-uncertainty scale; it remains specific to these tested configurations.

Interface-wide kernel counters record **6 RX length errors** during the
post-READY diagnostic windows, with matching RX-error increases. Their cause
is unestablished despite complete target-feed counts; they remain an unresolved
qualification limit for the link and must not be equated with target-feed loss.
DPDK reports **one RX error**. No target sequence loss or receive-buffer exhaustion is hidden by
these interface-wide diagnostics.

Actual sender payload rates span **9.18246–9.19864 Mbps**;
accumulated schedule slip spans **14.5–54.0 ms** per trial.
The reviewed [JSON](nic-to-rx-results.json) and [CSV](nic-to-rx-results.csv)
retain individual percentiles, CPU use, counts, clock diagnostics, NIC error
deltas and artifact hashes. The JSON includes the full structured diagnostics;
the CSV provides the flat numeric fields.
<!-- END_COMMON_RX_RESULTS -->

CPU utilization uses the same accounting interval for all paths: first valid
packet through completion of the receive loop. RX CPU is thread user plus system
time divided by wall time; **100% means one fully occupied core**. Process CPU
also includes the clock-reading thread. Neither is total machine CPU: kernel
IRQ/softirq execution on another CPU can add cost outside the receiver process.
Startup, READY wait, report writing and post-capture diagnostics are excluded.

Each per-run percentile uses nearest rank. The summary takes the median of the
three per-run percentiles and keeps their ranges; it does not pool packets across
profiles or hide a poor repetition. Qualification requires complete expected
packet/message counts, timestamp coverage, sequence validation and a valid clock
mapping. Every attempted trial is retained, with no automatic retries.

## How to use the comparison

Begin with the complete configuration that meets the required tail latency and
CPU budget. A blocking socket can be attractive at modest offered load; ring
or PMD polling reserves a core even while traffic is sparse. Include kernel
interrupt work when planning the total budget. Inspect a latency distribution
alongside loss and CPU consumption before attributing an improvement to bypass.

Evaluate interrupt moderation separately from API choice. A userspace AF_XDP
ring may be cheap to read while packet publication remains sensitive to kernel
NAPI/interrupt scheduling. Disabling moderation trades interrupt efficiency for
responsiveness and needs another qualification at higher packet rates.

These runs establish behavior for the stated synthetic workload, hardware,
timestamp-enabled drivers and CPU placement. They do not establish maximum
throughput, behavior at 10Gbps, an API-only causal speedup, or realistic full-day
exchange traffic. Polling, scalar timestamp extraction and capture bookkeeping
are included in the measured configurations. A subsequent experiment can extend
the same timing through decoding, book updates and an L1 decision; adding
separately measured stage percentiles would not produce a NIC-to-L1 percentile.

The implementation, shared protocol and per-trial data let the reader reproduce
the comparison and choose which optimization to test next.
