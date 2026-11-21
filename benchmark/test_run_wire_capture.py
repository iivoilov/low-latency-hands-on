import contextlib
import io
import json
from pathlib import Path
import sys
import types
import tempfile
import unittest
from unittest.mock import patch

from run_wire_capture import STATE, main


class ReceiverStateTests(unittest.TestCase):
    def state(self, device, bonded):
        helper = types.ModuleType('hwtstamp_session')
        helper.configuration = lambda name: {'flags': 0, 'tx_type': 0, 'rx_filter': 1}
        helper.phc_index = lambda name: 7 if name == 'eno2' else 0
        output = io.StringIO()
        def read(path):
            return 'eno2\n' if path.name == 'active_slave' else 'eno1 eno2\n'
        with patch.object(sys, 'argv', ['state', '/project', device]), \
             patch.object(sys, 'path', sys.path.copy()), \
             patch.dict(sys.modules, {'hwtstamp_session': helper}), \
             patch.object(Path, 'exists', return_value=bonded), \
             patch.object(Path, 'read_text', read), contextlib.redirect_stdout(output):
            exec(STATE, {})
        return json.loads(output.getvalue())

    def test_physical_interface_uses_its_own_phc_without_bond_files(self):
        state = self.state('enp13s0', False)
        self.assertFalse(state['is_bond'])
        self.assertEqual(state['active_slave'], 'enp13s0')
        self.assertEqual(state['active_phc'], '/dev/ptp0')
        self.assertEqual(state['members'], [])
        self.assertEqual(set(state['configuration']), {'enp13s0'})

    def test_bond_follows_active_member_and_retains_member_configuration(self):
        state = self.state('bond0', True)
        self.assertTrue(state['is_bond'])
        self.assertEqual(state['active_phc'], '/dev/ptp7')
        self.assertEqual(state['members'], ['eno1', 'eno2'])
        self.assertEqual(set(state['configuration']), {'bond0', 'eno1', 'eno2'})


class PortTests(unittest.TestCase):
    def test_invalid_port_stops_before_creating_output_or_contacting_hosts(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'capture'
            arguments = ['capture', '--receiver-host', 'receiver', '--sender-host', 'sender',
                         '--receiver-root', '/receiver', '--sender-root', '/sender',
                         '--receiver-interface', '192.0.2.1', '--sender-interface', '192.0.2.2',
                         '--receiver-build', 'release', '--sender-build', 'release',
                         '--device', 'eth0', '--phc', '/dev/ptp0', '--profile', 'fixture.pcap',
                         '--output', str(output)]
            for port in ('-1', '65536'):
                with self.subTest(port=port), patch.object(sys, 'argv', arguments + ['--port', port]), \
                     patch('run_wire_capture.remote') as remote, \
                     contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        main()
                    self.assertEqual(error.exception.code, 2)
                    remote.assert_not_called()
                    self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
