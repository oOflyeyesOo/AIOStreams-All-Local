import base64
import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'docker_transport', Path(__file__).resolve().parents[1] / 'tools/docker_transport.py')
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)


class TransportTests(unittest.TestCase):
    def test_host_mode_runs_docker_directly(self):
        with patch.object(transport.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess(['docker', 'info'], 0, 'ok', '')
            result = transport.run(['docker', 'info', '--format', '{{.MemTotal}}'])
        run.assert_called_once()
        self.assertEqual(result.stdout, 'ok')

    def test_controller_mode_maps_stats_and_decodes_text(self):
        with patch.dict(transport.os.environ, {'COMPOSE_CONTROL_SOCKET': '/tmp/fixture.sock'}), \
             patch.object(transport, '_request', return_value={
                 'returncode': 0,
                 'stdout': base64.b64encode(b'zilean\t12%\n').decode('ascii'),
                 'stderr': ''}):
            result = transport.run(['docker', 'stats', '--no-stream',
                                    '--format', '{{.Name}}\t{{.MemPerc}}'])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'zilean\t12%\n')

    def test_controller_mode_preserves_bytes_and_forwards_input(self):
        with patch.dict(transport.os.environ, {'COMPOSE_CONTROL_SOCKET': '/tmp/fixture.sock'}), \
             patch.object(transport, '_request', return_value={
                 'returncode': 0,
                 'stdout': base64.b64encode(b'-- SQL').decode('ascii'),
                 'stderr': ''}) as request:
            result = transport.run(['docker', 'exec', 'pg1', 'pg_dump', '-U', 'postgres'],
                                    text=False, input=b'RESTORE ME')
        self.assertEqual(result.stdout, b'-- SQL')
        payload = request.call_args.args[0]
        self.assertEqual(base64.b64decode(payload['input']), b'RESTORE ME')

    def test_controller_mode_maps_restart_and_ps_shapes(self):
        responses = [
            {'returncode': 0, 'stdout': base64.b64encode(b'aio-zilean-1\n').decode('ascii'), 'stderr': ''},
            {'returncode': 0, 'stdout': base64.b64encode(b'aio-test\n').decode('ascii'), 'stderr': ''},
            {'returncode': 0, 'stdout': base64.b64encode(b'feedface1234\n').decode('ascii'), 'stderr': ''},
        ]
        with patch.dict(transport.os.environ, {'COMPOSE_CONTROL_SOCKET': '/tmp/fixture.sock'}), \
             patch.object(transport, '_request', side_effect=responses) as request:
            first = transport.run(['docker', 'restart', 'aio-zilean-1'])
            second = transport.run(['docker', 'ps', '--filter',
                                    'label=com.docker.compose.service=aiostreams',
                                    '--format', '{{ .Label "com.docker.compose.project" }}'])
            third = transport.run(['docker', 'ps', '-q', '--filter',
                                    'label=com.docker.compose.project=aio-test'])
        self.assertEqual(first.returncode, 0)
        self.assertEqual(second.stdout.strip(), 'aio-test')
        self.assertEqual(third.stdout.split(), ['feedface1234'])
        payloads = [call.args[0] for call in request.call_args_list]
        self.assertEqual(payloads[0]['args'], ['docker', 'restart', 'aio-zilean-1'])
        self.assertEqual(payloads[2]['args'], ['docker', 'ps', '-q', '--filter',
                                                'label=com.docker.compose.project=aio-test'])

    def test_controller_mode_refuses_unsupported_shapes(self):
        with patch.dict(transport.os.environ, {'COMPOSE_CONTROL_SOCKET': '/tmp/fixture.sock'}), \
             patch.object(transport, '_request', return_value={
                 'returncode': 1, 'stdout': '', 'stderr': ''}):
            with patch.object(transport, '_request',
                              side_effect=RuntimeError('Unsupported docker command')) as request:
                with self.assertRaises(RuntimeError):
                    transport.run(['docker', 'run', '-v', '/:/host', 'alpine'])
                request.assert_called_once()

    def test_check_flag_raises_on_failure_in_controller_mode(self):
        with patch.dict(transport.os.environ, {'COMPOSE_CONTROL_SOCKET': '/tmp/fixture.sock'}), \
             patch.object(transport, '_request', return_value={
                 'returncode': 2, 'stdout': '', 'stderr': 'boom'}):
            with self.assertRaises(subprocess.CalledProcessError):
                transport.run(['docker', 'restart', 'aio-zilean-1'], check=True)


if __name__ == '__main__':
    unittest.main()
