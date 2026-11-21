# Reproducing the NIC-to-RX comparison

The [article](nic-to-rx.md) defines the measurement contract. This guide uses
operator-supplied connection details; no lab addresses or credentials are
required in source. Reviewed [per-trial data](nic-to-rx-results.json) includes
input, application and driver identities. Raw captures remain outside Git.

## Prepare isolated drivers

Use Debian `linux-source-6.12` version **6.12.117-1** and official DPDK
**24.11.8**. Verify the full source archive hashes against the result JSON.
The patches target these versions, not arbitrary newer driver trees. They expose
experimental X550 timestamp support; other hardware/versions need validation.

Set absolute source and patch directories, then check the bundle:

```sh
patch_dir="$PWD/benchmark/patches"
linux_src=/path/to/linux-source-6.12
dpdk_src=/path/to/dpdk-stable-24.11.8
(cd "$patch_dir" && sha256sum --check SHA256SUMS)
```

Apply Linux instrumentation in a separate extracted tree:

```sh
(
  set -e
  cd "$linux_src"
  sha256sum --check "$patch_dir/linux-6.12.117-original.sha256"
  patch -p1 --batch --forward --fuzz=0 < "$patch_dir/ixgbe-6.12.117-xdp-rx-timestamp.patch"
  sha256sum --check "$patch_dir/linux-6.12.117-timestamp.sha256"
  make -C /lib/modules/"$(uname -r)"/build \
    M="$linux_src/drivers/net/ethernet/intel/ixgbe" -j6 modules
)
```

Build on the matching running kernel/headers. Keep the module in that tree;
do not replace the distribution module. Its version is
`6.12.117-xdp-rxstamp1`. Module signing/loading must satisfy the receiver's
existing policy.

Apply DPDK's build correction, followed by timestamp instrumentation:

```sh
(
  set -e
  cd "$dpdk_src"
  sha256sum --check "$patch_dir/dpdk-24.11.8-original.sha256"
  patch -p1 --batch --forward --fuzz=0 < "$patch_dir/dpdk-24.11.8-meson-ixgbe-base.patch"
  sha256sum --check "$patch_dir/dpdk-24.11.8-control.sha256"
  patch -p1 --batch --forward --fuzz=0 < "$patch_dir/dpdk-24.11.8-ixgbe-rx-timestamp.patch"
  sha256sum --check "$patch_dir/dpdk-24.11.8-timestamp.sha256"
)
meson setup /path/to/dpdk-build "$dpdk_src" --buildtype=release \
  -Dplatform=generic -Denable_drivers=bus/pci,bus/vdev,mempool/ring,net/ixgbe \
  -Dtests=false -Ddisable_apps='*' --prefix=/path/to/isolated-dpdk-prefix
ninja -C /path/to/dpdk-build
```

Use only this build's EAL libraries and explicit PMD paths during capture.
The supervisor sets `LD_LIBRARY_PATH` and loads the four selected drivers.
Its isolated prefix must not contain unrelated installed PMDs. Protected VFIO
requires a viable IOMMU group; the session checks the exact NIC/bridge group
and refuses unsafe no-IOMMU mode. The measured setup used `--no-huge`,
`--iova-mode=va` and 64 MiB EAL memory, without global hugepage reservations.

Remove source changes in reverse order, verifying both ends:

```sh
(
  set -e
  cd "$linux_src"
  sha256sum --check "$patch_dir/linux-6.12.117-timestamp.sha256"
  patch -p1 --batch --reverse --fuzz=0 < "$patch_dir/ixgbe-6.12.117-xdp-rx-timestamp.patch"
  sha256sum --check "$patch_dir/linux-6.12.117-original.sha256"
)
(
  set -e
  cd "$dpdk_src"
  sha256sum --check "$patch_dir/dpdk-24.11.8-timestamp.sha256"
  patch -p1 --batch --reverse --fuzz=0 < "$patch_dir/dpdk-24.11.8-ixgbe-rx-timestamp.patch"
  sha256sum --check "$patch_dir/dpdk-24.11.8-control.sha256"
  patch -p1 --batch --reverse --fuzz=0 < "$patch_dir/dpdk-24.11.8-meson-ixgbe-base.patch"
  sha256sum --check "$patch_dir/dpdk-24.11.8-original.sha256"
)
```

Reversing source does not unload a module or modify an existing binary. Runtime
restoration is the trial supervisor's separate responsibility. Both directions
were verified against the measured source trees.

## Build the receivers and freeze inputs

Requires C++20, CMake, libbpf/libxdp development files, clang's BPF target, and the
matching DPDK development SDK. The measured compiler was GCC 14.2.0. Point
`PKG_CONFIG_PATH` at the isolated DPDK SDK (`meson-uninstalled` for a build-tree
SDK, or the isolated installation's pkgconfig directory); verify that its declared
include/library paths exist and that CMake reports 24.11.8.

```sh
cmake -S . -B build/nic-rx \
  -DCMAKE_BUILD_TYPE=Release \
  '-DCMAKE_CXX_FLAGS_RELEASE=-O2 -DNDEBUG -march=corei7' \
  -DBUILD_AF_XDP_PROBE=ON -DBUILD_DPDK_PROBE=ON
cmake --build build/nic-rx --target \
  wire_rx_probe af_xdp_rx_probe dpdk_rx_probe rx_clock_capture_tests -j6
clang -target bpf -O2 -g -I/usr/include/x86_64-linux-gnu \
  -c benchmark/xdp_redirect.bpf.c -o build/nic-rx/xdp_redirect.bpf.o
ctest --test-dir build/nic-rx -R '^rx_clock_capture$' --output-on-failure
python3 -m unittest discover -s benchmark -p 'test_*.py'
```

Build the sender once and preserve its binary. Prepare two synthetic PITCH
PCAP/JSON pairs with seed 44, one million updates, eight events per packet,
503 symbols, ten levels and three orders per level. Use 8/20 Mbps payload rates
and burst length/period 10/100 ms and 25/250 ms. The preparer accepts a frozen
`symbol,price_1e4` universe via `--universe`; it performs file preparation outside
the send loop. A newly obtained universe/price snapshot produces different bytes
and must be reported as a new workload. The result JSON supplies the measured
PCAP fingerprints; identical filenames or seeds alone do not establish identity.
The dated universe and generated PCAPs are not distributed with the repository. Exact
byte-for-byte reproduction therefore needs those archived inputs; hashes alone
cannot regenerate them. The code and parameters support new, explicitly labeled
workloads without purchased market data.

Copy the same PCAPs under the same relative paths on sender and coordinator.
The runner checks their SHA-256 hashes before each trial. Keep PCAPs, vendor
snapshots and private connection/configuration files outside Git.

## Configure a dedicated test port

Use a separate management NIC and SSH connection. The supervisor intentionally
supports the measured topology: one physical ixgbe test port, a separate default
route, and an IOMMU group containing exactly the test PCI device and its dedicated
pcieport bridge. It refuses to replace an existing XDP attachment or unload a
module used by another ixgbe port. A different topology needs an explicit review
and adaptation rather than bypassing the checks.

Create an operator-owned receiver JSON. Replace every example value with an
inventory-verified value, including PCI IDs, addresses, paths and module hash:

```json
{
  "interface": "test0", "ipv4": "192.0.2.10",
  "pci": "0000:03:00.0", "bridge": "0000:02:00.0",
  "mac": "02:00:00:00:00:10", "management_interface": "mgmt0",
  "rx_cpu": 2, "irq_cpu": 3, "calibration_cpu": 15,
  "af_module": "/lab/linux/drivers/net/ethernet/intel/ixgbe/ixgbe.ko",
  "af_module_sha256": "REPLACE_WITH_SHA256",
  "af_module_version": "6.12.117-xdp-rxstamp1",
  "dpdk_build": "/lab/dpdk-build",
  "binaries": {
    "os": "/lab/project/build/nic-rx/wire_rx_probe",
    "af_xdp": "/lab/project/build/nic-rx/af_xdp_rx_probe",
    "dpdk": "/lab/project/build/nic-rx/dpdk_rx_probe"
  },
  "bpf_object": "/lab/project/build/nic-rx/xdp_redirect.bpf.o"
}
```

Choose CPUs using the receiver's topology; the numbers above describe this
experiment. Stage `rx_path_session.py` and `hwtstamp_session.py` together in the
receiver's `benchmark/` directory. The root session owns setup, READY gating,
post-capture snapshots and cleanup. AF_XDP attaches before RX timestamps are
enabled, because mode changes reset ixgbe's timestamp configuration. Its fresh
PHC is opened after attachment. The native probes pin their own RX/calibration
threads; the supervisor pins the kernel queue IRQ before forwarding READY.

## Run the common matrix

Create a coordinator config, replacing the example connections and paths:

```json
{
  "receiver_host": "receiver-admin", "sender_host": "sender",
  "sender_binary": "/lab/project/build/play_feed",
  "sender_root": "/lab/project", "sender_ipv4": "192.0.2.20",
  "remote_output_root": "/lab/results/nic-rx-run-001",
  "session_command": [
    "python3", "/lab/project/benchmark/rx_path_session.py",
    "--config", "/lab/operator/receiver.json",
    "--path", "{path}", "--rx-usecs", "{rx_usecs}",
    "--prefix", "{prefix}", "--packets", "{packets}"
  ],
  "rounds": 3, "seed": 20261121,
  "profiles": [
    {"name": "S1", "pcap": "workloads/S1.pcap"},
    {"name": "S2", "pcap": "workloads/S2.pcap"}
  ],
  "variants": [
    {"name": "os-adaptive", "path": "os", "rx_usecs": 1},
    {"name": "af-xdp-adaptive", "path": "af_xdp", "rx_usecs": 1},
    {"name": "dpdk-poll", "path": "dpdk", "rx_usecs": 0},
    {"name": "os-unmoderated", "path": "os", "rx_usecs": 0},
    {"name": "af-xdp-unmoderated", "path": "af_xdp", "rx_usecs": 0}
  ]
}
```

The receiver alias must provide the explicitly authorized root management
connection. A new output root prevents overwriting prior trials. Run a separate
three-path, one-profile, one-round smoke test first, retaining it separately.
Then run the 30-trial matrix:

```sh
python3 benchmark/run_rx_comparison.py --config /lab/operator/matrix.json \
  --output analysis/nic-rx-run-001
```

Only READY starts the sender. All paths use UDP multicast `239.255.0.1:30001`
and one-packet receives. The receiver emits capture completion before the
supervisor reads final diagnostics, so those reads do not perturb the measured
interval. A release gate then permits normal teardown. Clock sampling includes
a final anchor; CSV/report I/O occurs outside the receive loop.

The coordinator retains `result.json`, packet CSV, clock CSV, capture metadata,
clock analysis and the privileged session record for every completed trial.
Failures stop the batch by default and are retained without automatic retry.
Inspect receive/sequence loss, missing stamps, out-of-range calibration, driver
counters, IRQ/softnet deltas and restore checks. Report failed qualifications
alongside successful percentiles. Postprocessing must not silently turn a failed
trial into an excluded observation.

The supervisor restores stock driver/bridge ownership, override state, channels,
rings, coalescing, IRQ masks and timestamp configuration, and verifies the
management route, offloads and absence of XDP. Inspect the saved restoration
record before another experiment. It neither installs packages nor changes
global hugepages, BIOS, power policy or CPU isolation.

For reporting, retain nearest-rank p50/p99/p99.9 per trial, detected feed loss,
achieved sender rate, accumulated schedule slip, clock diagnostics, RX and
process CPU percentages, build/source/input hashes and the experimental settings.
Use medians and ranges across repetitions rather than pooling profiles. Keep
the adaptive-moderation comparison separate from the moderation-disabled one.

`benchmark/summarize_rx_comparison.py` exports a whitelist of numeric diagnostics
and reviewed identities rather than copying private session records. Supply the
saved context, a reviewed build/driver identity JSON, the experiment date and an
output prefix. Inspect the resulting JSON/CSV before public use; raw context and
operator configs contain private operational details.

For this matrix, all 30 completed per-trial reports and raw captures were saved.
A post-capture coordinator error interrupted the final aggregate-index write;
the index was reconstructed from those reports, and independent reanalysis of
the final capture reproduced its original result. No trial was repeated,
replaced or excluded. The reviewed JSON retains this aggregation provenance.
