#!/usr/bin/env python3
"""Bounded root session for one explicitly configured, dedicated ixgbe RX trial.

Owns only the configured test NIC (and its dedicated VFIO bridge for DPDK).
Keeps the installed module/libraries intact and restores kernel networking.
"""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import socket
import struct
import subprocess
import sys
import time

from hwtstamp_session import configuration, configure, phc_index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--path', choices=['os', 'af_xdp', 'dpdk'], required=True)
    parser.add_argument('--rx-usecs', type=int, choices=[0, 1], default=1)
    parser.add_argument('--prefix', type=Path, required=True)
    parser.add_argument('--packets', type=int, required=True)
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    interface, pci = cfg['interface'], cfg['pci']
    device = Path('/sys/bus/pci/devices') / pci
    netdev = Path('/sys/class/net') / interface
    assert os.geteuid() == 0 and args.packets > 0
    assert netdev.resolve().name == interface and '/' not in interface
    assert (netdev / 'device').resolve() == device.resolve()
    assert (device / 'driver').resolve().name == 'ixgbe'
    assert (netdev / 'address').read_text().strip() == cfg['mac']
    assert not (netdev / 'master').exists()
    routes = json.loads(subprocess.check_output(['ip', '-j', 'route', 'show', 'default']))
    assert routes and all(r['dev'] == cfg['management_interface'] for r in routes)
    assert cfg['management_interface'] != interface
    connection = os.environ.get('SSH_CONNECTION', '').split()
    assert not connection or connection[2] != cfg['ipv4'], 'Use the separate management connection'
    lib = ctypes.CDLL('libbpf.so.1')
    lib.bpf_xdp_query_id.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_uint32)]
    def xdp_ids():
        result = {}
        for mode in [2, 4, 8]:
            value = ctypes.c_uint32()
            assert lib.bpf_xdp_query_id(socket.if_nametoindex(interface), mode, ctypes.byref(value)) == 0
            result[str(mode)] = value.value
        return result
    assert not any(xdp_ids().values()), 'Refusing to replace an XDP attachment'
    args.prefix.parent.mkdir(parents=True, exist_ok=False)
    release = Path(str(args.prefix) + '.release')
    record = {'path': args.path, 'rx_usecs': args.rx_usecs, 'before_default_route': routes,
              'original_timestamp_configuration': configuration(interface), 'commands': []}
    def run(command, timeout=45):
        p = subprocess.run(list(map(str, command)), capture_output=True, text=True, timeout=timeout)
        record['commands'].append({'command': list(map(str, command)), 'exit': p.returncode,
                                   'stdout': p.stdout, 'stderr': p.stderr})
        if p.returncode:
            raise RuntimeError(str(command) + ': ' + p.stderr)
        return p.stdout
    def write(path, value):
        Path(path).write_text(value + '\n')
    def current_value(text, key):
        return int(next(line.split(':', 1)[1].strip() for line in text.splitlines()
                        if line.strip().startswith(key + ':')))
    channels = run(['ethtool', '-l', interface]).split('Current hardware settings:', 1)[1]
    rings = run(['ethtool', '-g', interface]).split('Current hardware settings:', 1)[1]
    coal = run(['ethtool', '-c', interface])
    original = {'channels': current_value(channels, 'Combined'), 'rx_ring': current_value(rings, 'RX'),
                'tx_ring': current_value(rings, 'TX'), 'rx_usecs': current_value(coal, 'rx-usecs'),
                'tx_usecs': current_value(coal, 'tx-usecs'), 'offloads': run(['ethtool', '-k', interface])}
    record['original_settings'] = original
    stock = Path(run(['modinfo', '-n', 'ixgbe']).strip())
    record['stock_module_sha256'] = hashlib.sha256(stock.read_bytes()).hexdigest()
    def wait_interface():
        deadline = time.monotonic() + 20
        while not netdev.exists():
            if time.monotonic() > deadline:
                raise RuntimeError('Test interface did not reappear')
            time.sleep(.1)
    def wait_address():
        deadline = time.monotonic() + 45
        while True:
            addresses = json.loads(subprocess.check_output(['ip', '-j', 'address', 'show', interface]))
            if ((netdev / 'carrier').read_text().strip() == '1' and
                    any(a.get('local') == cfg['ipv4'] for d in addresses for a in d['addr_info'])):
                return
            if time.monotonic() > deadline:
                raise RuntimeError('Test carrier/IPv4 address did not recover')
            time.sleep(.1)
    def snapshot():
        s = {'monotonic_ns': time.monotonic_ns(), 'proc': {}, 'device': {}}
        for name in ['interrupts', 'softirqs', 'net/softnet_stat', 'stat']:
            s['proc'][name] = Path('/proc', name).read_text()
        for flag in ['-S', '-c', '-l', '-g', '-x']:
            p = subprocess.run(['ethtool', flag, interface], capture_output=True, text=True)
            s['device'][flag] = {'exit': p.returncode, 'stdout': p.stdout, 'stderr': p.stderr}
        if netdev.exists():
            s['timestamp_configuration'] = configuration(interface)
            s['irqs'] = {}
            for line in s['proc']['interrupts'].splitlines():
                if interface not in line:
                    continue
                irq = line.split(':')[0].strip()
                s['irqs'][line.split()[-1]] = {key: Path('/proc/irq', irq, key).read_text().strip()
                                              for key in ['smp_affinity_list', 'effective_affinity_list']}
        return s
    record['before_setup'] = snapshot()
    def abort(signum, frame):
        raise RuntimeError('Bounded RX session interrupted: ' + str(signum))
    for sig in [signal.SIGTERM, signal.SIGHUP, signal.SIGALRM]:
        signal.signal(sig, abort)
    signal.alarm(240)
    child = None
    module_removed = af_loaded = vfio_changed = bridge_changed = down = False
    original_override = (device / 'driver_override').read_text().strip()
    exit_code = 1
    bridge = Path('/sys/bus/pci/devices') / cfg['bridge']
    try:
        if args.path == 'af_xdp':
            ports = {p.name for p in Path('/sys/bus/pci/drivers/ixgbe').glob('????:??:??.?')}
            assert ports == {pci}, 'Module replacement would affect another NIC'
            module = Path(cfg['af_module'])
            assert hashlib.sha256(module.read_bytes()).hexdigest() == cfg['af_module_sha256']
            run(['ifdown', interface]); down = True
            run(['rmmod', 'ixgbe']); module_removed = True
            run(['insmod', module]); af_loaded = True
            assert Path('/sys/module/ixgbe/version').read_text().strip() == cfg['af_module_version']
            wait_interface(); run(['ifup', interface]); down = False
        env = os.environ.copy()
        if args.path == 'dpdk':
            group = (device / 'iommu_group').resolve()
            assert {p.name for p in (group / 'devices').iterdir()} == {pci, cfg['bridge']}
            assert (bridge / 'driver').resolve().name == 'pcieport'
            assert (Path('/sys/class/net') / cfg['management_interface'] / 'device/iommu_group').resolve() != group
            run(['modprobe', 'vfio-pci'])
            unsafe = Path('/sys/module/vfio/parameters/enable_unsafe_noiommu_mode')
            if unsafe.exists():
                assert unsafe.read_text().strip() in ['N', '0']
            else:
                import platform
                assert '# CONFIG_VFIO_NOIOMMU is not set' in Path('/boot/config-' + platform.release()).read_text()
            run(['ifdown', interface]); down = True
            write('/sys/bus/pci/drivers/ixgbe/unbind', pci); vfio_changed = True
            write('/sys/bus/pci/drivers/pcieport/unbind', cfg['bridge']); bridge_changed = True
            write(device / 'driver_override', 'vfio-pci'); write('/sys/bus/pci/drivers_probe', pci)
            assert (device / 'driver').resolve().name == 'vfio-pci'
            fd = os.open('/dev/vfio/' + group.name, os.O_RDWR)
            try:
                status = bytearray(struct.pack('II', 8, 0)); fcntl.ioctl(fd, 0x3b67, status, True)
                record['vfio_group_flags'] = struct.unpack('II', status)[1]
                assert record['vfio_group_flags'] & 1
            finally:
                os.close(fd)
            resource.setrlimit(resource.RLIMIT_MEMLOCK, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
            build = Path(cfg['dpdk_build'])
            env['LD_LIBRARY_PATH'] = str(build / 'lib')
            command = [cfg['binaries']['dpdk'], '-l', str(cfg['rx_cpu']), '--main-lcore', str(cfg['rx_cpu']),
                       '-a', pci, '--no-huge', '--no-shconf', '--no-telemetry', '--iova-mode=va', '-m', '64',
                       '--file-prefix', args.prefix.parent.name]
            for name in ['librte_bus_pci.so.25.0', 'librte_bus_vdev.so.25.0',
                         'librte_mempool_ring.so.25.0', 'librte_net_ixgbe.so.25.0']:
                command += ['-d', str(build / 'drivers' / name)]
            command += ['--', str(args.packets), cfg['ipv4'], str(args.prefix), str(cfg['calibration_cpu']),
                        '--batch', '1', '--release-file', str(release)]
        else:
            run(['ethtool', '-L', interface, 'combined', '1'])
            run(['ethtool', '-C', interface, 'rx-usecs', str(args.rx_usecs), 'tx-usecs', '0'])
            wait_address()
            phc = '/dev/ptp' + str(phc_index(interface))
            if args.path == 'os':
                configure(interface, 0, 1)
                command = [cfg['binaries']['os'], '--interface', cfg['ipv4'], '--port', '30001',
                           '--packets', str(args.packets), '--rx-cpu', str(cfg['rx_cpu']), '--calibration-cpu',
                           str(cfg['calibration_cpu']), '--phc', phc, '--output-prefix', str(args.prefix),
                           '--release-file', str(release)]
            else:
                command = [cfg['binaries']['af_xdp'], interface, cfg['ipv4'], '0', str(args.packets),
                           cfg['bpf_object'], str(cfg['rx_cpu']), phc, str(args.prefix), str(cfg['calibration_cpu']),
                           '--batch', '1', '--release-file', str(release)]
        record['receiver_command'] = command
        child = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        record['receiver_pid'] = child.pid
        ready = False
        for line in child.stdout:
            if line.startswith('READY '):
                if args.path != 'dpdk':
                    assert '/dev/ptp' + str(phc_index(interface)) == phc
                    configure(interface, 0, 1)
                    irq_line = next(l for l in Path('/proc/interrupts').read_text().splitlines()
                                    if l.split()[-1] == interface + '-TxRx-0')
                    irq = irq_line.split(':')[0].strip()
                    write('/proc/irq/' + irq + '/smp_affinity_list', str(cfg['irq_cpu']))
                record['before_capture'] = snapshot()
                record['affinity_at_ready'] = {t.name: sorted(os.sched_getaffinity(int(t.name)))
                                               for t in Path('/proc', str(child.pid), 'task').iterdir()}
                ready = True
            elif line.strip() == 'CAPTURE_COMPLETE':
                record['after_capture'] = snapshot(); release.touch(exist_ok=False)
            print(line, end='', flush=True)
        stderr = child.stderr.read()
        if stderr:
            print(stderr, file=sys.stderr, end='', flush=True)
        exit_code = child.wait(timeout=10)
        record.update(receiver_exit=exit_code, ready=ready)
    except Exception as error:
        exit_code = 1
        record['error'] = repr(error)
        print('SESSION_ERROR ' + repr(error), file=sys.stderr, flush=True)
    finally:
        signal.alarm(0)
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.communicate(timeout=25)
            except subprocess.TimeoutExpired:
                child.kill(); child.communicate()
        errors = []
        try:
            if af_loaded:
                assert not any(xdp_ids().values()), 'Refusing forced unload with XDP still attached'
                run(['ifdown', interface]); down = True
                run(['rmmod', 'ixgbe'])
            if module_removed:
                run(['modprobe', 'ixgbe']); wait_interface()
            if vfio_changed:
                driver = device / 'driver'
                if driver.exists():
                    write(driver.resolve() / 'unbind', pci)
                write(device / 'driver_override', '' if original_override in ['', '(null)'] else original_override)
            if bridge_changed:
                write('/sys/bus/pci/drivers/pcieport/bind', cfg['bridge'])
            if vfio_changed:
                write('/sys/bus/pci/drivers_probe', pci); wait_interface()
            if not down:
                run(['ifdown', interface]); down = True
            run(['ethtool', '-L', interface, 'combined', str(original['channels'])])
            run(['ethtool', '-G', interface, 'rx', str(original['rx_ring']), 'tx', str(original['tx_ring'])])
            run(['ethtool', '-C', interface, 'rx-usecs', str(original['rx_usecs']), 'tx-usecs', str(original['tx_usecs'])])
            run(['ifup', interface]); down = False; wait_address()
            c = record['original_timestamp_configuration']
            configure(interface, c['tx_type'], c['rx_filter'], c['flags'])
            for line in Path('/proc/interrupts').read_text().splitlines():
                previous = record['before_setup'].get('irqs', {}).get(line.split()[-1]) if line.split() else None
                if previous:
                    write('/proc/irq/' + line.split(':')[0].strip() + '/smp_affinity_list',
                          previous['smp_affinity_list'])
            record['restored'] = {'driver': (device / 'driver').resolve().name == 'ixgbe',
                'stock_module_file': hashlib.sha256(stock.read_bytes()).hexdigest() == record['stock_module_sha256'],
                'stock_module_loaded': not Path('/sys/module/ixgbe/version').exists(),
                'default_route': json.loads(subprocess.check_output(['ip', '-j', 'route', 'show', 'default'])) == routes,
                'offloads': run(['ethtool', '-k', interface]) == original['offloads'],
                'timestamp_configuration': configuration(interface) == record['original_timestamp_configuration'],
                'no_xdp': not any(xdp_ids().values()),
                'bridge': (bridge / 'driver').resolve().name == 'pcieport',
                'driver_override': (device / 'driver_override').read_text().strip() == original_override}
            record['after_restore'] = snapshot()
            record['restored']['irq_affinity'] = {
                name: entry['smp_affinity_list'] for name, entry in record['after_restore'].get('irqs', {}).items()
            } == {name: entry['smp_affinity_list'] for name, entry in record['before_setup'].get('irqs', {}).items()}
            restored_channels = record['after_restore']['device']['-l']['stdout'].split('Current hardware settings:', 1)[1]
            restored_rings = record['after_restore']['device']['-g']['stdout'].split('Current hardware settings:', 1)[1]
            restored_coal = record['after_restore']['device']['-c']['stdout']
            record['restored']['settings'] = (
                current_value(restored_channels, 'Combined') == original['channels'] and
                current_value(restored_rings, 'RX') == original['rx_ring'] and
                current_value(restored_rings, 'TX') == original['tx_ring'] and
                current_value(restored_coal, 'rx-usecs') == original['rx_usecs'] and
                current_value(restored_coal, 'tx-usecs') == original['tx_usecs'])
            assert all(record['restored'].values()), record['restored']
        except Exception as error:
            errors.append(repr(error))
        record['restore_errors'] = errors
        Path(str(args.prefix) + '-session.json').write_text(json.dumps(record, indent=2) + '\n')
        print(json.dumps({'restored': record.get('restored'), 'restore_errors': errors}), flush=True)
        if errors:
            exit_code = 1
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
