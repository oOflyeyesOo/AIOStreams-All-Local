import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

spec = importlib.util.spec_from_file_location('controller', Path(__file__).resolve().parents[1] / 'docker/controller/controller.py')
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)

CONTROL_TOKEN = 'ci-test-control-token'


def mock_handler(path):
    handler = Mock(path=path)
    handler.headers = {'X-AIO-Control-Token': CONTROL_TOKEN}
    return handler


class ControllerTests(unittest.TestCase):
    def setUp(self):
        env_patch = patch.dict(controller.os.environ, {'AIO_CONTROL_TOKEN': CONTROL_TOKEN})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_restart_endpoint_queues_only_allowed_target_and_rejects_busy_job(self):
        handler = mock_handler('/restart/zilean')
        with patch.dict(controller.JOB, {'status': 'idle'}), patch.object(controller.threading, 'Thread') as thread:
            controller.Handler.do_POST(handler)
            thread.assert_called_once_with(target=controller.restart_service, args=('zilean',), daemon=True)
            handler.respond.assert_called_once_with(202, {'success': True, 'message': 'Restart queued for zilean.'})
            handler.respond.reset_mock()
            thread.reset_mock()
            controller.Handler.do_POST(handler)
            self.assertEqual(handler.respond.call_args.args[0], 409)
            thread.assert_not_called()

    def test_restart_endpoint_rejects_non_allowlisted_paths(self):
        with patch.object(controller.threading, 'Thread') as thread:
            for path in ('/restart/controller', '/restart/../../portal', '/restart/--all'):
                handler = mock_handler(path)
                controller.Handler.do_POST(handler)
                self.assertEqual(handler.respond.call_args.args[0], 404)
            thread.assert_not_called()

    def test_targeted_restart_stays_in_own_project_without_bootstrap(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-fixture'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'fixture'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller, 'log_command') as logged:
            controller.restart_service('zilean')
        self.assertEqual(controller.JOB['status'], 'complete')
        logged.assert_called_once()
        args = logged.call_args.args[0]
        self.assertEqual(args[-3:], ['restart', '--no-deps', 'zilean'])
        self.assertEqual(args[args.index('-p') + 1], 'aio-fixture')

    def test_anime_meta_alias_restarts_yomi_service(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-fixture'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'fixture'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller, 'log_command') as logged:
            controller.restart_service('anime-meta')
        self.assertEqual(controller.SERVICE_ALIASES, {'anime-meta': 'yomi'})
        self.assertIn('yomi', controller.RESTART_SERVICES)
        self.assertEqual(controller.JOB['status'], 'complete')
        args = logged.call_args.args[0]
        self.assertEqual(args[-3:], ['restart', '--no-deps', 'yomi'])

    def test_restart_rejects_arbitrary_service_and_reports_failure(self):
        with patch.object(controller, 'command_json') as inspected, patch.object(controller, 'log_command') as logged:
            controller.restart_service('--all')
        inspected.assert_not_called()
        logged.assert_not_called()
        self.assertEqual(controller.JOB['status'], 'failed')

    def test_restart_command_failure_is_visible(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-fixture'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'fixture'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller, 'log_command', side_effect=RuntimeError('Restart failed')):
            controller.restart_service('zilean')
        self.assertEqual(controller.JOB['status'], 'failed')
        self.assertEqual(controller.JOB['exit_code'], 1)

    def test_apply_reconciles_unprofiled_services_and_skips_test_profiles(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {},
                              'zilean': {},
                              'yomi': {'deploy': {'replicas': 0}},
                              'anime-kitsu': {'deploy': {'replicas': 0}},
                              'cloudflared': {'deploy': {'replicas': 0}},
                              'stack-check': {'profiles': ['test']},
                              'stack-bootstrap': {'restart': 'no'}}}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]) as cmd_json, \
             patch.object(controller, 'log_command') as logged:
            controller.apply()
        self.assertEqual(controller.JOB['status'], 'complete')
        self.assertIn('--profile', cmd_json.call_args_list[1].args[0])
        rm_calls = [call.args[0] for call in logged.call_args_list if 'rm' in call.args[0] and '-s' in call.args[0]]
        self.assertEqual(len(rm_calls), 1)
        self.assertEqual(rm_calls[0][rm_calls[0].index('rm') + 3:], ['yomi', 'anime-kitsu', 'cloudflared'])
        starts = [call.args[0] for call in logged.call_args_list if 'up' in call.args[0]]
        self.assertEqual(len(starts), 1)
        started = starts[0][starts[0].index('--wait-timeout') + 2:]
        self.assertEqual(started, ['aiostreams', 'zilean'])
        self.assertNotIn('stack-check', started)

    def test_read_env_values_last_wins_and_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text('COMPOSE_PROFILES=core\nCOMPOSE_PROFILES=anime\n')
            with patch.object(controller, 'ROOT', root):
                self.assertEqual(controller.read_env_values(), {'COMPOSE_PROFILES': 'anime'})
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(controller, 'ROOT', Path(directory)):
                self.assertEqual(controller.read_env_values(), {})

    def test_redact_replaces_parsed_secret_values_including_quoted_ones(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text(
                'REALDEBRID_API_KEY="secret-debrid-key"\n'
                'ADDON_PASSWORD=abc\n'
                '#OLD_KEY=commented-secret-value\n'
                'BASE_URL=http://localhost:3001\n'
            )
            with patch.object(controller, 'ROOT', root):
                # The quoted secret is redacted by its unquoted value, which
                # is what programs actually log; the old raw-value scan
                # looked for '"secret-debrid-key"' and missed it.
                redacted = controller.redact('using key secret-debrid-key here')
                self.assertNotIn('secret-debrid-key', redacted)
                self.assertIn('[REDACTED]', redacted)
                # Short values (< 4 chars) and non-secret keys are left alone.
                self.assertIn('abc', controller.redact('password is abc'))
                self.assertIn('http://localhost:3001', controller.redact('at http://localhost:3001'))
                # A commented-out value is not an active secret.
                self.assertIn('commented-secret-value',
                              controller.redact('old commented-secret-value'))

    def test_rewrite_only_host_sources(self):
        config = {'services': {'controller': {'volumes': [
            {'type': 'bind', 'source': '/workspace', 'target': '/workspace'},
            {'type': 'volume', 'source': 'control-socket', 'target': '/runtime'}],
            'environment': {'PATH_VALUE': '/workspace/private'}, 'build': {'context': '/workspace'}},
            'app': {'volumes': [{'type': 'bind', 'source': '/workspace/data/app', 'target': '/data'}]}}}
        result = controller.rewrite_mount_paths(config, '/srv/my stack')
        self.assertEqual(result['services']['app']['volumes'][0]['source'], '/srv/my stack/data/app')
        self.assertEqual(result['services']['controller']['volumes'][0]['target'], '/workspace')
        self.assertEqual(result['services']['controller']['environment']['PATH_VALUE'], '/workspace/private')
        self.assertEqual(result['services']['controller']['volumes'][1]['source'], 'control-socket')

    def test_windows_mount_path(self):
        self.assertEqual(controller.daemon_host_path(r'C:\Users\example\My Project'),
                         '/run/desktop/mnt/host/c/Users/example/My Project')

    def test_windows_rewrite_splits_binds_and_build_contexts(self):
        # Binds are daemon-side: they get the /run/desktop translation.
        # Build contexts stay /workspace: compose inside the controller
        # streams them client-side from the bind mount, and every host-path
        # form breaks somewhere (BuildKit rejects /run/desktop; the Linux
        # compose client treats a Windows path as relative).
        config = {'services': {'app': {
            'volumes': [{'type': 'bind', 'source': '/workspace/data/app', 'target': '/data'}],
            'build': {'context': '/workspace'}}}}
        result = controller.rewrite_mount_paths(config, r'C:\Users\example\My Project')
        self.assertEqual(result['services']['app']['volumes'][0]['source'],
                         '/run/desktop/mnt/host/c/Users/example/My Project/data/app')
        self.assertEqual(result['services']['app']['build']['context'], '/workspace')
        data = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
                'Mounts': [{'Destination': '/workspace', 'Source': r'C:\Users\example\proj'}]}
        self.assertEqual(controller.project_identity(data), ('aio-test', r'C:\Users\example\proj'))
        # Docker Desktop reports Windows binds in its Unix form; identity
        # converts back to the native path BuildKit accepts as a context.
        data = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
                'Mounts': [{'Destination': '/workspace',
                            'Source': '/run/desktop/mnt/host/c/Users/example/proj'}]}
        self.assertEqual(controller.project_identity(data), ('aio-test', r'C:\Users\example\proj'))

    def test_linux_mount_path(self):
        self.assertEqual(controller.daemon_host_path('/srv/my project'), '/srv/my project')

    def test_identity_requires_compose_and_project_mount(self):
        with self.assertRaises(RuntimeError):
            controller.project_identity({'Config': {'Labels': {}}, 'Mounts': []})

    def test_identity_comes_from_own_compose_labels(self):
        data = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
                'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        self.assertEqual(controller.project_identity(data), ('aio-test', '/srv/aio'))

    def test_apply_never_traverses_controller_dependency(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'controller': {'restart': 'unless-stopped'},
                              'portal': {'restart': 'unless-stopped', 'depends_on': {'controller': {}}},
                              'shared-postgres': {'restart': 'unless-stopped'},
                              'init-configs': {'restart': 'no'},
                              'stack-bootstrap': {'restart': 'no'}}}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), patch.object(controller, 'command_json', side_effect=[[own], config]), patch.object(controller, 'log_command') as command:
            controller.apply()
        for call in command.call_args_list:
            arguments = call.args[0]
            if 'up' in arguments:
                self.assertIn('--no-deps', arguments)
                self.assertNotIn('controller', arguments[arguments.index('--wait-timeout') + 1 + 1:])
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_application_failure_does_not_block_bootstrap(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {}, 'bttrsubs': {}, 'stack-bootstrap': {}}}
        steps = []

        def command(args, step, **kwargs):
            steps.append(args)
            if 'bttrsubs' in args:
                raise RuntimeError('BttrSubs is unhealthy')

        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        self.assertIn('stack-bootstrap', [args[-1] for args in steps])
        self.assertEqual(controller.JOB['status'], 'complete')
        self.assertTrue(any('BttrSubs is unhealthy' in line for line in controller.JOB['logs']))

    def test_application_warning_survives_later_bootstrap_failure(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {}, 'bttrsubs': {}, 'stack-bootstrap': {}}}
        steps = []

        def command(args, step, **kwargs):
            steps.append(args)
            if 'bttrsubs' in args:
                raise RuntimeError('BttrSubs is unhealthy')
            if args[-1] == 'stack-bootstrap':
                raise RuntimeError('bootstrap failed')

        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        self.assertIn('stack-bootstrap', [args[-1] for args in steps])
        self.assertEqual(controller.JOB['status'], 'failed')
        self.assertTrue(any('BttrSubs is unhealthy' in line for line in controller.JOB['logs']))

    def test_refreshes_only_aiostreams_when_bootstrap_changes_player_alias(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {'environment': {'ALIASED_CONFIGURATIONS': 'local:id:before'}},
                              'prowlarr': {}, 'stack-bootstrap': {'restart': 'no'}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = root / '.env'
            env.write_text('ALIASED_CONFIGURATIONS=local:id:before\n')

            def command(args, step, **kwargs):
                if args[-1] == 'stack-bootstrap':
                    env.write_text('ALIASED_CONFIGURATIONS=local:id:after\n')
                if step == 'Refreshing AIOStreams player links':
                    self.assertEqual(args[args.index('--wait-timeout') + 2:], ['aiostreams'])
                    updated = json.loads(Path(args[args.index('-f') + 1]).read_text())
                    self.assertEqual(updated['services']['aiostreams']['environment']['ALIASED_CONFIGURATIONS'],
                                     'local:id:after')

            with patch.object(controller, 'ROOT', root), patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
                 patch.object(controller, 'command_json', side_effect=[[own], config]), \
                 patch.object(controller, 'log_command', side_effect=command) as logged:
                controller.apply()

        self.assertEqual(logged.call_args.args[1], 'Refreshing AIOStreams player links')
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_controller_derives_replica_flags_for_compose_render(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'prowlarr': {},
            'zilean': {},
            'flaresolverr': {},
            'stremthru': {},
            'aiometadata': {},
            'pictorium': {},
            'lumiere-db': {},
            'anime-kitsu': {'deploy': {'replicas': 1}},
            'yomi': {'deploy': {'replicas': 1}},
            'cloudflared': {'deploy': {'replicas': 1}},
        }}
        seen_env = {}
        started = []

        def fake_cmd_json(args, env=None):
            if 'inspect' in args:
                return [own]
            seen_env['AIO_ANIME_REPLICAS'] = (env or {}).get('AIO_ANIME_REPLICAS')
            seen_env['AIO_TUNNEL_REPLICAS'] = (env or {}).get('AIO_TUNNEL_REPLICAS')
            return config

        def command(args, step, **kwargs):
            if 'up' in args:
                started.extend(args[args.index('--wait-timeout') + 2:])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text('COMPOSE_PROFILES="scrapers,anime-db,tunnel" # legacy comment\n')
            with patch.object(controller, 'ROOT', root), patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
                 patch.object(controller, 'command_json', side_effect=fake_cmd_json), \
                 patch.object(controller, 'log_command', side_effect=command):
                controller.apply()

        self.assertEqual(seen_env, {'AIO_ANIME_REPLICAS': '1', 'AIO_TUNNEL_REPLICAS': '1'})
        for svc in ['prowlarr', 'zilean', 'flaresolverr', 'stremthru', 'aiometadata', 'pictorium', 'lumiere-db', 'anime-kitsu', 'yomi', 'cloudflared']:
            self.assertIn(svc, started)

    def test_log_command_allows_configured_codes_and_rejects_others(self):
        proc_two = Mock(wait=Mock(return_value=2))
        with patch.object(controller.subprocess, 'Popen', return_value=proc_two), \
             patch.object(controller, 'redact', side_effect=lambda s: s):
            self.assertEqual(controller.log_command(['echo', 'ok'], 'Bootstrap', allowed_codes=(0, 2)), 2)
            with self.assertRaises(RuntimeError):
                controller.log_command(['echo', 'fail'], 'Bootstrap')

    def test_apply_treats_bootstrap_exit_2_as_partial_and_still_refreshes_alias(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {'environment': {'ALIASED_CONFIGURATIONS': 'local:id:before'}},
                              'stack-bootstrap': {'restart': 'no'}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = root / '.env'
            env.write_text('ALIASED_CONFIGURATIONS=local:id:before\n')

            def command(args, step, **kwargs):
                if args[-1] == 'stack-bootstrap':
                    self.assertEqual(kwargs.get('allowed_codes'), (0, 2))
                    env.write_text('ALIASED_CONFIGURATIONS=local:id:after\n')
                    return 2
                return 0

            with patch.object(controller, 'ROOT', root), patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
                 patch.object(controller, 'command_json', side_effect=[[own], config]), \
                 patch.object(controller, 'log_command', side_effect=command) as logged:
                controller.apply()

        self.assertEqual(logged.call_args.args[1], 'Refreshing AIOStreams player links')
        self.assertEqual(controller.JOB['status'], 'partial')
        self.assertEqual(controller.JOB['exit_code'], 2)

    def test_controller_overrides_stale_environ_and_normalizes_invalid_replica_flags(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {}}}
        seen_env = {}

        def fake_cmd_json(args, env=None):
            if 'inspect' in args:
                return [own]
            seen_env['AIO_ANIME_REPLICAS'] = (env or {}).get('AIO_ANIME_REPLICAS')
            seen_env['AIO_TUNNEL_REPLICAS'] = (env or {}).get('AIO_TUNNEL_REPLICAS')
            return config

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text('AIO_ANIME_REPLICAS=true\nCLOUDFLARE_TUNNEL_TOKEN=cf-secret\n')
            with patch.object(controller, 'ROOT', root), \
                 patch.dict(controller.os.environ, {
                     'HOSTNAME': 'test',
                     'AIO_ANIME_REPLICAS': '0',
                     'AIO_TUNNEL_REPLICAS': '0',
                 }), \
                 patch.object(controller, 'command_json', side_effect=fake_cmd_json), \
                 patch.object(controller, 'log_command'):
                controller.apply()
                self.assertEqual(controller.os.environ.get('AIO_ANIME_REPLICAS'), '0')
                self.assertEqual(controller.os.environ.get('AIO_TUNNEL_REPLICAS'), '0')

        self.assertEqual(seen_env, {'AIO_ANIME_REPLICAS': '1', 'AIO_TUNNEL_REPLICAS': '1'})

    def test_controller_starts_databases_before_yomi(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'shared-postgres': {},
            'yomi': {'deploy': {'replicas': 1}},
            'stack-bootstrap': {'restart': 'no'},
        }}
        up_calls = []

        def command(args, step, **kwargs):
            if 'up' in args:
                up_calls.append((step, args[args.index('--wait-timeout') + 2:]))

        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        self.assertEqual(up_calls[0][0], 'Applying database settings')
        self.assertEqual(up_calls[0][1], ['shared-postgres'])
        self.assertEqual(up_calls[1][0], 'Applying keys and starting services')
        self.assertEqual(up_calls[1][1], ['yomi'])

    def test_apply_builds_locally_built_images_before_starting_them(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'aiostreams': {},
            'anime-kitsu': {'build': {'context': '/srv/aio'}, 'deploy': {'replicas': 1}},
            'yomi': {'deploy': {'replicas': 1}},
            'stack-bootstrap': {'restart': 'no'},
        }}
        steps = []

        def command(args, step, **kwargs):
            steps.append((step, args))

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        build_calls = [entry for entry in steps if 'build' in entry[1]]
        self.assertEqual(len(build_calls), 1)
        self.assertEqual(build_calls[0][0], 'Building locally-built images')
        self.assertEqual(build_calls[0][1][build_calls[0][1].index('build') + 1:], ['anime-kitsu'])
        # The build step must precede every 'up' that would start the image.
        first_up = next(i for i, entry in enumerate(steps) if 'up' in entry[1])
        self.assertLess(steps.index(build_calls[0]), first_up)
        started = steps[first_up][1][steps[first_up][1].index('--wait-timeout') + 2:]
        self.assertIn('anime-kitsu', started)
        # Enabled services without a build section are never built.
        self.assertNotIn('yomi', build_calls[0][1])
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_logs_reject_unknown_container_without_docker_calls(self):
        with patch.object(controller.subprocess, 'run') as run:
            status, payload = controller.service_logs('not-a-service', 60)
        self.assertEqual(status, 400)
        self.assertIn('Unknown or unsupported', payload['error'])
        run.assert_not_called()

    def test_logs_return_project_scoped_container_output(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller.subprocess, 'run', side_effect=[
                 Mock(returncode=0, stdout='abc123def456\n'),
                 Mock(returncode=0, stdout='line1\nline2')]) as run:
            status, payload = controller.service_logs('zilean', 60)
        self.assertEqual(status, 200)
        self.assertEqual(payload['container'], 'zilean')
        self.assertIn('line1', payload['logs'])
        filters = run.call_args_list[0].args[0]
        self.assertIn('label=com.docker.compose.project=aio-test', filters)
        self.assertIn('label=com.docker.compose.service=zilean', filters)
        self.assertEqual(run.call_args_list[1].args[0][-3:], ['--tail', '60', 'abc123def456'])

    def test_logs_report_missing_container(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller.subprocess, 'run', side_effect=[
                 Mock(returncode=0, stdout='\n'),
                 Mock(returncode=0, stdout='\n'),
             ]) as run:
            status, payload = controller.service_logs('zilean', 60)
        self.assertEqual(status, 404)
        self.assertEqual(run.call_count, 2)
        self.assertIn('-q', run.call_args_list[0].args[0])
        self.assertIn('-aq', run.call_args_list[1].args[0])

    def test_logs_fall_back_to_stopped_container_and_align_tail_cap(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller.subprocess, 'run', side_effect=[
                 Mock(returncode=0, stdout='\n'),
                 Mock(returncode=0, stdout='abc123def456\n'),
                 Mock(returncode=0, stdout='stopped line'),
             ]) as run:
            status, payload = controller.service_logs('zilean', 500)
        self.assertEqual(status, 200)
        self.assertEqual(payload['logs'], 'stopped line')
        self.assertIn('-q', run.call_args_list[0].args[0])
        self.assertIn('-aq', run.call_args_list[1].args[0])
        self.assertEqual(run.call_args_list[2].args[0][-3:], ['--tail', '500', 'abc123def456'])

    def test_rebuild_lumiere_requires_exactly_one_target(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        for stdout in ('', 'one\ntwo\n'):
            with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
                 patch.object(controller, 'command_json', return_value=[own]), \
                 patch.object(controller.subprocess, 'run', side_effect=Mock(returncode=0, stdout=stdout)):
                status, payload = controller.rebuild_lumiere()
            self.assertEqual(status, 503)
            self.assertFalse(payload['success'])

    def test_rebuild_lumiere_execs_only_the_fixed_command(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller.subprocess, 'run', side_effect=[
                 Mock(returncode=0, stdout='feedface1234\n'),
                 Mock(returncode=0, stdout='accepted')]) as run:
            status, payload = controller.rebuild_lumiere()
        self.assertEqual(status, 200)
        self.assertTrue(payload['success'])
        self.assertEqual(run.call_args_list[1].args[0],
                         ['docker', 'exec', 'feedface1234', '/app/api', 'rebuild'])

    def test_rebuild_lumiere_maps_rejection_to_502(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', return_value=[own]), \
             patch.object(controller.subprocess, 'run', side_effect=[
                 Mock(returncode=0, stdout='feedface1234\n'),
                 Mock(returncode=1, stdout='private-detail')]):
            status, payload = controller.rebuild_lumiere()
        self.assertEqual(status, 502)
        self.assertNotIn('private-detail', payload['error'])

    def test_docker_ready_result_is_cached(self):
        controller._DOCKER_READY.update(value=False, at=0.0)
        with patch.object(controller.subprocess, 'run', return_value=Mock(returncode=0)) as run:
            self.assertTrue(controller.docker_ready())
            self.assertTrue(controller.docker_ready())
        run.assert_called_once()

    def test_apply_recreates_aiometadata_when_yomi_base_changes(self):
        self._check_metadata_switch(1, '', 'http://yomi:8080/v4')

    def test_apply_reverts_aiometadata_when_yomi_disabled(self):
        self._check_metadata_switch(0, 'http://yomi:8080/v4', 'https://api.tenrai.org/v4')

    def _check_metadata_switch(self, replicas, before, after):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'aiostreams': {},
            'aiometadata': {},
            'yomi': {'deploy': {'replicas': replicas}},
            'stack-bootstrap': {'restart': 'no'},
        }}
        steps = []

        def command(args, step, **kwargs):
            steps.append((step, args))

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'read_env_values', side_effect=[
                 {'JIKAN_API_BASE': before},
                 {'JIKAN_API_BASE': after},
                 {'JIKAN_API_BASE': after},
                 {'JIKAN_API_BASE': after},
             ]), \
             patch.object(controller.subprocess, 'run') as run, \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        # Yomi needs no seeding: no exec/php/artisan/indexer calls at all.
        run.assert_not_called()
        self.assertFalse(any('indexer:' in arg or arg in ('php', 'artisan', 'exec') for _step, args in steps for arg in args))
        recreated = [args for step, args in steps if step == 'Refreshing AIOMetadata metadata source']
        self.assertEqual(len(recreated), 1)
        self.assertIn('aiometadata', recreated[0])
        self.assertEqual(config['services']['aiometadata']['environment'],
                         {'JIKAN_API_BASE': after, 'JIKAN_API_URL': after})
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_apply_skips_aiometadata_recreate_when_yomi_base_unchanged(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'aiostreams': {},
            'aiometadata': {},
            'yomi': {'deploy': {'replicas': 1}},
            'stack-bootstrap': {'restart': 'no'},
        }}
        steps = []

        def command(args, step, **kwargs):
            steps.append((step, args))

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'read_env_values', side_effect=[
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4'},
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4/'},
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4/'},
             ]), \
             patch.object(controller.subprocess, 'run') as run, \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        run.assert_not_called()
        self.assertFalse(any('indexer:' in arg or arg in ('php', 'artisan', 'exec') for _step, args in steps for arg in args))
        self.assertFalse(any(step == 'Refreshing AIOMetadata metadata source' for step, _args in steps))
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_apply_restarts_aiostreams_when_tier_tag_state_changes(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {
            'aiostreams': {},
            'aiometadata': {},
            'yomi': {'deploy': {'replicas': 1}},
            'stack-bootstrap': {'restart': 'no'},
        }}
        steps = []

        def command(args, step, **kwargs):
            steps.append((step, args))

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, 'command_json', side_effect=[[own], config]), \
             patch.object(controller, 'read_env_values', side_effect=[
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4', 'PROWLARR_TIER_TAGS_STATE': 'old-digest'},
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4'},
                 {'JIKAN_API_BASE': 'http://yomi:8080/v4', 'PROWLARR_TIER_TAGS_STATE': 'new-digest'},
             ]), \
             patch.object(controller, 'log_command', side_effect=command):
            controller.apply()

        restarted = [args for step, args in steps if step == 'Refreshing Prowlarr indexer tags']
        self.assertEqual(len(restarted), 1)
        self.assertIn('restart', restarted[0])
        self.assertIn('aiostreams', restarted[0])
        self.assertEqual(controller.JOB['status'], 'complete')

    def test_handler_routes_logs_and_docker_ready(self):
        handler = mock_handler('/logs?container=zilean&tail=30')
        with patch.object(controller, 'service_logs', return_value=(200, {'container': 'zilean', 'logs': 'x'})) as logs:
            controller.Handler.do_GET(handler)
        logs.assert_called_once_with('zilean', 30)
        handler.respond.assert_called_once_with(200, {'container': 'zilean', 'logs': 'x'})

        handler = mock_handler('/docker-ready')
        with patch.object(controller, 'docker_ready', return_value=True):
            controller.Handler.do_GET(handler)
        handler.respond.assert_called_once_with(200, {'ready': True})

        handler = mock_handler('/nope')
        controller.Handler.do_GET(handler)
        handler.respond.assert_called_once_with(404, {'error': 'Unknown action'})

    def test_handler_runs_rebuild_lumiere_synchronously(self):
        handler = mock_handler('/rebuild-lumiere')
        with patch.object(controller, 'rebuild_lumiere', return_value=(200, {'success': True})) as rebuild:
            controller.Handler.do_POST(handler)
        rebuild.assert_called_once_with()
        handler.respond.assert_called_once_with(200, {'success': True})

    def test_control_socket_rejects_wrong_token(self):
        handler = mock_handler('/status')
        handler.headers = {'X-AIO-Control-Token': 'wrong-token'}
        controller.Handler.do_GET(handler)
        handler.respond.assert_called_once_with(401, {'error': 'unauthorized'})

    def test_control_socket_fails_closed_without_token(self):
        handler = Mock(path='/status')
        handler.headers = {'X-AIO-Control-Token': CONTROL_TOKEN}
        env = {k: v for k, v in controller.os.environ.items() if k != 'AIO_CONTROL_TOKEN'}
        with patch.dict(controller.os.environ, env, clear=True):
            controller.Handler.do_GET(handler)
        handler.respond.assert_called_once_with(401, {'error': 'unauthorized'})

    def test_docker_run_allowlist_rejects_unknown_shapes(self):
        for args in (
            ['docker', 'run', '-v', '/:/host', 'alpine'],
            ['docker', 'exec', 'aio-portal', 'sh'],
            ['docker', 'inspect', '--format', '{{.Config.Env}}', 'x'],
            ['docker', 'stats', '--no-stream', '--format', '{{.Name}}'],
            ['docker', 'info'],
            ['curl', 'http://example.invalid'],
            [],
        ):
            status, payload = controller.docker_run(args)
            self.assertEqual(status, 404, args)
            self.assertIn('error', payload)

    def test_docker_run_restarts_only_own_project_services(self):
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller, '_label_line', side_effect=[
                 ('aio-test', 'zilean'), ('other', 'zilean'), ('aio-test', 'portal')]), \
             patch.object(controller.subprocess, 'run',
                          return_value=Mock(returncode=0, stdout=b'', stderr=b'')) as run:
            status, _ = controller.docker_run(['docker', 'restart', 'aio-zilean-1'])
            self.assertEqual(status, 200)
            status, _ = controller.docker_run(['docker', 'restart', 'other-zilean-1'])
            self.assertEqual(status, 404)
            status, _ = controller.docker_run(['docker', 'restart', 'aio-portal-1'])
            self.assertEqual(status, 400)
        self.assertEqual(run.call_count, 1)

    def test_docker_run_exec_is_limited_to_own_shared_postgres(self):
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller, '_label_line', side_effect=[
                 ('aio-test', 'shared-postgres'), ('aio-test', 'shared-postgres'),
                 ('aio-test', 'aiostreams')]), \
             patch.object(controller.subprocess, 'run',
                          return_value=Mock(returncode=0, stdout=b'', stderr=b'')) as run:
            status, _ = controller.docker_run(
                ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', 'SELECT 1'])
            self.assertEqual(status, 200)
            status, _ = controller.docker_run(
                ['docker', 'exec', '-i', 'pg1', 'psql', '-U', 'postgres', '-d', 'postgres',
                 '-v', 'ON_ERROR_STOP=1'], input_bytes=b'SELECT 1')
            self.assertEqual(status, 200)
            status, _ = controller.docker_run(
                ['docker', 'exec', 'aio1', 'psql', '-U', 'postgres'])
            self.assertEqual(status, 404)
        self.assertEqual(run.call_count, 2)

    def test_docker_run_exec_rejects_unapproved_program_shapes(self):
        for args in (
            ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres'],
            ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', "COPY t TO PROGRAM 'id'"],
            ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', 'DROP TABLE t'],
            ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', 'SELECT 1; SELECT 2'],
            ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', 'SELECT 1 \\!'],
            ['docker', 'exec', 'pg1', 'pg_dump', '-U', 'postgres', '--clean'],
            ['docker', 'exec', 'pg1', 'pg_dump', '-U', 'postgres', '--clean', '--if-exists',
             '--create', '--no-owner', '--no-privileges', '--dbname', 'a;b'],
            ['docker', 'exec', 'pg1', 'pg_isready', '-U', 'postgres'],
            ['docker', 'exec', '-i', 'pg1', 'psql', '-U', 'postgres', '-c', 'SELECT 1'],
            ['docker', 'exec', '-i', 'pg1', 'sh', '-c', 'id'],
        ):
            status, payload = controller.docker_run(args)
            self.assertEqual(status, 404, args)
            self.assertIn('error', payload)

    def test_docker_run_exec_rejects_stdin_for_query_shapes(self):
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller, '_label_line', return_value=('aio-test', 'shared-postgres')), \
             patch.object(controller.subprocess, 'run',
                          return_value=Mock(returncode=0, stdout=b'', stderr=b'')) as run:
            status, _ = controller.docker_run(
                ['docker', 'exec', 'pg1', 'psql', '-U', 'postgres', '-At', '-c', 'SELECT 1'],
                input_bytes=b'SELECT 1')
        self.assertEqual(status, 400)
        run.assert_not_called()

    def test_docker_run_inspect_is_limited_to_own_project(self):
        fmt = '{{.State.Status}} {{.State.Running}}'
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller, '_label_line', side_effect=[
                 ('other', 'x'), ('aio-test', 'x')]), \
             patch.object(controller.subprocess, 'run',
                          return_value=Mock(returncode=0, stdout=b'', stderr=b'')) as run:
            status, _ = controller.docker_run(['docker', 'inspect', '--format', fmt, 'other1'])
            self.assertEqual(status, 404)
            status, _ = controller.docker_run(['docker', 'inspect', 'own1', '--format', fmt])
            self.assertEqual(status, 200)
        self.assertEqual(run.call_count, 1)

    def test_docker_run_transports_stats_output_as_base64(self):
        import base64
        with patch.object(controller.subprocess, 'run',
                         return_value=Mock(returncode=0, stdout=b'zilean\t12.3%\n', stderr=b'')):
            status, payload = controller.docker_run(
                ['docker', 'stats', '--no-stream', '--format', '{{.Name}}\t{{.MemPerc}}'])
        self.assertEqual(status, 200)
        self.assertEqual(payload['returncode'], 0)
        self.assertEqual(base64.b64decode(payload['stdout']), b'zilean\t12.3%\n')

    def test_docker_run_logs_are_scoped_to_the_project(self):
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_project_container_ids', return_value={'feedface1234'}), \
             patch.object(controller.subprocess, 'run',
                          return_value=Mock(returncode=0, stdout=b'', stderr=b'')) as run:
            status, _ = controller.docker_run(['docker', 'logs', '--tail', '120', 'feedface1234'])
            self.assertEqual(status, 200)
            status, _ = controller.docker_run(['docker', 'logs', '--tail', '120', 'deadbeef9999'])
            self.assertEqual(status, 404)
            status, _ = controller.docker_run(['docker', 'logs', '--tail', '9999', 'feedface1234'])
            self.assertEqual(status, 400)
        self.assertEqual(run.call_count, 1)

    def test_manage_tunnel_rejects_unknown_actions_and_tokenless_starts(self):
        status, payload = controller.manage_tunnel('destroy')
        self.assertEqual(status, 400)
        status, payload = controller.manage_tunnel('start', None)
        self.assertEqual(status, 400)
        self.assertIn('Tunnel Token', payload['error'])

    def test_manage_tunnel_start_verifies_running_container(self):
        def fake_run(args, **kwargs):
            if args[1] == 'compose' and 'up' in args:
                return Mock(returncode=0, stdout='done\n', stderr='')
            if args[1] == 'compose' and '-q' in args:
                return Mock(returncode=0, stdout='feedface1234\n', stderr='')
            if args[1] == 'inspect':
                return Mock(returncode=0, stdout='running true\n', stderr='')
            return Mock(returncode=0, stdout='', stderr='')
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller.subprocess, 'run', side_effect=fake_run), \
             patch.object(controller.time, 'sleep'):
            status, payload = controller.manage_tunnel('start', 'fixture-token')
        self.assertEqual(status, 200)
        self.assertTrue(payload['success'])
        self.assertEqual(payload['status'], 'running')

    def test_manage_tunnel_start_reports_failed_container(self):
        def fake_run(args, **kwargs):
            if args[1] == 'compose' and 'up' in args:
                return Mock(returncode=0, stdout='done\n', stderr='')
            if args[1] == 'compose' and '-q' in args:
                return Mock(returncode=0, stdout='feedface1234\n', stderr='')
            if args[1] == 'inspect':
                return Mock(returncode=0, stdout='exited false\n', stderr='')
            if args[1] == 'logs':
                return Mock(returncode=0, stdout='token rejected\n', stderr='')
            return Mock(returncode=0, stdout='', stderr='')
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller.subprocess, 'run', side_effect=fake_run), \
             patch.object(controller.time, 'sleep'):
            status, payload = controller.manage_tunnel('start', 'fixture-token')
        self.assertEqual(status, 502)
        self.assertFalse(payload['success'])
        self.assertEqual(payload['status'], 'failed')
        self.assertIn('token rejected', payload['error'])

    def test_validate_docker_args_rejects_compose_file_prefix_bypass(self):
        ok, err = controller._validate_docker_args([
            'docker', 'compose', '--project-directory', '/workspace',
            '-f', '/workspace_evil/docker-compose.yml', '-q', 'ps', 'aiostreams',
        ])
        self.assertFalse(ok)
        self.assertEqual(err, 'Unsupported compose file.')

        ok, err = controller._validate_docker_args([
            'docker', 'compose', '--project-directory', '/workspace',
            '-f', '/workspace/../etc/passwd', '-q', 'ps', 'aiostreams',
        ])
        self.assertFalse(ok)
        self.assertEqual(err, 'Unsupported compose file.')

        ok, err = controller._validate_docker_args([
            'docker', 'compose', '--project-directory', '/workspace',
            '-f', '/workspace/docker-compose.yml', '-q', 'ps', 'aiostreams',
        ])
        self.assertTrue(ok)
        self.assertIsNone(err)

    def test_redact_masks_short_secrets_query_params_and_xtream_url(self):
        import base64
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            b64_secret = base64.b64encode(b's3cr').decode()
            (root / '.env').write_text(
                'SHORT_KEY=abcd\n'
                f'USENET_PASS_B64={b64_secret}\n'
                'AIO_LIVE_TV_XTREAM_URL=http://xtream.example:8080/get.php?username=u&password=p\n'
            )
            with patch.object(controller, 'ROOT', root):
                line = (
                    'GET http://xtream.example:8080/get.php?username=u&password=p '
                    'abcd s3cr '
                    'https://h.example/x?api_key=k1&key=k2&access_token=k3&secret=k4&password=k5'
                )
                redacted = controller.redact(line)
        self.assertNotIn('abcd', redacted)
        self.assertNotIn('s3cr', redacted)
        self.assertNotIn('xtream.example', redacted)
        for leaked in ('k1', 'k2', 'k3', 'k4', 'k5'):
            self.assertNotIn(leaked, redacted)
        self.assertIn('api_key=[REDACTED]', redacted)
        self.assertIn('key=[REDACTED]', redacted)
        self.assertIn('access_token=[REDACTED]', redacted)
        self.assertIn('secret=[REDACTED]', redacted)
        self.assertIn('password=[REDACTED]', redacted)

    def test_psql_query_ok_rejects_dangerous_functions_and_keywords(self):
        self.assertTrue(controller._psql_query_ok('SELECT 1'))
        self.assertTrue(controller._psql_query_ok(
            "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres' ORDER BY datname"
        ))
        for bad in (
            "SELECT pg_read_file('/etc/passwd')",
            "SELECT pg_read_binary_file('/etc/shadow')",
            "SELECT pg_ls_dir('/tmp')",
            "SELECT lo_import('/etc/passwd')",
            "SELECT lo_export(1234, '/tmp/out')",
            "SELECT pg_sleep(10)",
            "SELECT * FROM dblink('host=1.2.3.4', 'SELECT 1') AS t(a int)",
            "SELECT 1; COPY t TO PROGRAM 'id'",
            "SELECT 1 -- comment",
            "SELECT set_config('log_statement', 'all', false)",
        ):
            with self.subTest(bad=bad):
                self.assertFalse(controller._psql_query_ok(bad))

    def test_tunnel_post_rejects_oversized_content_length_with_413(self):
        import io
        handler = controller.Handler.__new__(controller.Handler)
        handler.path = '/tunnel'
        handler.headers = {'Content-Length': '8193', 'X-AIO-Control-Token': CONTROL_TOKEN}
        handler.rfile = io.BytesIO(b'{}')
        responses = []
        handler.respond = lambda status, payload: responses.append((status, payload))
        handler.do_POST()
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0][0], 413)

    def test_validate_docker_args_rejects_leading_dash_inspect_target(self):
        fmt = '{{.State.Status}} {{.State.Running}}'
        ok, _ = controller._validate_docker_args(['docker', 'inspect', '-f', fmt, '--type=image'])
        self.assertFalse(ok)
        ok, _ = controller._validate_docker_args(['docker', 'inspect', '--type=image', '-f', fmt])
        self.assertFalse(ok)
        ok, _ = controller._validate_docker_args(['docker', 'inspect', '-f', fmt, 'own1'])
        self.assertTrue(ok)

    def test_apply_isolates_render_env_and_blocks_protected_keys(self):
        own = {'Config': {'Labels': {'com.docker.compose.project': 'aio-test'}},
               'Mounts': [{'Destination': '/workspace', 'Source': '/srv/aio'}]}
        config = {'services': {'aiostreams': {}}}
        seen = {}

        def fake_cmd_json(args, env=None):
            if 'inspect' in args:
                return [own]
            seen['env'] = env
            return config

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text(
                'CUSTOM_RENDER_VAR=from-env # inline comment\n'
                'AIO_CONTROL_TOKEN=evil-token\n'
                'AIO_COMPOSE_FILE=evil.yml\n'
                'DOCKER_HOST=tcp://evil:2375\n'
                'PATH=/evil/bin\n'
                'HOME=/evil\n'
                'USER=evil\n'
                'LOGNAME=evil\n'
                'SHELL=/evil/sh\n'
                'TMPDIR=/evil/tmp\n'
                'PYTHONPATH=/evil/py\n'
                'LD_PRELOAD=/evil.so\n'
                'SECRET_KEY=evil-secret\n',
                encoding='utf-8',
            )
            base_env = {
                'HOSTNAME': 'test',
                'AIO_CONTROL_TOKEN': CONTROL_TOKEN,
                'SECRET_KEY': 'deployment-secret',
                'PATH': '/usr/bin',
            }
            with patch.object(controller, 'ROOT', root), \
                 patch.dict(controller.os.environ, base_env, clear=True), \
                 patch.object(controller, 'command_json', side_effect=fake_cmd_json), \
                 patch.object(controller, 'log_command'):
                controller.apply()
                self.assertNotIn('CUSTOM_RENDER_VAR', controller.os.environ)
                self.assertEqual(controller.os.environ['AIO_CONTROL_TOKEN'], CONTROL_TOKEN)
                self.assertEqual(controller.os.environ['SECRET_KEY'], 'deployment-secret')
                self.assertNotIn('DOCKER_HOST', controller.os.environ)
                self.assertNotIn('LD_PRELOAD', controller.os.environ)
                self.assertNotIn('PYTHONPATH', controller.os.environ)

        render_env = seen['env']
        self.assertIsNotNone(render_env)
        self.assertEqual(render_env['CUSTOM_RENDER_VAR'], 'from-env')
        self.assertEqual(render_env['AIO_CONTROL_TOKEN'], CONTROL_TOKEN)
        self.assertEqual(render_env['SECRET_KEY'], 'deployment-secret')
        self.assertEqual(render_env['PATH'], '/usr/bin')
        for blocked in ('AIO_COMPOSE_FILE', 'DOCKER_HOST', 'HOME', 'USER',
                        'LOGNAME', 'SHELL', 'TMPDIR', 'PYTHONPATH', 'LD_PRELOAD'):
            self.assertNotIn(blocked, render_env)

    def test_validate_docker_args_rejects_unexpected_compose_ps_flags(self):
        for args in (
            ['docker', 'compose', '-H', 'tcp://evil:2375', '--project-directory', '/workspace',
             '-f', '/workspace/docker-compose.yml', '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--host', 'tcp://evil:2375', '--project-directory', '/workspace',
             '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--context', 'evil', '--project-directory', '/workspace',
             '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--env-file', '/etc/passwd', '--project-directory', '/workspace',
             '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--env-file=/etc/passwd', '--project-directory', '/workspace',
             '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--profile', '*', '--project-directory', '/workspace',
             '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--project-directory', '/workspace', '-f', '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--project-directory', '/workspace',
             '--project-directory', '/workspace', '-q', 'ps', 'aiostreams'],
            ['docker', 'compose', '--project-directory', '/workspace',
             '-q', 'ps', '-q', 'shared-postgres'],
        ):
            with self.subTest(args=args):
                ok, _ = controller._validate_docker_args(args)
                self.assertFalse(ok)
        ok, error = controller._validate_docker_args([
            'docker', 'compose', '--project-directory', '/workspace',
            'ps', '-q', 'shared-postgres',
        ])
        self.assertTrue(ok, error)

    def test_leading_dash_rejected_in_restart_exec_and_label_line(self):
        for args in (
            ['docker', 'restart', '--help'],
            ['docker', 'restart', '-t'],
            ['docker', 'exec', '-u=0', 'pg_isready', '-U', 'postgres', '-d', 'postgres'],
            ['docker', 'exec', '-i', '--privileged', 'psql', '-U', 'postgres', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1'],
        ):
            with self.subTest(args=args):
                ok, _ = controller._validate_docker_args(args)
                self.assertFalse(ok)
        with patch.object(controller.subprocess, 'run') as run:
            self.assertIsNone(controller._label_line('--type=image'))
            self.assertIsNone(controller._label_line('-f'))
            self.assertIsNone(controller._label_line(''))
        run.assert_not_called()

    def test_docker_run_logs_rejects_unicode_digits_and_zero(self):
        with patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_project_container_ids', return_value={'feedface1234'}), \
             patch.object(controller.subprocess, 'run') as run:
            for tail in ('²', '١٢', '0', '201', '-1'):
                with self.subTest(tail=tail):
                    status, _ = controller.docker_run(['docker', 'logs', '--tail', tail, 'feedface1234'])
                    self.assertEqual(status, 400)
        run.assert_not_called()

    def test_docker_run_post_validates_base64_input(self):
        import io
        for bad_input in ('not!valid!base64', 'YQ==\n', 'abc'):
            body = json.dumps({'args': ['docker', 'info', '--format', '{{.MemTotal}}'], 'input': bad_input}).encode('utf-8')
            handler = controller.Handler.__new__(controller.Handler)
            handler.path = '/docker-run'
            handler.headers = {'Content-Length': str(len(body)), 'X-AIO-Control-Token': CONTROL_TOKEN}
            handler.rfile = io.BytesIO(body)
            responses = []
            handler.respond = lambda status, payload: responses.append((status, payload))
            with patch.object(controller, 'docker_run') as run:
                handler.do_POST()
                run.assert_not_called()
            self.assertEqual(responses, [(400, {'error': 'Invalid docker-run payload.'})])

        valid_body = json.dumps({'args': ['docker', 'info', '--format', '{{.MemTotal}}'], 'input': 'U0VMRUNUIDE='}).encode('utf-8')
        handler = controller.Handler.__new__(controller.Handler)
        handler.path = '/docker-run'
        handler.headers = {'Content-Length': str(len(valid_body)), 'X-AIO-Control-Token': CONTROL_TOKEN}
        handler.rfile = io.BytesIO(valid_body)
        responses = []
        handler.respond = lambda status, payload: responses.append((status, payload))
        with patch.object(controller, 'docker_run', return_value=(200, {'returncode': 0})) as run:
            handler.do_POST()
            run.assert_called_once_with(['docker', 'info', '--format', '{{.MemTotal}}'], input_bytes=b'SELECT 1', timeout=30)
        self.assertEqual(responses, [(200, {'returncode': 0})])

    def test_manage_tunnel_redacts_fresh_unsaved_token(self):
        unsaved_token = 'cf-unsaved-secret-token-98765'

        def fake_run(args, **kwargs):
            if args[1] == 'compose' and 'up' in args:
                return Mock(returncode=1, stdout='', stderr=f'bad token {unsaved_token}')
            return Mock(returncode=0, stdout='', stderr='')

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(controller, 'ROOT', Path(directory)), \
             patch.dict(controller.os.environ, {'HOSTNAME': 'test'}), \
             patch.object(controller, '_own_project', return_value='aio-test'), \
             patch.object(controller.subprocess, 'run', side_effect=fake_run):
            status, payload = controller.manage_tunnel('start', unsaved_token)
        self.assertEqual(status, 502)
        self.assertNotIn(unsaved_token, payload['output'])
        self.assertNotIn(unsaved_token, payload['error'])
        self.assertIn('[REDACTED]', payload['error'])


class ApplicationUpdateTests(unittest.TestCase):
    old = 'sha256:' + '1' * 64
    new = 'sha256:' + '2' * 64
    target = 'registry.example/service:v1'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = {'services': {'aiostreams': {
            'image': self.target, 'healthcheck': {'test': ['CMD', 'probe']}}}}
        self.current = {'State': {'Health': {'Status': 'healthy'}}, 'Image': self.old}
        self.commands = []
        for patcher in (
            patch.object(controller, 'UPDATE_FILE', Path(temp.name) / 'updates.json'),
            patch.object(controller, 'UPDATE_BUSY', False),
            patch.dict(controller.JOB, {'status': 'idle'}),
            patch.dict(controller.os.environ, {'AIO_CONTROL_TOKEN': CONTROL_TOKEN}),
            patch.object(controller, 'render_project', return_value=('test', self.config, {})),
            patch.object(controller, 'command_json', return_value=[self.current]),
            patch.object(controller, 'update_command', side_effect=self.docker),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def docker(self, *args, timeout=None):
        self.commands.append(args)
        if args[0] == 'ps':
            self.assertIn('label=com.docker.compose.project=test', args)
            return 'fixture-container'
        if args[:2] == ('image', 'inspect'):
            return self.new if args[-1] == self.target else self.old
        if args[0] == 'compose':
            self.assertIn('--no-deps', args)
            self.assertIn('--wait', args)
            self.assertEqual(args[args.index('--pull') + 1], 'never')
            self.assertEqual(args[-1], 'aiostreams')
            self.assertEqual(args[args.index('-p') + 1], 'test')
            config = json.loads(Path(args[args.index('-f') + 1]).read_text())
            self.deployed = config['services']['aiostreams']['image']
        return ''

    def test_authenticated_schedule_defaults_off_and_persists(self):
        handler = mock_handler('/updates')
        controller.Handler.do_GET(handler)
        self.assertIsNone(handler.respond.call_args.args[1]['next'])
        handler = mock_handler('/updates/enable')
        with patch.object(controller.time, 'time', return_value=100):
            controller.Handler.do_POST(handler)
            self.assertEqual(handler.respond.call_args.args[0], 200)
            self.assertEqual(controller.update_status()['next'], 100 + 604800)
            self.assertEqual(controller.request_updates('scheduled'), 204)
        with patch.object(controller.time, 'time', return_value=604900), patch.object(controller.threading, 'Thread') as thread:
            self.assertEqual(controller.request_updates('scheduled'), 202)
            thread.assert_called_once_with(target=controller.run_updates, args=(False,), daemon=True)
            self.assertTrue(controller.update_status()['running'])
            self.assertEqual(controller.request_updates('run'), 409)
            apply = mock_handler('/apply')
            controller.Handler.do_POST(apply)
            self.assertEqual(apply.respond.call_args.args[0], 409)

    def test_rejects_invalid_token_arbitrary_updates_and_busy_setup(self):
        handler = mock_handler('/updates/run')
        handler.headers.clear()
        controller.Handler.do_POST(handler)
        self.assertEqual(handler.respond.call_args.args[0], 401)
        handler = mock_handler('/updates/shared-postgres')
        controller.Handler.do_POST(handler)
        self.assertEqual(handler.respond.call_args.args[0], 404)
        self.assertEqual(controller.request_updates('rollback'), 409)
        controller.JOB['status'] = 'running'
        self.assertEqual(controller.request_updates('run'), 409)

    def test_roll_back_image_and_hold_on_subsequent_setup(self):
        controller.request_updates('enable')
        controller.run_updates()
        self.assertEqual(self.deployed, self.target)
        self.assertEqual(controller.update_status()['rollback'], ['aiostreams'])
        self.assertEqual(controller.update_status()['results']['backup'], 'Verified')
        self.assertEqual(next(args for args in self.commands if args[0] == 'pull'), ('pull', self.target))
        actions = [args[0] for args in self.commands]
        self.assertLess(actions.index('exec'), actions.index('compose'))
        controller.run_updates(True)
        tag = controller.image_tag('test', 'aiostreams', self.old)
        self.assertEqual(self.deployed, tag)
        self.assertIsNone(controller.update_status()['next'])
        self.assertFalse(controller.update_status()['rollback'])
        controller.apply_image_holds('test', self.config)
        self.assertEqual(self.config['services']['aiostreams']['image'], tag)

    def test_backup_failure_stops_before_deployment_and_hides_error(self):
        with patch.object(controller, 'verified_snapshot', side_effect=RuntimeError('secret')):
            controller.run_updates()
        self.assertNotIn('secret', str(controller.update_status()))
        self.assertIn('incomplete', controller.update_status()['results']['backup'])
        self.assertFalse(hasattr(self, 'deployed'))

    def test_failed_health_check_restores_original_and_stops_schedule(self):
        controller.request_updates('enable')
        with patch.object(controller, 'deploy_image', side_effect=[RuntimeError('failure'), None]) as deploy:
            controller.run_updates()
        self.assertEqual(deploy.call_count, 2)
        self.assertEqual(deploy.call_args.args[-1], controller.image_tag('test', 'aiostreams', self.old))
        self.assertIn('restored', controller.update_status()['results']['aiostreams'])
        self.assertIsNone(controller.update_status()['next'])

    def test_failed_recovery_retains_recovery_reference(self):
        with patch.object(controller, 'deploy_image', side_effect=RuntimeError('failure')):
            controller.run_updates()
        self.assertIn('Rollback failed', controller.update_status()['results']['aiostreams'])
        self.assertEqual(controller.update_status()['rollback'], ['aiostreams'])

    def test_excludes_databases_local_builds_disabled_services_and_unhealthy(self):
        services = self.config['services']
        for name in ['portal', 'controller', 'shared-redis', 'shared-postgres', 'yomi', 'bttrsubs']:
            services[name] = dict(services['aiostreams'])
        services['bttrsubs']['build'] = {'context': '/workspace'}
        services['yomi']['deploy'] = {'replicas': 0}
        self.current['State']['Health']['Status'] = 'unhealthy'
        controller.run_updates()
        self.assertEqual(list(controller.update_status()['results']), ['aiostreams'])
        self.assertEqual([args[0] for args in self.commands], ['ps'])

    def test_no_replacement_for_current_images(self):
        self.current['Image'] = self.new
        controller.run_updates()
        self.assertEqual(controller.update_status()['results'], {'aiostreams': 'Up to date'})
        self.assertFalse(hasattr(self, 'deployed'))
        self.assertNotIn('exec', [args[0] for args in self.commands])
