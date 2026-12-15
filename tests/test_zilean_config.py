"""Regression checks for independent Zilean search and ingestion controls."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = (
    'ENABLE_DMM', 'ZILEAN_ENABLE_SCRAPING', 'ZILEAN_SCRAPE_SCHEDULE',
    'ZILEAN_CPU_LIMIT', 'ZILEAN_CPU_SHARES', 'ZILEAN_MEM_LIMIT',
    'ZILEAN_THREADS', 'ZILEAN_BATCH_SIZE', 'ZILEAN_GC_SERVER',
)


class ZileanConfigurationTests(unittest.TestCase):
    def test_appliance_forwards_controls_without_overwriting_saved_values(self):
        service = yaml.safe_load((ROOT / 'docker-compose.aio.yml').read_text())['services']['aio-stack']
        template = (ROOT / '.env.example').read_text()
        for key in CONTROLS:
            with self.subTest(key=key):
                self.assertIn(f'{key}=${{{key}:-}}', service['environment'])
                self.assertRegex(template, rf'(?m)^(?:# )?{key}=')

    def test_saved_controls_survive_empty_outer_environment(self):
        spec = importlib.util.spec_from_file_location('zilean_prepare_env', ROOT / 'docker/all-in-one/prepare_env.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            (root / '.env.example').write_text((ROOT / '.env.example').read_text(encoding='utf-8'), encoding='utf-8')
            module.prepare(root, data, {'ADDON_PASSWORD': 'fixture-master-password', 'ENABLE_DMM': 'true', 'ZILEAN_ENABLE_SCRAPING': 'false', 'ZILEAN_GC_SERVER': '0'})
            module.prepare(root, data, {key: '' for key in CONTROLS})
            values = dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
            self.assertEqual(values['ENABLE_DMM'], 'true')
            self.assertEqual(values['ZILEAN_ENABLE_SCRAPING'], 'false')
            self.assertEqual(values['ZILEAN_GC_SERVER'], '0')

    @unittest.skipUnless(shutil.which('docker'), 'Docker Compose CLI required for interpolation checks')
    def test_compose_interpolation_matrix(self):
        available = subprocess.run(['docker', 'compose', 'version'], capture_output=True)
        if available.returncode:
            self.skipTest('Docker Compose plugin unavailable')
        cases = [({}, 'true'), ({'ZILEAN_CPU_LIMIT': ''}, 'true'), ({'ZILEAN_CPU_LIMIT': '0.5'}, 'true'), ({'ENABLE_DMM': 'false'}, 'false'),
                 ({'ENABLE_DMM': 'true', 'ZILEAN_ENABLE_SCRAPING': 'false'}, 'false'),
                 ({'ENABLE_DMM': 'false', 'ZILEAN_ENABLE_SCRAPING': 'false'}, 'false'),
                 ({'ENABLE_DMM': 'false', 'ZILEAN_ENABLE_SCRAPING': 'true',
                   'ZILEAN_GC_SERVER': '1', 'ZILEAN_BATCH_SIZE': '750', 'ZILEAN_CPU_LIMIT': '0.75'}, 'true')]
        with tempfile.TemporaryDirectory() as directory:
            empty = Path(directory) / 'empty.env'
            empty.write_text('')
            for compose in ('docker-compose.yml', 'compose.manager.yml'):
                for overrides, expected in cases:
                    with self.subTest(compose=compose, overrides=overrides):
                        env = {k: v for k, v in os.environ.items() if k not in CONTROLS and not k.startswith('COMPOSE_')}
                        env.update(overrides)
                        result = subprocess.run(['docker', 'compose', '--env-file', str(empty), '-f', str(ROOT / compose), 'config', '--format', 'json'], env=env, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, 'Compose validation failed')
                        service = json.loads(result.stdout)['services']['zilean']
                        self.assertEqual(service['environment']['Zilean__Dmm__EnableScraping'], expected)
                        self.assertEqual(service['environment']['DOTNET_gcServer'], overrides.get('ZILEAN_GC_SERVER', '0'))
                        self.assertEqual(service['environment']['Zilean__Parsing__BatchSize'], overrides.get('ZILEAN_BATCH_SIZE', '5000'))
                        self.assertEqual(float(service['cpus']), float(overrides.get('ZILEAN_CPU_LIMIT') or '1.0'))
                        self.assertEqual(float(service['deploy']['resources']['limits']['cpus']), float(service['cpus']))
                        self.assertFalse(service.get('cpuset'), 'CPU quota must not pin Zilean to one core')


if __name__ == '__main__':
    unittest.main()
