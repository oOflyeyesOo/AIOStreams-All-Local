#!/usr/bin/env python3
"""
Unit tests for tools/resources.py
"""

import unittest
from unittest.mock import MagicMock, patch
import subprocess

from tools.resources import parse_bytes, get_stack_resources, resolve_compose_project


class TestResources(unittest.TestCase):
    def test_parse_bytes(self):
        self.assertEqual(parse_bytes("512MiB"), 512.0)
        self.assertEqual(parse_bytes("1GiB"), 1024.0)
        self.assertEqual(parse_bytes("1.5GiB"), 1536.0)
        self.assertEqual(parse_bytes("1024KiB"), 1.0)
        self.assertEqual(parse_bytes("invalid"), 0.0)
        self.assertEqual(parse_bytes("1.2.3MiB"), 0.0)
        self.assertEqual(parse_bytes("..MiB"), 0.0)
        self.assertEqual(parse_bytes(None), 0.0)

    @patch("subprocess.run")
    def test_project_filter_uses_container_ids_and_real_host_memory(self, run):
        listing=MagicMock(stdout='fixture-id\n',returncode=0)
        stats=MagicMock(stdout='custom-project-web-1\t1%\t128MiB / 256MiB\t50%\t0B / 0B\t1',returncode=0)
        host=MagicMock(stdout=str(8*1024**3),returncode=0)
        run.side_effect=[listing,stats,host]
        with patch.dict('os.environ',{'AIO_PROJECT_NAME':'custom-project'}):
            result=get_stack_resources()
        self.assertEqual(result['container_count'],1)
        self.assertEqual(result['host_limit_gb'],8)
        self.assertIn('fixture-id',run.call_args_list[1].args[0])
        self.assertIn('label=com.docker.compose.project=custom-project',run.call_args_list[0].args[0])

    @patch("subprocess.run",side_effect=subprocess.TimeoutExpired('docker',12))
    def test_docker_timeout_reports_failure(self, run):
        self.assertFalse(get_stack_resources()['success'])

    @patch("subprocess.run")
    def test_get_stack_resources(self, mock_run):
        mock_output = (
            "aiostreams\t0.5%\t120.5MiB / 15.57GiB\t0.75%\t10MB / 5MB\t11\n"
            "unrelated-container\t0.1%\t50MiB / 15.57GiB\t0.31%\t1MB / 1MB\t4\n"
            "bttrsubs\t1.2%\t80MiB / 15.57GiB\t0.50%\t20MB / 10MB\t15\n"
        )
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = mock_output
        mock_run.return_value = mock_proc

        # Filtered to AIO
        res = get_stack_resources(filter_aio=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["container_count"], 2)
        names = [c["name"] for c in res["containers"]]
        self.assertIn("aiostreams", names)
        self.assertIn("bttrsubs", names)
        self.assertNotIn("unrelated-container", names)
        self.assertEqual(res["total_mem_mb"], 120.5 + 80.0)

        # Unfiltered
        res_all = get_stack_resources(filter_aio=False)
        self.assertEqual(res_all["container_count"], 3)

    def test_resolve_compose_project_rejects_invalid_env_names(self):
        for bad in ("bad;name", "proj space", "proj/slash", "proj=x"):
            with self.subTest(bad=bad), patch.dict("os.environ", {"AIO_PROJECT_NAME": bad, "COMPOSE_PROJECT_NAME": ""}, clear=False):
                self.assertEqual(resolve_compose_project(), "")

    @patch("subprocess.run")
    def test_unresolved_project_matches_compose_v2_names(self, mock_run):
        mock_output = (
            "mystack-aiostreams-1\t0.5%\t120MiB / 15GiB\t0.8%\t1MB / 1MB\t5\n"
            "my.proj-shared-postgres-2\t0.2%\t80MiB / 15GiB\t0.5%\t1MB / 1MB\t3\n"
            "mystack-web-1\t0.1%\t50MiB / 15GiB\t0.3%\t1MB / 1MB\t2\n"
            "mystack-aiostreams-abc\t0.1%\t40MiB / 15GiB\t0.2%\t1MB / 1MB\t1\n"
        )
        mock_proc = MagicMock(returncode=0, stdout=mock_output)
        mock_run.return_value = mock_proc
        with patch("tools.resources.resolve_compose_project", return_value=""):
            res = get_stack_resources(filter_aio=True)
        names = [c["name"] for c in res["containers"]]
        self.assertEqual(names, ["mystack-aiostreams-1", "my.proj-shared-postgres-2"])


if __name__ == "__main__":
    unittest.main()
