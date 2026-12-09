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
        for filename in ('docker-compose.yml', 'init/postgres/init-databases.sh'):
            contents = (ROOT / filename).read_text(encoding='utf-8')
            self.assertIn("ALTER SYSTEM SET synchronous_commit = 'on'", contents)
            self.assertNotIn("synchronous_commit = 'off'", contents)

    def test_bitmagnet_is_decommissioned_from_compose(self):
        for filename in ('docker-compose.yml', 'compose.manager.yml'):
            config = yaml.safe_load((ROOT / filename).read_text(encoding='utf-8'))
            self.assertNotIn('bitmagnet', config['services'])

    def test_manager_profiles_match_source_and_keep_anime_optional(self):
        source = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
        manager = generate(yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8')))

        def selected(config, profiles):
            return {name for name, service in config['services'].items()
                    if not service.get('profiles') or set(service['profiles']).intersection(profiles)}

        for profiles in ({'core'}, {'core', 'anime'}, {'scrapers'}, {'core', 'anime-db'}, {'all'}):
            with self.subTest(profiles=profiles):
                self.assertEqual(selected(manager, profiles), selected(source, profiles))
                active = selected(manager, profiles)
                for name in active:
                    for dependency in manager['services'][name].get('depends_on', {}):
                        self.assertIn(dependency, active, f'{name} requires inactive {dependency}')
        default = selected(manager, set())
        self.assertEqual(default, selected(source, {'core'}))
        self.assertNotIn('jikan-api', default)
        self.assertNotIn('jikan-mongo', default)
        self.assertNotIn('anime-kitsu', default)
        self.assertIn('COMPOSE_PROFILES=${COMPOSE_PROFILES:-}', manager['services']['portal']['environment'])

    def test_prowlarr_readiness_is_wired_for_each_deployment_path(self):
        source = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
        source_aio = source['services']['aiostreams']
        source_environment = source_aio['environment']
        self.assertIn(
            'AIOSTREAMS_PROWLARR_WAIT=${AIOSTREAMS_PROWLARR_WAIT:-${COMPOSE_PROFILES:-auto}}',
            source_environment,
        )
        self.assertIn(
            './docker/aiostreams/wait-for-prowlarr.js:/wait-for-prowlarr.js:ro',
            source_aio['volumes'],
        )
        self.assertNotIn('prowlarr', source_aio.get('depends_on', {}))
        self.assertEqual(set(source['services']['prowlarr']['profiles']), {'core', 'scrapers', 'all'})

        manager = generate(yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8')))
        manager_aio = manager['services']['aiostreams']
        self.assertIn('AIOSTREAMS_PROWLARR_WAIT=true', manager_aio['environment'])
        self.assertNotIn('prowlarr', manager_aio.get('depends_on', {}))

        packaged_dockerfile = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertIn(
            'COPY docker/aiostreams/wait-for-prowlarr.js /wait-for-prowlarr.js',
            packaged_dockerfile,
        )
        appliance_dockerfile = (ROOT / 'docker/all-in-one/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY docker/ /app/docker/', appliance_dockerfile)
        self.assertIn('COPY docker-compose.yml /app/docker-compose.yml', appliance_dockerfile)

        for profiles, expects_prowlarr in (
            ({'core'}, True),
            ({'scrapers'}, True),
            ({'all'}, True),
            ({'anime'}, False),
            ({'anime-db'}, False),
            ({'tunnel'}, False),
        ):
            active = {
                name for name, service in source['services'].items()
                if not service.get('profiles') or set(service['profiles']).intersection(profiles)
            }
            self.assertEqual('prowlarr' in active, expects_prowlarr, profiles)

    def test_shared_env_parser_is_copied_into_controller_and_bootstrap_images(self):
        # controller.py and setup_stack.py import tools.env_secrets, so the
        # images that run them must carry the module. The packaged
        # bootstrap image once missed it and would have failed at import.
        packaged_dockerfile = (ROOT / 'docker/packaged/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY tools/env_secrets.py /tools/env_secrets.py', packaged_dockerfile)
        self.assertIn('COPY tools/env_secrets.py /init/tools/env_secrets.py', packaged_dockerfile)
        controller_dockerfile = (ROOT / 'docker/controller/Dockerfile').read_text(encoding='utf-8')
        self.assertIn('COPY tools/env_secrets.py /tools/env_secrets.py', controller_dockerfile)

    def test_profile_selection_survives_reseed_and_accepts_manager_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'image'
            source.mkdir()
            target = root / 'config'
            entrypoint.seed(source, target, {})
            self.assertIn('COMPOSE_PROFILES=core\n', (target / '.env').read_text())
            (target / '.env').write_text('COMPOSE_PROFILES=core,anime\n')
            entrypoint.seed(source, target, {'COMPOSE_PROFILES': ''})
            self.assertIn('COMPOSE_PROFILES=core,anime\n', (target / '.env').read_text())
            entrypoint.seed(source, target, {'COMPOSE_PROFILES': 'core'})
            self.assertIn('COMPOSE_PROFILES=core\n', (target / '.env').read_text())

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

    def test_stack_check_respects_optional_anime_profile(self):
        from tests import check_stack
        self.assertNotIn('anime-kitsu', check_stack.active_checks({'core'}))
        self.assertIn('anime-kitsu', check_stack.active_checks({'core', 'anime'}))
        self.assertIn('anime-kitsu', check_stack.active_checks({'all'}))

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
                'COMPOSE_PROFILES=core\n'
                'SECRET_KEY=\n'
                'POSTGRES_PASSWORD=\n'
                'PROWLARR_API_KEY=\n'
                'POSTERSPLUS_ACCESS_KEY=\n'
                'STREMTHRU_AUTH=\n',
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

            # Spaced export keys should update cleanly without duplicating entries.
            (target / '.env').write_text(
                '  # COMMENTED=ignored\n'
                'export COMPOSE_PROFILES = "core,anime"\n'
                'SECRET_KEY=custom-existing-secret\n',
                encoding='utf-8',
            )
            entrypoint.seed(source, target, {'COMPOSE_PROFILES': 'core'})
            updated = (target / '.env').read_text(encoding='utf-8')
            self.assertIn('  # COMMENTED=ignored', updated)
            self.assertEqual(updated.count('COMPOSE_PROFILES='), 1)
            self.assertIn('COMPOSE_PROFILES=core\n', updated)
            self.assertIn('SECRET_KEY=custom-existing-secret\n', updated)

    def test_anime_kitsu_dockerfile_runs_as_non_root_node_user(self):
        dockerfile = (ROOT / 'docker/anime-kitsu/Dockerfile').read_text(encoding='utf-8')
        self.assertRegex(dockerfile, r'(?m)^USER\s+node\s*$')
        self.assertIn('--chown=node:node', dockerfile)
