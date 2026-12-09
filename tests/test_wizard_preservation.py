"""Wizard writes use temporary fixtures only; no Docker daemon is required."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.env_secrets import SECRET_KEYS
from tools.init_env import initialize

ROOT = Path(__file__).resolve().parents[1]


class WizardPreservationTests(unittest.TestCase):
    def fixture(self, root):
        text = ''.join(f'{key}=fixture-{key}\n' for key in sorted(SECRET_KEYS))
        text += ('# advanced configuration\nAIO_ANIME_REPLICAS=1\nAIO_TUNNEL_REPLICAS=0\n'
                 'CUSTOM_KEY="literal $value"\nUSENET_PASS_B64=Zml4dHVyZQ==\n'
                 "TMDB_API_KEY='saved key' # keep this comment\n"
                 'BASE_URL=https://fixture.invalid # public endpoint\n')
        (root / '.env').write_text(text)
        return text

    def test_only_entered_fields_change_and_comments_survive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = self.fixture(root)
            initialize(root, {'BASE_URL': 'https://new.invalid', 'TMDB_API_KEY': ''})
            self.assertEqual((root / '.env').read_text(), original.replace('https://fixture.invalid', 'https://new.invalid'))
            if os.name != 'nt':
                self.assertEqual((root / '.env').stat().st_mode & 0o777, 0o600)

    def test_blank_answers_preserve_file_and_new_install_retains_template(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = self.fixture(root)
            self.assertFalse(initialize(root, {'TMDB_API_KEY': ''}))
            self.assertEqual((root / '.env').read_text(), original)
            (root / '.env').unlink()
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\n# template comment\n')
            initialize(root, {'TMDB_API_KEY': 'fixture-new'})
            saved = (root / '.env').read_text()
            self.assertIn('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\n# template comment\n', saved)
            self.assertIn('TMDB_API_KEY=fixture-new\n', saved)
            for key in SECRET_KEYS:
                self.assertIn(f'{key}=', saved)

    def test_invalid_input_and_failed_replace_leave_original_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = self.fixture(root)
            for updates in ({'SECRET_KEY': 'replace'}, {'TMDB_API_KEY': 'one\nSECRET_KEY=two'}, {'BASE_URL': '$OTHER'}):
                with self.assertRaises(ValueError):
                    initialize(root, updates)
                self.assertEqual((root / '.env').read_text(), original)
            with patch('tools.init_env.os.replace', side_effect=OSError('fixture failure')):
                with self.assertRaises(OSError):
                    initialize(root, {'TMDB_API_KEY': 'fixture-new'})
            self.assertEqual((root / '.env').read_text(), original)
            self.assertEqual(list(root.glob('.env-*')), [])

    def test_stdin_protocol_including_blank_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = self.fixture(root)
            for answers in ('\n\n\n\n', 'https://new.invalid\n\n\n\n'):
                result = subprocess.run([sys.executable, str(ROOT / 'tools/wizard_env.py')],
                                        cwd=root, input=answers, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('fixture-', result.stdout + result.stderr)
            self.assertEqual((root / '.env').read_text(), original.replace('https://fixture.invalid', 'https://new.invalid'))

    def test_updated_quoted_values_keep_only_actual_inline_comment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            with (root / '.env').open('a') as stream:
                stream.write('TVDB_API_KEY="old # literal" # real comment\n')
            initialize(root, {'TVDB_API_KEY': 'fixture-new'})
            self.assertIn('TVDB_API_KEY=fixture-new # real comment\n', (root / '.env').read_text())


if __name__ == '__main__':
    unittest.main()
