# Experimental X550 receive timestamps

These patches expose the X550's per-packet RX timestamp trailer through the
standard Linux XDP metadata and DPDK mbuf timestamp interfaces. They apply to
the exact sources below; they are experimental patches, not upstream releases.
The original source licenses apply to the modified driver files.

| Patch | Source |
| --- | --- |
| `ixgbe-6.12.117-xdp-rx-timestamp.patch` | Debian `linux-source-6.12`, version `6.12.117-1` |
| `dpdk-24.11.8-meson-ixgbe-base.patch` | Official DPDK 24.11.8 tarball; common control/build correction |
| `dpdk-24.11.8-ixgbe-rx-timestamp.patch` | Official DPDK 24.11.8 tarball; timestamp implementation |

The Meson correction changes an undefined `c_args` reference to the local
`cflags` list; it is present in both measured DPDK control and timestamp builds.
The timestamp patches are unchanged from the measured versions. The
[measurement manifest](../../docs/articles/nic-to-rx-results.json)
records their hashes, the exact source archive hashes, and the measured kernel
module/PMD hashes.

## Apply and remove

From the project root, set the extracted source locations and verify the bundle:

```sh
patch_dir="$(pwd)/benchmark/patches"
linux_src=/path/to/linux-source-6.12
dpdk_src=/path/to/dpdk-stable-24.11.8
(cd "$patch_dir" && sha256sum --check SHA256SUMS)
```

The source fingerprints cover every file changed by these patches. Each block
stops if its source checks fail, so it will not patch locally edited files or
silently apply/remove the same changes twice. `--fuzz=0` requires exact context.
Use the source archive hashes in the measurement manifest to verify the full
upstream archive as well.

Apply the Linux timestamp patch:

```sh
(
  set -e
  cd "$linux_src"
  sha256sum --check "$patch_dir/linux-6.12.117-original.sha256"
  patch -p1 --batch --forward --fuzz=0 < "$patch_dir/ixgbe-6.12.117-xdp-rx-timestamp.patch"
  sha256sum --check "$patch_dir/linux-6.12.117-timestamp.sha256"
)
```

Remove it:

```sh
(
  set -e
  cd "$linux_src"
  sha256sum --check "$patch_dir/linux-6.12.117-timestamp.sha256"
  patch -p1 --batch --reverse --fuzz=0 < "$patch_dir/ixgbe-6.12.117-xdp-rx-timestamp.patch"
  sha256sum --check "$patch_dir/linux-6.12.117-original.sha256"
)
```

Apply both DPDK changes, checking the intermediate control state:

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
```

Remove both in reverse order:

```sh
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

To return only to the measured DPDK control, stop after verifying
`dpdk-24.11.8-control.sha256` and keep the Meson correction.

These commands change extracted source files. Rebuild into a separate directory
to obtain the corresponding module/PMD; reversing source does not change a
running driver or an existing binary. The system ixgbe driver and libraries
were kept intact and restored after measurement. No root access is needed to
apply/remove patches in a user-owned source tree.

Forward and reverse application were verified against all five source states
above, using the preserved measured source trees and binary identities.

## Linux

Build the ixgbe subdirectory against the running kernel's matching headers:

```sh
make -C /lib/modules/"$(uname -r)"/build \
  M="$PWD/drivers/net/ethernet/intel/ixgbe" -j 6 modules
```

The patch stores the raw trailer in AF_XDP's per-buffer private context, removes
the trailer before XDP runs, and implements `xmo_rx_timestamp` using ixgbe's
existing PHC/timecounter conversion. A compile-time check enforces private
context capacity. `XDP_PASS` retains the skb timestamp without trimming twice.
Zero-copy XSK buffer pools are supported; other memory models return `ENODATA`.
Only the X550 family is accepted, and only the installed X550T was exercised.

The experimental module reports version `6.12.117-xdp-rxstamp1`. Test it through
an explicit temporary module load after recording the installed module identity,
existing attachments and network state. Keep the installed module file intact;
the experiment restores it using `modprobe ixgbe` after removing the test module.
The bounded session and exact commands are retained with the raw experiment.

Attach XDP and create the XSK pool **before** enabling RX timestamp filter `all`.
ixgbe mode changes reinitialize PTP and clear that configuration. Inspect the
active filter after setup. Open the current PHC after attachment and finish
clock calibration before detaching; do not reuse a mapping across device resets.

## DPDK

Configure separate control and patched builds with the same options:

```sh
meson setup BUILD SOURCE --buildtype=release -Dplatform=generic \
  -Denable_drivers=bus/pci,bus/vdev,mempool/ring,net/ixgbe \
  -Dtests=false -Ddisable_apps='*' --prefix=ISOLATED_PREFIX
ninja -C BUILD drivers/librte_net_ixgbe.so.25.0 \
  drivers/librte_mempool_ring.so.25.0 \
  drivers/librte_bus_pci.so.25.0 drivers/librte_bus_vdev.so.25.0
```

Use that build's EAL libraries and explicit `-d` paths for these four drivers;
keep system PMDs outside the plugin search path. Do not install the experimental
libraries over the distribution packages. Protected VFIO ownership is temporary
and requires inspecting the complete IOMMU group, including any bridge.

The timestamp patch advertises `RTE_ETH_RX_OFFLOAD_TIMESTAMP` on X550 PF only.
Request it in the port configuration, register the standard RX timestamp
dynamic field/flag, and read the field only when its validity flag is set. This
mode selects scalar single-buffer RX, extracts/removes the eight-byte trailer,
and provides `rte_eth_read_clock` in the same raw-counter domain. The counter
is represented as `high_seconds * 1e9 + low_nanoseconds`; it has no PHC epoch
conversion. Correlate it with MONOTONIC through fresh bracketed reads.

Scatter, LRO, retained CRC and security offloads are rejected with timestamps.
The timestamp mode rejects `timesync_enable` because that API resets the
counter. Vector timestamp RX, VFs, other MAC families, jumbo/scattered frames,
multi-port clock contention and long-running clock adjustment are unverified.
No timestamp is synthesized when the descriptor lacks its hardware TSIP bit.

The [NIC-to-RX article](../../docs/articles/nic-to-rx.md) and its
[reproduction guide](../../docs/articles/nic-to-rx-reproduction.md) describe
receive validation, clock uncertainty, trial qualification and restoration. These are RX probes; neither patch implements a PITCH book processor.
