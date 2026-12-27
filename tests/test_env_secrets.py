#!/usr/bin/env python3
"""Unit tests for tools/env_secrets.py."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import env_secrets


class TestEnvSecrets(unittest.TestCase):
    def test_normalized_value_edge_cases(self):
        self.assertEqual(env_secrets.normalized_value(None), "")
        self.assertEqual(env_secrets.normalized_value(123), "")
        self.assertEqual(env_secrets.normalized_value('""'), "")
        self.assertEqual(env_secrets.normalized_value("''"), "")
        self.assertEqual(env_secrets.normalized_value('"abc" # inline'), "abc")
        self.assertEqual(env_secrets.normalized_value(r'"abc\"def"'), r'abc\"def')
        self.assertEqual(env_secrets.normalized_value("plain # comment"), "plain")
        self.assertEqual(env_secrets.normalized_value('"unterminated'), '"unterminated')

    def test_parse_settings_rejects_duplicate_secret_keys(self):
        with self.assertRaises(ValueError):
            env_secrets.parse_settings([
                "SECRET_KEY=first",
                "export SECRET_KEY=second",
            ])

        parsed = env_secrets.parse_settings([
            "FOO=one",
            "FOO=two",
            "export POSTGRES_PASSWORD=custom_pw",
        ])
        self.assertEqual(parsed["FOO"], "two")
        self.assertEqual(parsed["POSTGRES_PASSWORD"], "custom_pw")

    def test_has_saved_stack_data_ignores_env_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(env_secrets.has_saved_stack_data(root / "missing"))
            (root / ".env").write_text("SECRET_KEY=abc\n", encoding="utf-8")
            (root / ".env-backup").write_text("SECRET_KEY=abc\n", encoding="utf-8")
            self.assertFalse(env_secrets.has_saved_stack_data(root))

            nested = root / "aiostreams" / "db.sqlite"
            nested.parent.mkdir(parents=True)
            nested.write_text("data", encoding="utf-8")
            self.assertTrue(env_secrets.has_saved_stack_data(root))

    def test_has_saved_stack_data_handles_permission_errors_gracefully(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            restricted = root / "restricted"
            restricted.mkdir()
            readable = root / "readable"
            readable.mkdir()
            (readable / "state.db").write_text("ok", encoding="utf-8")

            real_scandir = os.scandir

            def flaky_scandir(path):
                if Path(path) == restricted:
                    raise PermissionError("access denied")
                return real_scandir(path)

            with patch.object(env_secrets.os, "scandir", side_effect=flaky_scandir):
                self.assertTrue(env_secrets.has_saved_stack_data(root))

            with patch.object(env_secrets.os, "scandir", side_effect=PermissionError("denied")):
                self.assertFalse(env_secrets.has_saved_stack_data(root))

    def test_secrets_to_preserve_and_missing_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {
                "SECRET_KEY": "e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09",
                "POSTGRES_PASSWORD": "postgres_supersecret_db_pass_2026",
                "PROWLARR_API_KEY": "custom_prowlarr_key",
                "ADDON_PASSWORD": "admin",
            }
            # Without saved stack data, nothing is preserved.
            self.assertEqual(env_secrets.secrets_to_preserve(root, values, include_addon_password=True), set())

            # With saved stack data, empty or weak default secrets are preserved.
            (root / "db.sqlite").write_text("sqlite", encoding="utf-8")
            preserved = env_secrets.secrets_to_preserve(root, values, include_addon_password=True)
            self.assertIn("SECRET_KEY", preserved)
            self.assertIn("POSTGRES_PASSWORD", preserved)
            self.assertIn("ADDON_PASSWORD", preserved)
            self.assertIn("BTTRSUBS_CONFIG_SECRET", preserved)
            self.assertNotIn("PROWLARR_API_KEY", preserved)

            generated = env_secrets.missing_secrets(
                values,
                include_addon_password=True,
                preserve_keys={"SECRET_KEY"},
            )
            self.assertNotIn("SECRET_KEY", generated)
            self.assertNotIn("PROWLARR_API_KEY", generated)
            self.assertEqual(len(generated["POSTGRES_PASSWORD"]), 64)
            self.assertEqual(len(generated["ADDON_PASSWORD"]), 64)
            self.assertEqual(len(generated["BTTRSUBS_CONFIG_SECRET"]), 64)


if __name__ == "__main__":
    unittest.main()
