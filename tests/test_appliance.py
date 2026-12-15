import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.usenet_config import credential

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_env', ROOT / 'docker/all-in-one/prepare_env.py')
prepare_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_env)


class ApplianceTests(unittest.TestCase):
    def test_environment_persists_and_encodes_nntp_password(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\nADDON_PASSWORD=\nSECRET_KEY=\nPOSTGRES_PASSWORD=\nPROWLARR_API_KEY=\nPICTORIUM_ADMIN_TOKEN=\nUSENET_ENABLED=false\nUSENET_HOST=\nUSENET_USER=\nUSENET_PASS=\nPREMIUMIZE_API_KEY=\n')
            (root / '.env').write_text('PREMIUMIZE_API_KEY=fixture-saved\n')
            password = "fixture$pass'\""
            prepare_env.prepare(root, data, {'AIO_ANIME_REPLICAS': '0', 'ADDON_PASSWORD': 'fixture-master-password', 'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture', 'USENET_USER': 'fixture-user', 'USENET_PASS': password})
            self.assertTrue((root / '.env').is_symlink())
            text = (data / '.env').read_text()
            self.assertNotIn(password, text)
            values = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
            self.assertEqual(credential(values, 'USENET_PASS'), password)
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '0')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '0')
            self.assertEqual(values['PREMIUMIZE_API_KEY'], 'fixture-saved')
            secrets_before_restart = {key: values[key] for key in prepare_env.INTERNAL_SECRET_DEFAULTS}
            prepare_env.prepare(root, data, {})
            self.assertEqual((data / '.env').read_text(), text)
            self.assertEqual(
                {key: dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines() if '=' in line)[key]
                 for key in secrets_before_restart},
                secrets_before_restart,
            )

    def test_appliance_restart_preserves_replica_flags_unless_explicitly_overridden(self):
        import yaml
        config = yaml.safe_load((ROOT / 'docker-compose.aio.yml').read_text())
        environment = config['services']['aio-stack']['environment']
        self.assertIn('AIO_ANIME_REPLICAS=${AIO_ANIME_REPLICAS:-}', environment)
        self.assertIn('AIO_TUNNEL_REPLICAS=${AIO_TUNNEL_REPLICAS:-}', environment)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            # Use the shipped template so fresh-install defaults are covered too.
            (root / '.env.example').write_text((ROOT / '.env.example').read_text(encoding='utf-8'), encoding='utf-8')
            default_environment = {'AIO_ANIME_REPLICAS': '', 'AIO_TUNNEL_REPLICAS': '', 'ADDON_PASSWORD': 'fixture-master-password'}
            prepare_env.prepare(root, data, default_environment)

            def saved():
                return dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines()
                            if '=' in line and not line.lstrip().startswith('#'))

            self.assertEqual(saved()['AIO_ANIME_REPLICAS'], '0')
            self.assertEqual(saved()['AIO_TUNNEL_REPLICAS'], '0')
            # Simulate the portal's saved choice before restarting the appliance.
            (data / '.env').write_text('AIO_ANIME_REPLICAS=1\nAIO_TUNNEL_REPLICAS=1\nCLOUDFLARE_TUNNEL_TOKEN=eyJtok\nPREMIUMIZE_API_KEY=fixture-only\n')
            prepare_env.prepare(root, data, default_environment)
            self.assertEqual(saved()['AIO_ANIME_REPLICAS'], '1')
            self.assertEqual(saved()['AIO_TUNNEL_REPLICAS'], '1')
            self.assertEqual(saved()['PREMIUMIZE_API_KEY'], 'fixture-only')
            prepare_env.prepare(root, data, {'AIO_ANIME_REPLICAS': '0'})
            self.assertEqual(saved()['AIO_ANIME_REPLICAS'], '0')
            self.assertEqual(saved()['PREMIUMIZE_API_KEY'], 'fixture-only')

    def test_prepare_migrates_legacy_profiles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            (root / '.env.example').write_text('AIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\nENABLE_ANIME_SOURCES=false\nCLOUDFLARE_TUNNEL_TOKEN=\nADDON_PASSWORD=\n')
            (root / '.env').write_text('COMPOSE_PROFILES="scrapers,anime-db,tunnel" # legacy comment\nADDON_PASSWORD=fixture-master-password\n')
            prepare_env.prepare(root, data, {})
            text = (data / '.env').read_text()
            values = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
            self.assertNotIn('COMPOSE_PROFILES', values)
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '1')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '1')
            self.assertEqual(values['ENABLE_ANIME_SOURCES'], 'true')

            # Idempotent re-run after migration removes COMPOSE_PROFILES.
            prepare_env.prepare(root, data, {})
            self.assertEqual((data / '.env').read_text(), text)

            # Legacy single 'scrapers' profile -> core always on, anime stays 0
            (data / '.env').write_text('COMPOSE_PROFILES=scrapers\nENABLE_ANIME_SOURCES=false\nADDON_PASSWORD=fixture-master-password\n')
            prepare_env.prepare(root, data, {})
            values = dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines() if '=' in line)
            self.assertNotIn('COMPOSE_PROFILES', values)
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '0')
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '0')
            self.assertEqual(values['ENABLE_ANIME_SOURCES'], 'false')

            # CLOUDFLARE_TUNNEL_TOKEN derives AIO_TUNNEL_REPLICAS=1; clearing token derives 0
            prepare_env.prepare(root, data, {'CLOUDFLARE_TUNNEL_TOKEN': 'eyJhIjoiMSJ9'})
            values = dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines() if '=' in line)
            self.assertEqual(values['AIO_TUNNEL_REPLICAS'], '1')

            # Incoming COMPOSE_PROFILES='all' in environment dict migrates to anime=1
            prepare_env.prepare(root, data, {'COMPOSE_PROFILES': 'all'})
            values = dict(line.split('=', 1) for line in (data / '.env').read_text().splitlines() if '=' in line)
            self.assertNotIn('COMPOSE_PROFILES', values)
            self.assertEqual(values['AIO_ANIME_REPLICAS'], '1')

    def test_prepare_generates_missing_internal_secrets_and_replaces_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            (root / '.env.example').write_text(
                'ADDON_PASSWORD=\nSECRET_KEY=\nPOSTGRES_PASSWORD=\nPROWLARR_API_KEY=\n'
                'PICTORIUM_ADMIN_TOKEN=\n'
            )
            (data / '.env').parent.mkdir(parents=True, exist_ok=True)
            (data / '.env').write_text(
                'ADDON_PASSWORD=fixture-master-password\n'
                'SECRET_KEY=e2c019d4536f9a039b56f8f1dfba8919634e2c8846bb1999252c79213bc01b09\n'
                'POSTGRES_PASSWORD=postgres_supersecret_db_pass_2026\n'
                'PROWLARR_API_KEY=prowlarr_internal_secret_key_99\n'
                'PICTORIUM_ADMIN_TOKEN=admin\n'
                'CUSTOM_SETTING=preserve-me\n'
            )
            prepare_env.prepare(root, data, {})
            saved = dict(
                line.split('=', 1) for line in (data / '.env').read_text().splitlines()
                if '=' in line and not line.startswith('#')
            )
            self.assertEqual(saved['ADDON_PASSWORD'], 'fixture-master-password')
            self.assertEqual(saved['CUSTOM_SETTING'], 'preserve-me')
            for key, unsafe_values in prepare_env.INTERNAL_SECRET_DEFAULTS.items():
                with self.subTest(key=key):
                    self.assertNotIn(saved[key], unsafe_values)
                    self.assertRegex(saved[key], r'^[0-9a-f]{64}$')
            generated = {key: saved[key] for key in prepare_env.INTERNAL_SECRET_DEFAULTS}
            prepare_env.prepare(root, data, {})
            saved_after_restart = dict(
                line.split('=', 1) for line in (data / '.env').read_text().splitlines()
                if '=' in line and not line.startswith('#')
            )
            self.assertEqual(
                {key: saved_after_restart[key] for key in generated},
                generated,
            )

    def test_prepare_preserves_legacy_secret_key_when_aiostreams_data_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            state = data / 'aiostreams'
            state.mkdir(parents=True)
            (state / 'aiostreams_install.json').write_text('{"uuid":"fixture"}')
            try:
                (root / 'probe').symlink_to(root / 'missing')
                (root / 'probe').unlink()
            except OSError:
                self.skipTest('Symlink creation requires OS permission')
            (root / '.env.example').write_text('ADDON_PASSWORD=\nSECRET_KEY=\n')
            legacy = {
                key: next(iter(values), 'legacy-fixture-secret')
                for key, values in prepare_env.INTERNAL_SECRET_DEFAULTS.items()
            }
            legacy['ADDON_PASSWORD'] = 'fixture-master-password'
            (data / '.env').write_text(''.join(f'{key}={value}\n' for key, value in legacy.items()))

            prepare_env.prepare(root, data, {})
            saved = dict(
                line.split('=', 1) for line in (data / '.env').read_text().splitlines()
                if '=' in line and not line.startswith('#')
            )
            self.assertEqual(
                {key: saved[key] for key in prepare_env.INTERNAL_SECRET_DEFAULTS},
                {key: legacy[key] for key in prepare_env.INTERNAL_SECRET_DEFAULTS},
            )

    def test_prepare_rejects_missing_or_default_addon_password(self):
        for password in ('', '   ', 'admin'):
            with self.subTest(password=password):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory) / 'app'
                    data = Path(directory) / 'data'
                    root.mkdir()
                    (root / '.env.example').write_text('ADDON_PASSWORD=\n')
                    if password:
                        (data / '.env').parent.mkdir(parents=True, exist_ok=True)
                        (data / '.env').write_text(f'ADDON_PASSWORD={password}\n')
                    with self.assertRaisesRegex(ValueError, 'unique ADDON_PASSWORD'):
                        prepare_env.prepare(root, data, {})

    def test_portal_service_is_readonly_and_cap_dropped_in_both_composes(self):
        import yaml
        for name in ('docker-compose.yml', 'compose.manager.yml'):
            config = yaml.safe_load((ROOT / name).read_text(encoding='utf-8'))
            portal = config['services']['portal']
            self.assertIs(portal.get('read_only'), True, name)
            self.assertEqual(portal.get('cap_drop'), ['ALL'], name)
            self.assertIn('/tmp', portal.get('tmpfs') or [], name)

    def test_entrypoint_uses_networked_portal_and_single_controller_setup(self):
        script = (ROOT / 'docker/all-in-one/entrypoint.sh').read_text()
        self.assertNotIn('--scale portal=0', script)
        self.assertNotIn('python3 -u /app/init/bootstrap/setup_stack.py', script)
        self.assertIn("'/^stack-bootstrap$/d'", script)
        self.assertIn("'/^bttrsubs$/d'", script)
        self.assertIn("v.get('deploy', {}).get('replicas') != 0", script)
        self.assertIn('docker compose build "${build_services[@]}"', script)
        self.assertIn('docker compose exec -T portal', script)
        self.assertNotIn('docker rm -f $(docker ps -aq)', script)
        # Controller and portal start before bulk image pulls/boot contention.
        ctl_idx = script.index('docker compose up -d --no-build --wait --wait-timeout 180 controller')
        portal_idx = script.index('docker compose up -d --no-deps --no-build --wait --wait-timeout 180 portal')
        pull_idx = script.index('python3 /app/docker/all-in-one/pull_images.py')
        stack_idx = script.index('docker compose up -d --remove-orphans --no-build --pull never --wait --wait-timeout 600 "${startup_services[@]}"')
        self.assertLess(ctl_idx, portal_idx)
        self.assertLess(portal_idx, pull_idx)
        self.assertLess(pull_idx, stack_idx)

    def test_appliance_dockerfile_copies_required_portal_assets(self):
        dockerfile = (ROOT / 'docker/all-in-one/Dockerfile').read_text()
        for entry in (
            'COPY docker-compose.yml /app/docker-compose.yml',
            'COPY .env.example /app/.env.example',
            'COPY index.html /app/index.html',
            'COPY dashboard.html /app/dashboard.html',
            'COPY app.webmanifest /app/app.webmanifest',
            'COPY assets/ /app/assets/',
            'COPY init/ /app/init/',
            'COPY templates/ /app/templates/',
            'COPY tools/ /app/tools/',
            'COPY docker/ /app/docker/',
        ):
            self.assertIn(entry, dockerfile)

    def test_check_appliance_prints_stderr_and_portal_diagnostics(self):
        script = (ROOT / 'tests/check_appliance.py').read_text()
        self.assertIn('proc.stderr', script)
        self.assertIn("'portal', 'controller'", script)

    def test_data_mounts_resolve_appliance_links_in_all_setup_containers(self):
        import yaml
        config = yaml.safe_load((ROOT / 'docker-compose.yml').read_text())
        for service in ('portal', 'controller', 'stack-bootstrap'):
            self.assertTrue(any(v.startswith('./data:/data') for v in config['services'][service]['volumes']), service)

    def test_appliance_entrypoint_dockerd_fallback_and_clean_shutdown(self):
        script = (ROOT / 'docker/all-in-one/entrypoint.sh').read_text(encoding='utf-8')
        # Fallback order: auto -> fuse-overlayfs -> vfs
        auto_idx = script.index('start_dockerd ""')
        fuse_idx = script.index('start_dockerd "fuse-overlayfs"')
        vfs_idx = script.index('start_dockerd "vfs"')
        self.assertLess(auto_idx, fuse_idx)
        self.assertLess(fuse_idx, vfs_idx)
        self.assertIn('command -v fuse-overlayfs', script)
        # Graceful 60s timeout on compose down (including test profile) and no mojibake
        self.assertIn('docker compose --profile test down -t 60', script)
        self.assertNotIn('âœ“', script)
        # cleanup() and cleanup_idle() must wait on stopped PIDs rather than exiting immediately
        self.assertIn('wait "$pid"', script)
        self.assertIn('stop_pid "$DOCKERD_PID"', script)
        self.assertIn('Stopping hung daemon and trying fallback', script)

    def test_prepare_allows_special_characters_in_passwords_and_sets_portal_bind_ip(self):
        for password in ("pa$ssword", "pa'ssword", 'pa"ssword', "pa$ss'word\"1"):
            with self.subTest(password=password), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'app'
                data = Path(directory) / 'data'
                root.mkdir()
                (root / '.env.example').write_text((ROOT / '.env.example').read_text(encoding='utf-8'), encoding='utf-8')
                with patch.object(Path, 'symlink_to'):
                    prepare_env.prepare(root, data, {
                        'ADDON_PASSWORD': password,
                        'POSTGRES_PASSWORD': 'db$pass"word',
                        'PORTAL_BIND_IP': '0.0.0.0',
                        'INTERNAL_BIND_IP': '0.0.0.0',
                    })
                saved = (data / '.env').read_text(encoding='utf-8')
                self.assertIn('PORTAL_BIND_IP=0.0.0.0', saved)
                self.assertIn("POSTGRES_PASSWORD='db$pass\"word'", saved)
                if '$' in password and "'" not in password:
                    self.assertIn(f"ADDON_PASSWORD='{password}'", saved)
                elif '$' in password:
                    escaped = password.replace('\\', '\\\\').replace('"', '\\"').replace('$', '$$')
                    self.assertIn(f'ADDON_PASSWORD="{escaped}"', saved)
                else:
                    self.assertIn(f"ADDON_PASSWORD={password}", saved)
                # Restart with empty env preserves saved password without crashing
                with patch.object(Path, 'symlink_to'):
                    prepare_env.prepare(root, data, {})
                self.assertEqual((data / '.env').read_text(encoding='utf-8'), saved)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'app'
            data = Path(directory) / 'data'
            root.mkdir()
            (root / '.env.example').write_text('ADDON_PASSWORD=\nBASE_URL=\n')
            with self.assertRaisesRegex(ValueError, 'unsupported configuration characters'):
                prepare_env.prepare(root, data, {'ADDON_PASSWORD': 'fixture-master-password', 'BASE_URL': 'https://example.com/$bad'})
            with self.assertRaisesRegex(ValueError, 'unsupported configuration characters'):
                prepare_env.prepare(root, data, {'ADDON_PASSWORD': 'bad\nEVIL=1'})

    def test_portal_auth_and_compose_hardening_defaults(self):
        import yaml
        env_example = (ROOT / '.env.example').read_text(encoding='utf-8')
        self.assertRegex(env_example, r'(?m)^PORTAL_AUTH_REQUIRED=true$')
        self.assertRegex(env_example, r'(?m)^PORTAL_BIND_IP=127\.0\.0\.1$')

        aio = yaml.safe_load((ROOT / 'docker-compose.aio.yml').read_text(encoding='utf-8'))['services']['aio-stack']
        self.assertIn('PORTAL_AUTH_REQUIRED=${PORTAL_AUTH_REQUIRED:-true}', aio['environment'])
        self.assertIn('PORTAL_BIND_IP=0.0.0.0', aio['environment'])
        self.assertTrue(any('PORT_PORTAL' in str(p) and str(p).endswith(':8088') for p in aio['ports']))

        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            doc = yaml.safe_load((ROOT / filename).read_text(encoding='utf-8'))
            services = doc['services']
            portal = services['portal']
            self.assertEqual(portal['ports'], ['${PORTAL_BIND_IP:-127.0.0.1}:${PORT_PORTAL:-8088}:8088'])
            self.assertIn('PORTAL_AUTH_REQUIRED=${PORTAL_AUTH_REQUIRED:-true}', portal['environment'])
            self.assertIn('DISCORD_WEBHOOK_URL=${DISCORD_WEBHOOK_URL:-}', portal['environment'])
            self.assertIn('ENABLE_ANIME_SOURCES=${ENABLE_ANIME_SOURCES:-}', portal['environment'])
            self.assertNotIn('DISCORD_WEBHOOK_URL=', portal['environment'])
            self.assertNotIn('ENABLE_ANIME_SOURCES=', portal['environment'])

            cloudflared = services['cloudflared']
            self.assertEqual(cloudflared['command'], 'tunnel run')
            self.assertIn('TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}', cloudflared['environment'])
            self.assertNotIn('--token', str(cloudflared['command']))

            init_configs = services['init-configs']
            self.assertIn('PROWLARR_API_KEY=${PROWLARR_API_KEY:-}', init_configs['environment'])
            cmd_text = ' '.join(init_configs['command']) if isinstance(init_configs['command'], list) else str(init_configs['command'])
            self.assertNotIn('777', cmd_text)
            self.assertIn('chmod 0600 /prowlarr/config.xml', cmd_text)
            self.assertIn('ENVIRON["PROWLARR_API_KEY"]', cmd_text)

            for svc_name in ('controller', 'stack-bootstrap', 'cloudflared'):
                self.assertIn('mem_limit', services[svc_name], f'{filename}:{svc_name} missing mem_limit')
            for svc_name in ('pictorium',):
                self.assertIn('healthcheck', services[svc_name], f'{filename}:{svc_name} missing healthcheck')
            for svc_name, svc in services.items():
                # flaresolverr deliberately omits no-new-privileges: its
                # browser sandbox needs user-namespace clone, which the
                # flag blocks (Byparr's Camoufox died with EPERM under it).
                if svc_name != 'flaresolverr':
                    self.assertIn('no-new-privileges:true', svc.get('security_opt', []), f'{filename}:{svc_name} missing no-new-privileges')
                # pictorium deliberately omits pids_limit: its
                # worker-thread pools crash-loop under a tight PID cap.
                if svc_name != 'pictorium':
                    self.assertIn('pids_limit', svc, f'{filename}:{svc_name} missing pids_limit')

    def test_aiostreams_entrypoint_handles_null_substrings_and_logs_patch_errors(self):
        script = (ROOT / 'docker/aiostreams/entrypoint.sh').read_text(encoding='utf-8')
        self.assertNotIn('*null*', script)
        self.assertNotIn('*undefined*', script)
        self.assertNotIn('catch (err) {}', script)
        self.assertIn('Warning: runtime patch failed', script)

    def test_compose_cap_drop_read_only_and_secret_interpolation_hardening(self):
        import re
        import yaml

        env_example = (ROOT / '.env.example').read_text(encoding='utf-8')
        self.assertRegex(env_example, r'(?m)^#\s*TRUSTED_IPS=loopback,linklocal,uniquelocal$')

        cap_drop_services = (
            'stack-check', 'controller', 'portal', 'stack-bootstrap', 'cloudflared',
            'anime-kitsu', 'lumiere-db', 'jikan-typesense', 'pictorium', 'bttrsubs',
        )
        read_only_services = ('stack-check', 'controller', 'cloudflared')
        secret_default_re = re.compile(
            r'\$\{[A-Z0-9_]*(?:PASSWORD|SECRET|API_KEY|ADMIN_TOKEN|TUNNEL_TOKEN):-(?!\$\{SECRET_KEY:-\}\})([^}]+)\}'
        )

        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            raw_text = (ROOT / filename).read_text(encoding='utf-8')
            self.assertEqual(secret_default_re.findall(raw_text), [], f'{filename} has non-empty secret default')
            services = yaml.safe_load(raw_text)['services']

            for svc_name in cap_drop_services:
                self.assertEqual(services[svc_name].get('cap_drop'), ['ALL'], f'{filename}:{svc_name} missing cap_drop ALL')
            for svc_name in read_only_services:
                self.assertTrue(services[svc_name].get('read_only'), f'{filename}:{svc_name} missing read_only')
                self.assertIn('/tmp', services[svc_name].get('tmpfs', []), f'{filename}:{svc_name} missing /tmp tmpfs')

            entrypoint_text = ' '.join(services['jikan-typesense'].get('entrypoint', []))
            self.assertIn('$$JIKAN_TYPESENSE_API_KEY', entrypoint_text, f'{filename}:jikan-typesense must escape $$JIKAN_TYPESENSE_API_KEY')
            self.assertIn('TRUSTED_IPS=${TRUSTED_IPS:-loopback,linklocal,uniquelocal}', services['aiostreams']['environment'])
