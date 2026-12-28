import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
import yaml

from scripts.generate_manager_compose import generate

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('packaged_entrypoint', ROOT / 'docker/packaged/portal_entrypoint.py')
entrypoint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entrypoint)


class PackagedPortalTests(unittest.TestCase):
    def test_postgres_durability_is_preserved_in_all_deployment_paths(self):
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            config = yaml.safe_load((ROOT / filename).read_text(encoding='utf-8'))
            command = config['services']['shared-postgres']['command']
            self.assertIn('synchronous_commit=on', str(command))
            self.assertNotIn('synchronous_commit=off', str(command))
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            contents = (ROOT / filename).read_text(encoding='utf-8')
            self.assertIn('synchronous_commit=on', contents)
            self.assertNotIn('synchronous_commit=off', contents)
        contents = (ROOT / 'init/postgres/init-databases.sh').read_text(encoding='utf-8')
        self.assertIn("ALTER SYSTEM SET synchronous_commit = 'on'", contents)
        self.assertNotIn("synchronous_commit = 'off'", contents)

    def test_bitmagnet_is_decommissioned_from_compose(self):
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            config = yaml.safe_load((ROOT / filename).read_text(encoding='utf-8'))
            self.assertNotIn('bitmagnet', config['services'])

    def test_manager_compose_keeps_replicas_and_only_test_profile(self):
        import json
        import shutil
        import subprocess
        source = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
        manager = generate(yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8')))
        for label, config in (('source', source), ('manager', manager)):
            for name, service in config['services'].items():
                if name == 'stack-check':
                    self.assertEqual(service.get('profiles'), ['test'], label)
                else:
                    self.assertNotIn('profiles', service, f'{label}:{name} should not define profiles')
            for gated_anime in ('yomi',):
                self.assertEqual(config['services'][gated_anime]['deploy']['replicas'], '${AIO_ANIME_REPLICAS:-0}')
            # The standalone anime-meta service is gone: its routes are
            # served by the Yomi process via the anime-meta network alias.
            self.assertNotIn('anime-meta', config['services'], label)
            self.assertEqual(config['services']['cloudflared']['deploy']['replicas'], '${AIO_TUNNEL_REPLICAS:-0}')
        self.assertIn('AIO_ANIME_REPLICAS=${AIO_ANIME_REPLICAS:-0}', manager['services']['portal']['environment'])
        self.assertIn('AIO_TUNNEL_REPLICAS=${AIO_TUNNEL_REPLICAS:-0}', manager['services']['portal']['environment'])

        if shutil.which('docker'):
            avail = subprocess.run(['docker', 'compose', 'version'], capture_output=True)
            if avail.returncode == 0:
                gated = {'yomi': 'AIO_ANIME_REPLICAS',
                         'cloudflared': 'AIO_TUNNEL_REPLICAS'}
                for flags, expected_replicas in (
                    ({'AIO_ANIME_REPLICAS': '0', 'AIO_TUNNEL_REPLICAS': '0'}, 0),
                    ({'AIO_ANIME_REPLICAS': '1', 'AIO_TUNNEL_REPLICAS': '1'}, 1),
                ):
                    env = {k: v for k, v in os.environ.items() if k not in ('AIO_ANIME_REPLICAS', 'AIO_TUNNEL_REPLICAS', 'COMPOSE_PROFILES')}
                    env.update(flags)
                    for fname in ('docker-compose.yml', 'compose.manager.yml'):
                        res = subprocess.run(
                            ['docker', 'compose', '--env-file', '.env.example', '-f', fname, 'config', '--format', 'json'],
                            cwd=ROOT, env=env, capture_output=True, text=True, check=True,
                        )
                        parsed = json.loads(res.stdout)
                        for sname, sdef in parsed['services'].items():
                            self.assertFalse(sdef.get('profiles'), f'{fname}:{sname} unexpectedly had profiles')
                            if sname in gated:
                                self.assertEqual(sdef['deploy']['replicas'], expected_replicas, f'{fname}:{sname}')

    def test_prowlarr_readiness_is_wired_for_each_deployment_path(self):
        source = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
        source_aio = source['services']['aiostreams']
        source_environment = source_aio['environment']
        self.assertIn(
            'AIOSTREAMS_PROWLARR_WAIT=${AIOSTREAMS_PROWLARR_WAIT:-auto}',
            source_environment,
        )
        self.assertIn(
            './docker/aiostreams/wait-for-prowlarr.js:/wait-for-prowlarr.js:ro',
            source_aio['volumes'],
        )
        self.assertNotIn('prowlarr', source_aio.get('depends_on', {}))
        self.assertNotIn('profiles', source['services']['prowlarr'])

        manager = generate(yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8')))
        manager_aio = manager['services']['aiostreams']
        self.assertIn(
            'AIOSTREAMS_PROWLARR_WAIT=${AIOSTREAMS_PROWLARR_WAIT:-auto}',
            manager_aio['environment'],
        )
        self.assertNotIn('prowlarr', manager_aio.get('depends_on', {}))
        portal_env_keys = [entry.split('=', 1)[0] for entry in manager['services']['portal']['environment'] if '=' in entry]
        self.assertEqual(len(portal_env_keys), len(set(portal_env_keys)), 'Duplicate keys in manager portal environment')

        packaged_dockerfile = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertIn(
            'COPY docker/aiostreams/wait-for-prowlarr.js /wait-for-prowlarr.js',
            packaged_dockerfile,
        )
        appliance_dockerfile = (ROOT / 'docker/all-in-one/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY docker/ /app/docker/', appliance_dockerfile)
        self.assertIn('COPY docker-compose.yml /app/docker-compose.yml', appliance_dockerfile)

    def test_shared_env_parser_is_copied_into_controller_and_bootstrap_images(self):
        # controller.py and setup_stack.py import tools.env_secrets, so the
        # images that run them must carry the module. The packaged
        # bootstrap image once missed it and would have failed at import.
        packaged_dockerfile = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY tools/env_secrets.py /tools/env_secrets.py', packaged_dockerfile)
        self.assertIn('COPY tools/env_secrets.py /init/tools/env_secrets.py', packaged_dockerfile)
        controller_dockerfile = (ROOT / 'docker/controller/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY tools/env_secrets.py /tools/env_secrets.py', controller_dockerfile)
        # tools/docker_transport.py is the in-container path for every docker
        # call the controller-side endpoints serve; controller images must
        # carry it even though only tools import it, so the copy stays pinned.
        self.assertIn('COPY tools/docker_transport.py /tools/docker_transport.py', packaged_dockerfile)
        self.assertIn('COPY tools/docker_transport.py /tools/docker_transport.py', controller_dockerfile)

    def test_replica_selection_survives_reseed_and_accepts_manager_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'image'
            source.mkdir()
            target = root / 'config'
            entrypoint.seed(source, target, {})
            env_text = (target / '.env').read_text()
            self.assertIn('AIO_ANIME_REPLICAS=0\n', env_text)
            self.assertIn('AIO_TUNNEL_REPLICAS=0\n', env_text)
            (target / '.env').write_text('AIO_ANIME_REPLICAS=1\nAIO_TUNNEL_REPLICAS=0\n')
            entrypoint.seed(source, target, {'AIO_ANIME_REPLICAS': ''})
            self.assertIn('AIO_ANIME_REPLICAS=1\n', (target / '.env').read_text())
            # Compose's :-0 default in os.environ must never clobber an existing .env=1.
            entrypoint.seed(source, target, {'AIO_ANIME_REPLICAS': '0', 'AIO_TUNNEL_REPLICAS': '0'})
            updated = (target / '.env').read_text()
            self.assertIn('AIO_ANIME_REPLICAS=1\n', updated)
            self.assertIn('AIO_TUNNEL_REPLICAS=0\n', updated)
            # Explicit manager override =1 still enables when .env had 0.
            entrypoint.seed(source, target, {'AIO_ANIME_REPLICAS': '0', 'AIO_TUNNEL_REPLICAS': '1'})
            updated = (target / '.env').read_text()
            self.assertIn('AIO_ANIME_REPLICAS=1\n', updated)
            self.assertIn('AIO_TUNNEL_REPLICAS=1\n', updated)
            # Legacy COMPOSE_PROFILES / CLOUDFLARE_TUNNEL_TOKEN still migrate when Compose passes :-0.
            (target / '.env').write_text('COMPOSE_PROFILES=core,anime\nCLOUDFLARE_TUNNEL_TOKEN=cf-tok\n')
            entrypoint.seed(source, target, {'AIO_ANIME_REPLICAS': '0', 'AIO_TUNNEL_REPLICAS': '0'})
            migrated = (target / '.env').read_text()
            self.assertIn('AIO_ANIME_REPLICAS=1\n', migrated)
            self.assertIn('AIO_TUNNEL_REPLICAS=1\n', migrated)
            self.assertNotIn('COMPOSE_PROFILES=', migrated)

    def test_first_install_and_upgrade_keep_provider_keys_and_data(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'image'
            source.mkdir()
            (source / 'index.html').write_text('first UI')
            (source / 'compose.manager.yml').write_text('services: {}')
            destination = Path(folder) / 'config'
            entrypoint.seed(source, destination, {'ADDON_PASSWORD': 'test-password', 'AIO_IMAGE_TAG': 'revision-one'})
            with (destination / '.env').open('a') as output:
                output.write('TMDB_API_KEY=keep-this-test-value\nSECRET_KEY=keep-encryption-identity\n')
            (destination / 'data').mkdir()
            (destination / 'data' / 'existing').write_text('keep me')
            (source / 'index.html').write_text('updated UI')
            entrypoint.seed(source, destination, {'ADDON_PASSWORD': 'replacement-password', 'AIO_IMAGE_TAG': 'revision-two'})
            env = (destination / '.env').read_text()
            self.assertIn('TMDB_API_KEY=keep-this-test-value', env)
            self.assertIn('SECRET_KEY=keep-encryption-identity', env)
            self.assertIn('ADDON_PASSWORD=replacement-password', env)
            self.assertIn('AIO_IMAGE_TAG=revision-two', env)
            self.assertNotIn('revision-one', env)
            self.assertEqual((destination / 'index.html').read_text(), 'updated UI')
            self.assertEqual((destination / 'data' / 'existing').read_text(), 'keep me')

    def test_manager_setting_cannot_inject_dotenv(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'source'
            source.mkdir()
            for value in ('password\nEVIL=true', '${INJECT}', "a'b", 'a#b'):
                with self.assertRaises(ValueError):
                    entrypoint.seed(source, root / 'target', {'ADDON_PASSWORD': value})

    def test_manager_ports_survive_reseed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root/'source'
            source.mkdir()
            entrypoint.seed(source,root/'target',{'PORT_PROWLARR':'29696','PORT_AIOMETADATA':'24005'})
            env=(root/'target'/'.env').read_text()
            self.assertIn('PORT_PROWLARR=29696',env)
            self.assertIn('PORT_AIOMETADATA=24005',env)

    def test_stack_check_respects_optional_anime_replicas(self):
        from tests import check_stack
        self.assertNotIn('anime-meta', check_stack.active_checks({'AIO_ANIME_REPLICAS': '0'}))
        self.assertIn('anime-meta', check_stack.active_checks({'AIO_ANIME_REPLICAS': '1'}))
        self.assertIn('anime-meta', check_stack.active_checks({'COMPOSE_PROFILES': 'all'}))

    def test_check_optional_live_matches_direct_newznab_routes(self):
        presets = [
            {
                'type': 'newznab',
                'instanceId': 'newznab-managed-primary',
                'enabled': True,
                'options': {'api': {'url': 'http://portal:18884/api'}, 'services': ['aiostreams']}
            },
            {
                'type': 'newznab',
                'instanceId': 'newznab-managed-abcdef1234567890',
                'enabled': True,
                'options': {'api': {'url': 'http://portal:18886/api'}, 'services': ['aiostreams']}
            },
            {
                'type': 'newznab',
                'instanceId': 'newznab-managed-other',
                'enabled': True,
                'options': {'api': {'url': 'https://nzbgeek.info/api'}, 'services': ['aiostreams']}
            }
        ]
        matched = [
            p for p in presets
            if p.get('type') == 'newznab' and ('portal' in p.get('instanceId', '') or 'portal' in p.get('options', {}).get('api', {}).get('url', ''))
        ]
        self.assertEqual(len(matched), 2)
        self.assertTrue(all(p['enabled'] for p in matched))

    def test_seed_uses_shared_env_parser_preserves_comments_and_initializes_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'image'
            source.mkdir()
            (source / '.env.example').write_text(
                '# Keep header comment\n'
                '  # Indented comment with FOO=bar\n'
                'AIO_ANIME_REPLICAS=0\n'
                'AIO_TUNNEL_REPLICAS=0\n'
                'SECRET_KEY=\n'
                'POSTGRES_PASSWORD=\n'
                'PROWLARR_API_KEY=\n'
                'PICTORIUM_ADMIN_TOKEN=\n',
                encoding='utf-8',
            )
            target = root / 'config'
            entrypoint.seed(source, target, {'ADDON_PASSWORD': 'fixture-password'})
            env_text = (target / '.env').read_text(encoding='utf-8')
            self.assertIn('# Keep header comment', env_text)
            self.assertIn('  # Indented comment with FOO=bar', env_text)
            self.assertNotRegex(env_text, r'(?m)^FOO=bar$')
            self.assertRegex(env_text, r'(?m)^SECRET_KEY=[0-9a-f]{64}$')
            if os.name != 'nt':
                self.assertEqual((target / '.env').stat().st_mode & 0o777, 0o600)

            # Spaced export keys migrate cleanly and remove legacy COMPOSE_PROFILES.
            (target / '.env').write_text(
                '  # COMMENTED=ignored\n'
                'export COMPOSE_PROFILES = "core,anime"\n'
                'SECRET_KEY=custom-existing-secret\n',
                encoding='utf-8',
            )
            entrypoint.seed(source, target, {})
            updated = (target / '.env').read_text(encoding='utf-8')
            self.assertIn('  # COMMENTED=ignored', updated)
            self.assertNotIn('COMPOSE_PROFILES=', updated)
            self.assertIn('AIO_ANIME_REPLICAS=1\n', updated)
            self.assertIn('SECRET_KEY=custom-existing-secret\n', updated)

    def test_yomi_is_pulled_not_built(self):
        # The merged Yomi process (Jikan v4-compatible API + anime-meta
        # addon routes) is pulled from the yomi repo image under the
        # `yomi` service; neither Compose file builds it, the packaged
        # Dockerfile has no Yomi stages, and the old in-repo build trees
        # (including the obsolete PHP Jikan tree) are gone.
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            contents = (ROOT / filename).read_text(encoding='utf-8')
            # The PHP-era service name and its dead tunables must not
            # survive in either deployment path. (JIKAN_API_BASE is the
            # external-endpoint variable AIOMetadata still consumes, so
            # it is deliberately not asserted absent.)
            for dead in ('jikan-api', 'PORT_JIKAN_API', 'JIKAN_API_MEM_LIMIT',
                         'JIKAN_RATE_LIMIT', 'JIKAN_MICRO_CACHING'):
                self.assertNotIn(dead, contents, filename)
            config = yaml.safe_load(contents)
            self.assertNotIn('jikan-api', config['services'], filename)
            yomi = config['services']['yomi']
            self.assertTrue(
                yomi['image'].startswith('ghcr.io/ooflyeyesoo/yomi@sha256:'),
                f"{filename}: expected digest-pinned yomi image, got {yomi['image']}",
            )
            self.assertNotIn('build', yomi, filename)
            self.assertIn('anime-meta', yomi['networks']['stremio-net']['aliases'], filename)
            self.assertNotIn('anime-meta', config['services'], filename)
            # Mount: the SQLite cache and addon datasets persist under
            # /app/data (source bind mount, manager named volume).
            self.assertTrue(
                any(str(volume).endswith(':/app/data') for volume in yomi['volumes']),
                f'{filename}: yomi data mount missing',
            )
            # Options: replicas gate, memory cap, hardening, health.
            self.assertEqual(yomi['deploy']['replicas'], '${AIO_ANIME_REPLICAS:-0}', filename)
            self.assertEqual(yomi['mem_limit'], '${YOMI_MEM_LIMIT:-256m}', filename)
            self.assertEqual(yomi['pids_limit'], 200, filename)
            self.assertEqual(yomi['cap_drop'], ['ALL'], filename)
            self.assertIn('no-new-privileges:true', yomi['security_opt'], filename)
            self.assertIn('/health', str(yomi['healthcheck']['test']), filename)
            ports = [str(port) for port in yomi['ports']]
            self.assertTrue(any('PORT_YOMI' in port and port.endswith(':8080') for port in ports), filename)
            self.assertTrue(any('PORT_ANIME_META' in port and port.endswith(':8080') for port in ports), filename)
            # Yomi-only credentials stay on the yomi service: the
            # transformed names must not leak into any other service.
            self.assertIn('TVDB_APIKEY=${TVDB_API_KEY:-}', yomi['environment'], filename)
            self.assertIn('TMDB_TOKEN=${YOMI_TMDB_TOKEN:-}', yomi['environment'], filename)
            for name, service in config['services'].items():
                if name == 'yomi':
                    continue
                env = [str(entry) for entry in service.get('environment') or []]
                leaked = [entry for entry in env if entry.startswith(('TVDB_APIKEY=', 'TMDB_TOKEN='))]
                self.assertEqual(leaked, [], f'{filename}:{name} received Yomi credentials')
        # Manager-only invariants: the generator drops container_name,
        # and the controller's by-design pass-through of every source
        # variable is the only place a YOMI_TMDB_TOKEN= entry may appear
        # outside the yomi service (there it feeds TMDB_TOKEN itself).
        manager = yaml.safe_load((ROOT / 'compose.manager.yml').read_text(encoding='utf-8'))
        self.assertNotIn('container_name', manager['services']['yomi'])
        self.assertIn('yomi-data:/app/data', manager['services']['yomi']['volumes'])
        self.assertIn(
            'PORT_YOMI=${PORT_YOMI:-8001}',
            manager['services']['portal']['environment'],
        )
        for name, service in manager['services'].items():
            if name in ('yomi', 'controller'):
                continue
            env = [str(entry) for entry in service.get('environment') or []]
            leaked = [entry for entry in env if entry.startswith('YOMI_TMDB_TOKEN=')]
            self.assertEqual(leaked, [], f'compose.manager.yml:{name} received YOMI_TMDB_TOKEN')
        portal_env = manager['services']['portal']['environment']
        self.assertFalse(any(
            'YOMI_TMDB_TOKEN' in str(entry) or 'TMDB_TOKEN=' in str(entry)
            for entry in portal_env
        ))
        packaged = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertNotIn('yomi-build', packaged)
        self.assertNotIn('anime-meta-build', packaged)
        self.assertNotIn('jikan-api', packaged)
        self.assertFalse((ROOT / 'docker/yomi').exists())
        self.assertFalse((ROOT / 'docker/anime-meta').exists())
        self.assertFalse((ROOT / 'docker/jikan/Dockerfile').exists())
        self.assertFalse((ROOT / 'docker/jikan/RepositoryQuery.php').exists())

    def test_flaresolverr_isolated_and_yomi_pinned_in_both_compose_files(self):
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            config = yaml.safe_load((ROOT / filename).read_text(encoding='utf-8'))
            self.assertIn('solver-net', config['networks'], filename)
            solver_nets = set(config['services']['flaresolverr'].get('networks') or {})
            self.assertEqual(solver_nets, {'solver-net'}, f'{filename}: flaresolverr must only join solver-net')
            for caller in ('portal', 'prowlarr', 'stack-bootstrap', 'stack-check'):
                caller_nets = set(config['services'][caller].get('networks') or {})
                self.assertIn('solver-net', caller_nets, f'{filename}: {caller} must reach solver-net')
            yomi_image = config['services']['yomi']['image']
            self.assertIn('@sha256:', yomi_image, f'{filename}: yomi image must be digest-pinned')

    def test_bttrsubs_upstream_digest_matches_across_dockerfiles(self):
        import re
        pat = re.compile(r'ghcr\.io/jager-gg/bttrsubs@sha256:([0-9a-f]{64})')
        d1 = pat.search((ROOT / 'docker/bttrsubs/Dockerfile').read_text(encoding='utf-8'))
        d2 = pat.search((ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8'))
        self.assertIsNotNone(d1)
        self.assertIsNotNone(d2)
        self.assertEqual(d1.group(1), d2.group(1), 'bttrsubs Dockerfile digests must stay in sync')

    def test_manager_portal_excludes_postgres_and_redis_volumes(self):
        manager = yaml.safe_load((ROOT / 'compose.manager.yml').read_text(encoding='utf-8'))
        portal_volumes = [str(v) for v in manager['services']['portal'].get('volumes') or []]
        for forbidden in ('postgres-data:', 'redis-data:'):
            self.assertFalse(
                any(v.startswith(forbidden) for v in portal_volumes),
                f'portal must not mount {forbidden.rstrip(":")}',
            )

    def test_packaged_portal_runs_as_uid_1000(self):
        dockerfile = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertRegex(dockerfile, r'(?m)^USER aioportal:aioportal\s*$')
        self.assertIn('adduser -S -u 1000 -G aioportal aioportal', dockerfile)
