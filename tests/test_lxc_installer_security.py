"""Offline wrapper tests: curl serves a harmless fixture, never the LXC installer."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BASH = (str(Path("C:/Program Files/Git/bin/bash.exe"))
        if os.name == "nt" and Path("C:/Program Files/Git/bin/bash.exe").exists()
        else shutil.which("bash"))


@unittest.skipUnless(BASH, "Bash required for installer wrapper checks")
class LxcInstallerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        for name in ("bin", "fixtures", "stage", "cwd"):
            (self.base / name).mkdir()
        self.script = self.base / "fixtures/proxmox-lxc.sh"
        self.script.write_text(
            '#!/usr/bin/env bash\nset -eu\n'
            'printf "%s\\n" "$@" > "$TEST_REPORT"\n'
            'printf "%s\\n" "$0" >> "$TEST_REPORT"\n'
            'stat -c "%a" "$(dirname "$0")" "$0" >> "$TEST_REPORT"\n'
            'exit "${TEST_EXIT:-0}"\n', encoding="utf-8", newline="\n")
        digest = hashlib.sha256(self.script.read_bytes()).hexdigest()
        self.checksum = self.base / "fixtures/proxmox-lxc.sh.sha256"
        self.checksum.write_text(f"{digest}  proxmox-lxc.sh\n", encoding="utf-8")
        fake_curl = self.base / "bin/curl"
        fake_curl.write_text(
            '#!/usr/bin/env bash\nset -eu\n'
            '[[ "${TEST_DOWNLOAD_FAIL:-0}" != 1 ]] || exit 22\n'
            '[[ "$1" == -fsSL && "$2" == --proto && "$3" == "=https" && "$4" == -o ]] || exit 99\n'
            'cp "$TEST_FIXTURES/${6##*/}" "$5"\n',
            encoding="utf-8", newline="\n")
        fake_curl.chmod(0o755)
        self.wrapper = self.base / "installer.sh"
        self.wrapper.write_text((ROOT / "scripts/install-proxmox-lxc.sh").read_text(
            encoding="utf-8"), encoding="utf-8", newline="\n")
        self.report = self.base / "report"
        self.env = dict(os.environ, TMPDIR=(self.base / "stage").as_posix(),
                        TEST_FIXTURES=(self.base / "fixtures").as_posix(),
                        TEST_REPORT=self.report.as_posix())

    def run_wrapper(self, *args, **env):
        # Set PATH inside Bash so Windows PATH conversion cannot hide the mock.
        command = ('mockbin="$(cygpath -u "$1")"; ' if os.name == "nt"
                   else 'mockbin="$1"; ')
        command += ('export PATH="$mockbin:$PATH"; shift; '
                    '[[ "$(command -v curl)" == "$mockbin/curl" ]] || exit 98; '
                    'bash "$@"')
        result = subprocess.run(
            [BASH, "-c", command,
             "test", (self.base / "bin").as_posix(), self.wrapper.as_posix(), *args],
            cwd=self.base / "cwd", env=dict(self.env, **env),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        self.assertEqual(list((self.base / "stage").iterdir()), [],
                         "Temporary downloads must be cleaned on success and failure")
        return result

    def test_verified_fixture_receives_exact_arguments_and_cwd_files_survive(self):
        sentinel = self.base / "cwd/proxmox-lxc.sh"
        sentinel.write_text("existing local script", encoding="utf-8")
        result = self.run_wrapper("--non-interactive", "--aio-env-file", "keys with spaces.env")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.report.read_text().splitlines()
        self.assertEqual(lines[:3], ["--non-interactive", "--aio-env-file", "keys with spaces.env"])
        self.assertIn("aio-lxc-install.", lines[3])
        self.assertEqual(sentinel.read_text(), "existing local script")
        if os.name != "nt":
            self.assertEqual(lines[4:], ["700", "600"])

    def test_checksum_mismatch_never_runs_fixture(self):
        self.script.write_text(self.script.read_text() + "# changed bytes\n", encoding="utf-8")
        result = self.run_wrapper("--non-interactive")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MISMATCH", result.stderr)
        self.assertFalse(self.report.exists())

    def test_missing_checksum_entry_never_runs_fixture(self):
        self.checksum.write_text("not a checksum\n", encoding="utf-8")
        self.assertNotEqual(self.run_wrapper("--non-interactive").returncode, 0)
        self.assertFalse(self.report.exists())

    def test_download_failure_cleans_stage(self):
        result = self.run_wrapper("--non-interactive", TEST_DOWNLOAD_FAIL="1")
        self.assertEqual(result.returncode, 22)
        self.assertFalse(self.report.exists())

    def test_child_failure_preserved_and_stage_cleaned(self):
        result = self.run_wrapper("--non-interactive", TEST_EXIT="7")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertTrue(self.report.exists())

    def test_repo_proxmox_lxc_checksum_and_lf_endings(self):
        sha_path = ROOT / "scripts/proxmox-lxc.sh.sha256"
        raw_sha = sha_path.read_bytes()
        self.assertNotIn(b"\r\n", raw_sha, "proxmox-lxc.sh.sha256 must use LF line endings")
        res = subprocess.run(
            [BASH, (ROOT / "scripts/proxmox-lxc.sh").as_posix(), "--verify-checksum",
             (ROOT / "scripts/proxmox-lxc.sh").as_posix(), sha_path.as_posix()],
            cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == "__main__":
    unittest.main()
