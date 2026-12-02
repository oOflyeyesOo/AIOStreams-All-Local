"""Tests for the Docker Compose .env preflight initializer."""
import os
from pathlib import Path
import tempfile
import unittest

from tools.env_secrets import INTERNAL_SECRET_DEFAULTS
from tools.init_env import initialize


SECRET_KEYS = set(INTERNAL_SECRET_DEFAULTS) | {'ADDON_PASSWORD'}


class EnvironmentSetupTests(unittest.TestCase):
    def test_first_run_generates_secrets_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text(
                'COMPOSE_PROFILES=core\nADDON_PASSWORD=\n'
                '# SECRET_KEY=weak-template-value\nCUSTOM_SETTING=keep-me\n'
            )

            self.assertTrue(initialize(root))
            first = (root / '.env').read_text()
            values = self._values(root / '.env')
            self.assertEqual(values['COMPOSE_PROFILES'], 'core')
            self.assertEqual(values['CUSTOM_SETTING'], 'keep-me')
            self._assert_generated_secrets(values)
            if os.name != 'nt':
                self.assertEqual((root / '.env').stat().st_mode & 0o777, 0o600)

            self.assertFalse(initialize(root))
            self.assertEqual((root / '.env').read_text(), first)

    def test_existing_values_and_unknown_settings_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('COMPOSE_PROFILES=core\n')
            (root / '.env').write_text(
                'ADDON_PASSWORD=fixture-addon-password\n'
                'SECRET_KEY=fixture-existing-secret\n'
                'POSTGRES_PASSWORD=fixture-existing-db-password\n'
                'PROWLARR_API_KEY=fixture-existing-prowlarr-key\n'
                'POSTERSPLUS_ACCESS_KEY=fixture-existing-posters-key\n'
                'STREMTHRU_AUTH=fixture-existing-stremthru-auth\n'
                'CUSTOM_SETTING=preserve-this\n'
            )

            self.assertFalse(initialize(root))
            values = self._values(root / '.env')
            self.assertEqual(values['ADDON_PASSWORD'], 'fixture-addon-password')
            self.assertEqual(values['SECRET_KEY'], 'fixture-existing-secret')
            self.assertEqual(values['POSTGRES_PASSWORD'], 'fixture-existing-db-password')
            self.assertEqual(values['CUSTOM_SETTING'], 'preserve-this')

    def test_known_weak_defaults_are_replaced_without_rotating_other_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('COMPOSE_PROFILES=core\n')
            existing = {
                'ADDON_PASSWORD': 'admin',
                'SECRET_KEY': next(iter(INTERNAL_SECRET_DEFAULTS['SECRET_KEY'])),
                'POSTGRES_PASSWORD': 'postgres_supersecret_db_pass_2026',
                'PROWLARR_API_KEY': 'prowlarr_internal_secret_key_99',
                'POSTERSPLUS_ACCESS_KEY': 'admin',
                'STREMTHRU_AUTH': '   ',
                'CUSTOM_SETTING': 'unchanged',
            }
            (root / '.env').write_text(''.join(f'{key}={value}\n' for key, value in existing.items()))

            self.assertTrue(initialize(root))
            values = self._values(root / '.env')
            self._assert_generated_secrets(values)
            self.assertEqual(values['CUSTOM_SETTING'], 'unchanged')
            generated = {key: values[key] for key in SECRET_KEYS}

            self.assertFalse(initialize(root))
            values_after = self._values(root / '.env')
            self.assertEqual({key: values_after[key] for key in SECRET_KEYS}, generated)

    def test_existing_stack_data_keeps_legacy_placeholder_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'data' / 'aiostreams'
            state.mkdir(parents=True)
            (state / 'aiostreams_install.json').write_text('{"uuid":"fixture"}')
            (root / '.env.example').write_text('COMPOSE_PROFILES=core\n')
            legacy = {
                key: next(iter(values))
                for key, values in INTERNAL_SECRET_DEFAULTS.items()
            }
            legacy['ADDON_PASSWORD'] = 'admin'
            (root / '.env').write_text(''.join(f'{key}={value}\n' for key, value in legacy.items()))
            self.assertFalse(initialize(root))
            self.assertEqual(self._values(root / '.env'), legacy)

    def test_symlink_and_duplicate_secret_entries_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('ADDON_PASSWORD=\n')
            outside = root / 'outside'
            outside.write_text('ADDON_PASSWORD=must-stay\n')
            try:
                (root / '.env').symlink_to(outside)
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            with self.assertRaisesRegex(ValueError, 'symlink'):
                initialize(root)
            self.assertEqual(outside.read_text(), 'ADDON_PASSWORD=must-stay\n')
            (root / '.env').unlink()
            (root / '.env').write_text('ADDON_PASSWORD=one\nADDON_PASSWORD=two\n')
            with self.assertRaisesRegex(ValueError, 'duplicate ADDON_PASSWORD'):
                initialize(root)

    @staticmethod
    def _values(path):
        return {
            key: value
            for line in path.read_text().splitlines()
            if '=' in line and not line.lstrip().startswith('#')
            for key, value in [line.split('=', 1)]
        }

    def _assert_generated_secrets(self, values):
        for key in SECRET_KEYS:
            with self.subTest(key=key):
                self.assertRegex(values[key], r'^[0-9a-f]{64}$')


if __name__ == '__main__':
    unittest.main()
