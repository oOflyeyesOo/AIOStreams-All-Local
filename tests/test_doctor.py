#!/usr/bin/env python3
"""Unit tests for tools/doctor.py."""

import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

from tools import doctor


class TestDoctor(unittest.TestCase):
    def test_read_env_file_parses_dotenv_without_overriding_environ(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "# comment\n"
                "export REALDEBRID_API_KEY='from_file'\n"
                "OVERRIDE_ME=from_file\n",
                encoding="utf-8",
            )
            with patch("pathlib.Path.cwd", return_value=Path(tmp)):
                with patch.dict("os.environ", {"OVERRIDE_ME": "from_env"}, clear=True):
                    env = doctor.read_env_file()
            self.assertEqual(env["REALDEBRID_API_KEY"], "from_file")
            self.assertEqual(env["OVERRIDE_ME"], "from_env")

    @patch("subprocess.run")
    def test_check_docker_ok_and_error(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="27.3.1\n", stderr="")
        res = doctor.check_docker()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["version"], "27.3.1")

        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="daemon down")
        res = doctor.check_docker()
        self.assertEqual(res["status"], "error")
        self.assertIn("daemon down", res["error"])

        mock_run.side_effect = subprocess.TimeoutExpired("docker", 6)
        res = doctor.check_docker()
        self.assertEqual(res["status"], "error")

    @patch("subprocess.run")
    def test_check_containers_parses_health_and_state(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=(
                "aiostreams\tUp 5 minutes (healthy)\trunning\n"
                "zilean\tExited (1) 2 minutes ago\texited\n"
            ),
        )
        res = doctor.check_containers()
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["containers"]["aiostreams"]["healthy"])
        self.assertFalse(res["containers"]["zilean"]["healthy"])

    @patch("subprocess.run")
    @patch("socket.socket")
    def test_check_postgres_socket_ok_and_missing_db_flagged(self, mock_socket_cls, mock_run):
        mock_sock = MagicMock()
        mock_socket_cls.return_value.__enter__.return_value = mock_sock
        mock_run.return_value = MagicMock(returncode=0, stdout="zilean\n")

        res = doctor.check_postgres({})
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["present_dbs"], ["zilean"])
        self.assertFalse(res["dbs_ok"])

        mock_run.return_value = MagicMock(returncode=0, stdout="zilean\naiometadata\n")
        res_ok = doctor.check_postgres({})
        self.assertTrue(res_ok["dbs_ok"])

    @patch("subprocess.run")
    @patch("socket.socket")
    def test_check_postgres_socket_failure_falls_back_to_pg_isready(self, mock_socket_cls, mock_run):
        mock_sock = MagicMock()
        mock_sock.connect.side_effect = ConnectionRefusedError("refused")
        mock_socket_cls.return_value.__enter__.return_value = mock_sock
        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")

        res = doctor.check_postgres({})
        self.assertEqual(res["status"], "error")
        self.assertIn("unreachable", res["error"].lower())

    @patch("subprocess.run")
    def test_check_redis_ok_and_error(self, mock_run):
        mock_run.side_effect = [
            MagicMock(returncode=0, stdout="PONG\n"),
            MagicMock(returncode=0, stdout="# Memory\nused_memory_human:1.23M\n"),
        ]
        res = doctor.check_redis({})
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["used_memory"], "1.23M")

        mock_run.side_effect = [MagicMock(returncode=1, stdout="")]
        res_err = doctor.check_redis({})
        self.assertEqual(res_err["status"], "error")

    def test_check_debrid_masks_tokens_and_validates_format(self):
        env = {
            "REALDEBRID_API_KEY": "A" * 40,
            "TORBOX_API_KEY": "short",
        }
        res = doctor.check_debrid(env)
        by_provider = {item["provider"]: item for item in res}
        self.assertTrue(by_provider["Real-Debrid"]["valid_format"])
        self.assertEqual(by_provider["Real-Debrid"]["token_masked"], "***")
        self.assertFalse(by_provider["TorBox"]["valid_format"])
        self.assertEqual(by_provider["TorBox"]["token_masked"], "***")

    @patch("urllib.request.urlopen")
    def test_check_endpoints_handles_200_401_and_errors(self, mock_urlopen):
        resp_200 = MagicMock(status=200)
        resp_200.__enter__.return_value = resp_200
        err_401 = urllib.error.HTTPError("http://localhost:3001/api/v1/status", 401, "Unauthorized", {}, None)
        mock_urlopen.side_effect = [resp_200, err_401]

        res = doctor.check_endpoints()
        self.assertEqual(len(res), 2)
        self.assertTrue(res[0]["healthy"])
        self.assertTrue(res[1]["healthy"])

        mock_urlopen.side_effect = OSError("connection refused")
        res_fail = doctor.check_endpoints()
        self.assertFalse(res_fail[0]["healthy"])
        self.assertEqual(res_fail[0]["status_code"], 0)

    def test_run_diagnostics_requires_dbs_ok(self):
        with (
            patch.object(doctor, "read_env_file", return_value={}),
            patch.object(doctor, "check_docker", return_value={"status": "ok"}),
            patch.object(doctor, "check_containers", return_value={"status": "ok", "containers": {}}),
            patch.object(doctor, "check_postgres", return_value={"status": "ok", "dbs_ok": False}),
            patch.object(doctor, "check_redis", return_value={"status": "ok"}),
            patch.object(doctor, "check_debrid", return_value=[]),
            patch.object(doctor, "check_endpoints", return_value=[]),
        ):
            diag = doctor.run_diagnostics()
        self.assertFalse(diag["overall_healthy"])

    @patch("subprocess.run")
    def test_run_repair_reports_failure_on_nonzero_exit(self, mock_run):
        mock_run.side_effect = [
            MagicMock(returncode=1, stdout="", stderr="psql failed"),
            MagicMock(returncode=1, stdout="", stderr="restart failed"),
        ]
        diag = {
            "postgres": {"status": "ok", "required_dbs": ["zilean"], "present_dbs": []},
            "containers": {"containers": {"zilean": {"healthy": False}}},
        }
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            doctor.run_repair(diag)
        out = buf.getvalue()
        self.assertIn("psql failed", out)
        self.assertIn("restart failed", out)
        self.assertNotIn("re-executed successfully", out)
        self.assertNotIn("restart command dispatched", out)


if __name__ == "__main__":
    unittest.main()
