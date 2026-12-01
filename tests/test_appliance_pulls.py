import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('pull_images', Path(__file__).resolve().parents[1] / 'docker/all-in-one/pull_images.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def result(code, error=''):
    return subprocess.CompletedProcess([], code, '', error)


class AppliancePullTests(unittest.TestCase):
    def test_rate_limit_recovers_with_serial_downloads(self):
        run = Mock(side_effect=[result(1, 'toomanyrequests'), result(0)])
        sleep = Mock()
        self.assertTrue(module.pull_images(['aiostreams', 'zilean'], run, sleep))
        sleep.assert_called_once_with(15)
        self.assertEqual(run.call_args.kwargs['env']['COMPOSE_PARALLEL_LIMIT'], '1')
        self.assertEqual(run.call_args.args[0][-2:], ['aiostreams', 'zilean'])

    def test_exhaustion_is_failure_with_bounded_backoff(self):
        run = Mock(return_value=result(1, '429 Too Many Requests'))
        sleep = Mock()
        self.assertFalse(module.pull_images(['aiostreams'], run, sleep))
        self.assertEqual(run.call_count, 4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [15, 30, 60])

    def test_permanent_errors_fail_without_retry(self):
        run = Mock(return_value=result(1, 'manifest unknown'))
        sleep = Mock()
        self.assertFalse(module.pull_images(['aiostreams'], run, sleep))
        self.assertEqual(run.call_count, 1)
        sleep.assert_not_called()

    def test_timeout_can_recover(self):
        run = Mock(side_effect=[subprocess.TimeoutExpired('docker', 180), result(0)])
        self.assertTrue(module.pull_images(['aiostreams'], run, Mock()))

    def test_startup_marker_precedes_dns_probe(self):
        script = (Path(__file__).parent / 'check_appliance.py').read_text()
        self.assertLess(script.index("'cat', '/runtime/appliance-startup-failed'"), script.index("'python3', '-c', probe"))


if __name__ == '__main__':
    unittest.main()
