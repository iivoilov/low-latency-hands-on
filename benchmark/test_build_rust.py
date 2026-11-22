import unittest

from build_rust import release_profile


class ProfileProvenanceTests(unittest.TestCase):
    def test_defaults_retain_current_cargo_profile(self):
        self.assertEqual(release_profile({}), {'opt_level': 3, 'lto': False, 'codegen_units': 16})

    def test_lto_and_codegen_overrides_are_not_misreported_as_defaults(self):
        for mode in ['thin', 'fat', 'off']:
            self.assertEqual(release_profile({'CARGO_PROFILE_RELEASE_LTO': mode,
                                              'CARGO_PROFILE_RELEASE_CODEGEN_UNITS': '8'}),
                             {'opt_level': 3, 'lto': mode, 'codegen_units': 8})
        self.assertIs(release_profile({'CARGO_PROFILE_RELEASE_LTO': 'true'})['lto'], True)
        self.assertEqual(release_profile({'CARGO_PROFILE_RELEASE_OPT_LEVEL': 's'})['opt_level'], 's')

    def test_invalid_overrides_fail_before_recording_false_provenance(self):
        for values in [{'CARGO_PROFILE_RELEASE_LTO': 'full'},
                       {'CARGO_PROFILE_RELEASE_OPT_LEVEL': 'fast'},
                       {'CARGO_PROFILE_RELEASE_CODEGEN_UNITS': '0'}]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                release_profile(values)


if __name__ == '__main__':
    unittest.main()
