"""Tests for the Docker Compose .env preflight initializer."""
import os
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from init.service_inventory import migrate_compose_profiles
from tools.env_secrets import INTERNAL_SECRET_DEFAULTS, parse_env_line, parse_env_text
from tools.init_env import initialize


SECRET_KEYS = set(INTERNAL_SECRET_DEFAULTS) | {'ADDON_PASSWORD'}


class EnvironmentSetupTests(unittest.TestCase):
    def test_complete_template_is_copied_even_when_no_secret_is_generated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = ''.join(f'{key}=fixture-{key}\n' for key in sorted(SECRET_KEYS))
            (root / '.env.example').write_text(template)
            self.assertTrue(initialize(root))
            self.assertEqual((root / '.env').read_text(), template)
            self.assertFalse(initialize(root))

    def test_missing_env_with_saved_data_requires_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'data').mkdir()
            (root / 'data' / 'state').write_text('fixture')
            (root / '.env.example').write_text('ADDON_PASSWORD=\n')
            with self.assertRaisesRegex(ValueError, 'restore .env'):
                initialize(root)
            self.assertFalse((root / '.env').exists())

    def test_dotenv_syntax_preserves_real_secrets_and_replaces_commented_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text(
                '\ufeffexport SECRET_KEY = "fixture-secret" # keep\n'
                "ADDON_PASSWORD = 'admin' # replace\n"
                'POSTGRES_PASSWORD=postgres # replace\n', encoding='utf-8')
            initialize(root)
            text = (root / '.env').read_text()
            self.assertIn('export SECRET_KEY = "fixture-secret" # keep', text)
            self.assertNotIn("'admin'", text)
            self.assertNotIn('=postgres #', text)
            self.assertFalse(initialize(root))

    def test_appliance_rejects_quoted_defaults_and_duplicate_secrets(self):
        script = Path(__file__).resolve().parents[1] / 'docker/all-in-one/prepare_env.py'
        spec = importlib.util.spec_from_file_location('fixture_prepare_env', script)
        appliance = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(appliance)
        for contents, error in [
            ("ADDON_PASSWORD='admin' # default\n", 'unique ADDON_PASSWORD'),
            ('ADDON_PASSWORD=fixture\nSECRET_KEY=one\nexport SECRET_KEY=two\n', 'duplicate SECRET_KEY'),
        ]:
            with self.subTest(error=error), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / '.env.example').write_text('ADDON_PASSWORD=\n')
                (root / '.env').write_text(contents)
                with self.assertRaisesRegex(ValueError, error):
                    appliance.prepare(root, root / 'data', {})
                self.assertEqual((root / '.env').read_text(), contents)

    def test_appliance_preserves_spaced_exported_secret_on_first_prepare(self):
        script = Path(__file__).resolve().parents[1] / 'docker/all-in-one/prepare_env.py'
        spec = importlib.util.spec_from_file_location('fixture_prepare_env', script)
        appliance = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(appliance)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('ADDON_PASSWORD=\nSECRET_KEY=\n')
            (root / '.env').write_text(
                '\ufeffADDON_PASSWORD=fixture-password\n'
                'export SECRET_KEY = "fixture-existing-secret" # keep\n', encoding='utf-8')
            # Link creation requires privileges on Windows; exercise the real writer.
            with patch.object(Path, 'symlink_to'):
                appliance.prepare(root, root / 'data', {})
            saved = (root / 'data' / '.env').read_text()
            self.assertIn('export SECRET_KEY = "fixture-existing-secret" # keep', saved)
            self.assertNotIn('\nSECRET_KEY=', saved)

    def test_first_run_generates_secrets_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text(
                'AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\nADDON_PASSWORD=\n'
                '# SECRET_KEY=weak-template-value\nCUSTOM_SETTING=keep-me\n'
            )

            self.assertTrue(initialize(root))
            first = (root / '.env').read_text()
            values = self._values(root / '.env')
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '0')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '0')
            self.assertEqual(values['CUSTOM_SETTING'], 'keep-me')
            self._assert_generated_secrets(values)
            if os.name != 'nt':
                self.assertEqual((root / '.env').stat().st_mode & 0o777, 0o600)

            self.assertFalse(initialize(root))
            self.assertEqual((root / '.env').read_text(), first)

    def test_existing_values_and_unknown_settings_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\n')
            (root / '.env').write_text(
                'AIO_CONTROL_TOKEN=fixture-control-token\n'
                'ADDON_PASSWORD=fixture-addon-password\n'
                'SECRET_KEY=fixture-existing-secret\n'
                'POSTGRES_PASSWORD=fixture-existing-db-password\n'
                'PROWLARR_API_KEY=fixture-existing-prowlarr-key\n'
                'PICTORIUM_ADMIN_TOKEN=fixture-existing-pictorium-token\n'
                'BTTRSUBS_CONFIG_SECRET=fixture-existing-bttrsubs-secret\n'
                'YOMI_ADMIN_TOKEN=fixture-existing-yomi-admin-token\n'
                'REDIS_PASSWORD=fixture-existing-redis-password\n'
                'JIKAN_TYPESENSE_API_KEY=fixture-existing-jikan-typesense-key\n'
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
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\n')
            existing = {
                'ADDON_PASSWORD': 'admin',
                'SECRET_KEY': next(iter(INTERNAL_SECRET_DEFAULTS['SECRET_KEY'])),
                'POSTGRES_PASSWORD': 'postgres_supersecret_db_pass_2026',
                'PROWLARR_API_KEY': 'prowlarr_internal_secret_key_99',
                'PICTORIUM_ADMIN_TOKEN': 'admin',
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
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\n')
            legacy = {
                # Empty unsafe-sets (e.g. BTTRSUBS_CONFIG_SECRET) have no known
                # placeholder value; any fixture string serves as the preset value.
                key: next(iter(values), 'fixture-legacy-secret')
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

    def test_legacy_compose_profiles_migration_table_and_idempotency(self):
        cases = [
            ('core', {}, '0', '0', None),
            ('scrapers', {}, '0', '0', None),
            ('anime', {}, '1', '0', 'true'),
            ('anime-db', {}, '1', '0', 'true'),
            ('all', {}, '1', '0', 'true'),
            ('tunnel', {}, '0', '1', None),
            ('"scrapers,anime-db,tunnel" # legacy comment', {}, '1', '1', 'true'),
            (' core , anime , anime , tunnel ', {}, '1', '1', 'true'),
            ('anime', {'ENABLE_ANIME_SOURCES': 'false'}, '1', '0', None),
            ('core', {'CLOUDFLARE_TUNNEL_TOKEN': 'eyJ0b2siOiIxIn0='}, '0', '1', None),
        ]
        for raw, extra, want_anime, want_tunnel, want_sources in cases:
            with self.subTest(raw=raw, extra=extra):
                existing = {'COMPOSE_PROFILES': raw, **extra}
                updates, remove_keys = migrate_compose_profiles(existing)
                self.assertEqual(remove_keys, {'COMPOSE_PROFILES'})
                self.assertEqual(updates['AIO_ANIME_REPLICAS'], want_anime)
                self.assertEqual(updates['AIO_TUNNEL_REPLICAS'], want_tunnel)
                if want_sources is None:
                    self.assertNotIn('ENABLE_ANIME_SOURCES', updates)
                else:
                    self.assertEqual(updates['ENABLE_ANIME_SOURCES'], want_sources)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\nENABLE_ANIME_SOURCES=false\nADDON_PASSWORD=\n')
            (root / '.env').write_text(
                'ADDON_PASSWORD=fixture-addon-password\n'
                'SECRET_KEY=fixture-existing-secret\n'
                'POSTGRES_PASSWORD=fixture-existing-db-password\n'
                'PROWLARR_API_KEY=fixture-existing-prowlarr-key\n'
                'PICTORIUM_ADMIN_TOKEN=fixture-existing-pictorium-token\n'
                'CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoiMSJ9\n'
                'COMPOSE_PROFILES="scrapers,anime-db,tunnel" # legacy comment\n'
            )
            self.assertTrue(initialize(root))
            first = (root / '.env').read_text()
            self.assertNotIn('COMPOSE_PROFILES=', first)
            values = self._values(root / '.env')
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '1')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '1')
            self.assertEqual(values['ENABLE_ANIME_SOURCES'], 'true')
            self.assertFalse(initialize(root))
            self.assertEqual((root / '.env').read_text(), first)

    def test_tunnel_replicas_derived_from_token_in_migration_helper(self):
        updates, _ = migrate_compose_profiles({'AIO_TUNNEL_REPLICAS': '0'}, {'CLOUDFLARE_TUNNEL_TOKEN': 'eyJhIjoiMSJ9'})
        self.assertEqual(updates['AIO_TUNNEL_REPLICAS'], '1')
        cleared, _ = migrate_compose_profiles({'AIO_TUNNEL_REPLICAS': '1', 'CLOUDFLARE_TUNNEL_TOKEN': 'eyJhIjoiMSJ9'}, {'CLOUDFLARE_TUNNEL_TOKEN': ''})
        self.assertEqual(cleared['AIO_TUNNEL_REPLICAS'], '0')

    def test_replica_flags_normalized_and_tunnel_reset_without_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\nCLOUDFLARE_TUNNEL_TOKEN=\nADDON_PASSWORD=\n')
            (root / '.env').write_text(
                'ADDON_PASSWORD=fixture-addon-password\n'
                'SECRET_KEY=fixture-existing-secret\n'
                'POSTGRES_PASSWORD=fixture-existing-db-password\n'
                'PROWLARR_API_KEY=fixture-existing-prowlarr-key\n'
                'PICTORIUM_ADMIN_TOKEN=fixture-existing-pictorium-token\n'
                'AIO_ANIME_REPLICAS=yes\n'
                'AIO_TUNNEL_REPLICAS=true\n'
                'CLOUDFLARE_TUNNEL_TOKEN=\n'
            )
            self.assertTrue(initialize(root))
            values = self._values(root / '.env')
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '1')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '0')
            self.assertFalse(initialize(root))

    def test_env_example_drops_dead_search_vars_and_documents_mem_limits(self):
        root = Path(__file__).resolve().parents[1]
        env_example = (root / '.env.example').read_text(encoding='utf-8')
        for dead_key in (
            'SEARCH_TIMEOUT',
            'SEARCH_WORKERS',
            'SEARCH_CACHE_TTL',
            'SEARCH_FAILURE_COOLDOWN',
        ):
            self.assertNotRegex(env_example, rf'(?m)^#?\s*{dead_key}=')

        expected_mem_limits = (
            'ZILEAN_MEM_LIMIT',
            'FLARESOLVERR_MEM_LIMIT',
            'AIOMETADATA_MEM_LIMIT',
            'AIOSTREAMS_MEM_LIMIT',
            'POSTGRES_MEM_LIMIT',
            'PICTORIUM_MEM_LIMIT',
        )
        compose_text = (root / 'docker-compose.yml').read_text(encoding='utf-8')
        manager_text = (root / 'compose.manager.yml').read_text(encoding='utf-8')
        for key in expected_mem_limits:
            with self.subTest(key=key):
                self.assertRegex(env_example, rf'(?m)^#?\s*{key}=')
                self.assertIn(f'${{{key}:-', compose_text)
                self.assertIn(f'${{{key}:-', manager_text)

    def test_env_example_and_compose_variable_parity(self):
        import re
        root = Path(__file__).resolve().parents[1]
        env_example = (root / '.env.example').read_text(encoding='utf-8')
        compose_text = (root / 'docker-compose.yml').read_text(encoding='utf-8')
        manager_text = (root / 'compose.manager.yml').read_text(encoding='utf-8')

        var_re = re.compile(r'\$\{([A-Z0-9_]+)(?:[:\-?][^}]*)?\}')
        compose_vars = set(var_re.findall(compose_text))
        manager_vars = set(var_re.findall(manager_text))

        env_documented = set(re.findall(r'(?m)^#?\s*([A-Z][A-Z0-9_]*)=', env_example))
        env_commented = set(re.findall(r'(?m)^#\s*([A-Z][A-Z0-9_]*)=', env_example))

        for var in sorted(compose_vars | manager_vars):
            if var.startswith('PORT_') or var.endswith('_MEM_LIMIT') or var == 'TRUSTED_IPS':
                with self.subTest(var=var):
                    self.assertIn(var, env_documented, f'{var} missing from .env.example')

        for var in sorted(env_commented):
            with self.subTest(commented_var=var):
                self.assertIn(var, compose_vars, f'Commented .env.example key {var} is not wired in docker-compose.yml')


class ParseEnvLineTests(unittest.TestCase):
    def test_basic_and_quoted_values(self):
        cases = [
            ('KEY=value', ('KEY', 'value')),
            ('KEY="value"', ('KEY', 'value')),
            ("KEY='value'", ('KEY', 'value')),
            ('KEY=\'"abc"\'', ('KEY', '"abc"')),
            ('KEY=my\'pass"', ('KEY', 'my\'pass"')),
            ('  KEY  =  value  ', ('KEY', 'value')),
            ('KEY=', ('KEY', '')),
            ('KEY=a=b=c', ('KEY', 'a=b=c')),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(parse_env_line(line), expected)

    def test_export_prefix_is_removed_from_key(self):
        self.assertEqual(parse_env_line('export KEY=value'), ('KEY', 'value'))
        self.assertEqual(parse_env_line('export\tKEY=value'), ('KEY', 'value'))
        # A key that merely starts with "export" is untouched.
        self.assertEqual(parse_env_line('exportFOO=bar'), ('exportFOO', 'bar'))

    def test_inline_hash_is_kept_and_comments_are_skipped(self):
        self.assertEqual(parse_env_line('KEY=va#l # keep'), ('KEY', 'va#l # keep'))
        for line in ('# comment', '', '   ', 'NOEQUALS', '=value', 'export =x', None):
            with self.subTest(line=line):
                self.assertIsNone(parse_env_line(line))

    def test_parse_env_text_last_wins(self):
        self.assertEqual(
            parse_env_text(['A=1', '# skip me', 'B=2', 'A=3']),
            {'A': '3', 'B': '2'},
        )


if __name__ == '__main__':
    unittest.main()
