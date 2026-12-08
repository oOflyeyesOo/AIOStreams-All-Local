"""Wizard prompt tests: indexers converter scheme stripping, storage and
bridge prompts, the storage preflight retry, and the all-defaults wizard
read count. Never provisions a container or calls providers."""

import base64
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from test_script_parity import _find_working_bash


ROOT = Path(__file__).resolve().parents[1]

# Fake `pvesm status -content rootdir` output: a small storage that cannot
# fit a 4 GiB disk and a big one that can. Columns: Name Type Status
# Total Used Available(KiB) %.
PVESM_TWO = """#!/usr/bin/env bash
if [[ "$1" == "status" ]]; then
  printf '%s\\n' "Name Type Status Total Used Available %"
  printf '%s\\n' "small dir active 1000000 900000 102400 90%"
  printf '%s\\n' "bigstore lvm active 10000000 100000 10485760 10%"
  exit 0
fi
exit 1
"""

# Fake `pvesm` with a single rootdir storage (2 GiB free).
PVESM_ONE = """#!/usr/bin/env bash
if [[ "$1" == "status" ]]; then
  printf '%s\\n' "Name Type Status Total Used Available %"
  printf '%s\\n' "only dir active 1000000 900000 2097152 90%"
  exit 0
fi
exit 1
"""

# Fake `pvesm` with one storage holding exactly 10240 MiB free: too small
# for a 64 GiB disk (needs 67584 MiB) but exactly enough for 8 GiB
# (needs 8*1024 + 2048 = 10240 MiB).
PVESM_FIT8 = """#!/usr/bin/env bash
if [[ "$1" == "status" ]]; then
  printf '%s\\n' "Name Type Status Total Used Available %"
  printf '%s\\n' "bigstore lvm active 10000000 100000 10485760 10%"
  exit 0
fi
exit 1
"""


def decode_staging(text):
    values = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    servers = []
    if "USENET_EXTRA_SERVERS_B64" in values:
        servers = json.loads(base64.b64decode(values["USENET_EXTRA_SERVERS_B64"]).decode())
    indexers = []
    if "USENET_EXTRA_INDEXERS_B64" in values:
        indexers = json.loads(base64.b64decode(values["USENET_EXTRA_INDEXERS_B64"]).decode())
    return servers, indexers


class WizardPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bash = _find_working_bash()
        cls.source = (ROOT / "scripts/proxmox-lxc.sh").read_text(encoding="utf-8")

    def run_fixture(self, body, files=None, answers=None):
        if not self.bash:
            self.skipTest("No working Bash available")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Load definitions only: no host discovery, installer main or Docker calls.
            loader = re.sub(r'^main "\$@"\s*$', ':', self.source, count=1, flags=re.MULTILINE)
            # Substitute only the input descriptor, retaining the actual prompt/read
            # functions. This makes the wizard deterministic without a real terminal.
            if answers is not None:
                loader = loader.replace("</dev/tty", "<&3")
                (root / "answers.txt").write_text("\n".join(answers) + "\n", encoding="utf-8", newline="\n")
                body = "exec 3<answers.txt\n" + body
            (root / "loader.sh").write_text(loader, encoding="utf-8", newline="\n")
            for name, value in (files or {}).items():
                (root / name).write_text(value, encoding="utf-8", newline="\n")
            result = subprocess.run(
                [self.bash, "-c", 'source ./loader.sh\n' + body],
                cwd=root, capture_output=True, text=True, timeout=30,
            )
            contents = {
                item.name: item.read_text(encoding="utf-8")
                for item in root.iterdir()
                if item.is_file() and item.name not in {"loader.sh", "answers.txt"}
            }
            return result, contents

    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    # --- Fix 1: server hosts pasted as URLs -------------------------------

    def test_server_host_with_https_scheme_is_stripped(self):
        data = {"servers": [{"host": "https://newshosting.tweaknews.eu", "port": 563,
                             "username": "fixture-user", "password": "fixture-pass"}]}
        result, files = self.run_fixture(
            "aio_indexers_file_convert ./idx.json ./out.env\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        servers, _ = decode_staging(files["out.env"])
        self.assertEqual(servers[0]["host"], "newshosting.tweaknews.eu")
        self.assertEqual(servers[0]["port"], "563")
        self.assertIn("WARNING", result.stderr)

    def test_server_host_with_scheme_port_and_path_is_stripped(self):
        data = {"servers": [{"host": "https://news.fixture.invalid:119/some/path?x=1",
                             "port": 119, "username": "fixture-user",
                             "password": "fixture-pass"}]}
        result, files = self.run_fixture(
            "aio_indexers_file_convert ./idx.json ./out.env\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        servers, _ = decode_staging(files["out.env"])
        self.assertEqual(servers[0]["host"], "news.fixture.invalid")
        self.assertEqual(servers[0]["port"], "119")

    def test_server_host_plain_hostname_still_works(self):
        data = {"servers": [{"host": "news.fixture.invalid",
                             "username": "fixture-user", "password": "fixture-pass"}]}
        result, files = self.run_fixture(
            "aio_indexers_file_convert ./idx.json ./out.env\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        servers, _ = decode_staging(files["out.env"])
        self.assertEqual(servers[0]["host"], "news.fixture.invalid")
        self.assertEqual(servers[0]["port"], "563")
        self.assertNotIn("WARNING", result.stderr)

    def test_server_host_invalid_still_fails_with_improved_message(self):
        data = {"servers": [{"host": "not a host!!",
                             "username": "fixture-user", "password": "fixture-pass"}]}
        result, _ = self.run_fixture(
            "if aio_indexers_file_convert ./idx.json ./out.env; then exit 90; fi\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        self.assertIn("drop the https://", result.stderr)

    def test_server_host_bracketed_ipv6_with_port_is_stripped(self):
        data = {"servers": [{"host": "https://[2001:db8::1]:563",
                             "username": "fixture-user", "password": "fixture-pass"}]}
        result, files = self.run_fixture(
            "aio_indexers_file_convert ./idx.json ./out.env\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        servers, _ = decode_staging(files["out.env"])
        self.assertEqual(servers[0]["host"], "2001:db8::1")

    def test_indexer_url_keeps_full_url(self):
        data = {"indexers": [{"url": "https://api.nzbplanet.invalid",
                              "apiKey": "fixture-key"}]}
        result, files = self.run_fixture(
            "aio_indexers_file_convert ./idx.json ./out.env\n",
            {"idx.json": json.dumps(data)},
        )
        self.assert_ok(result)
        _, indexers = decode_staging(files["out.env"])
        self.assertEqual(indexers[0]["url"], "https://api.nzbplanet.invalid")

    def test_build_indexers_file_strips_scheme_from_server_host(self):
        answers = ["", "https://news.fixture.invalid", "", "fixture-user",
                   "fixture-pass", "", "", "n", "n"]
        result, files = self.run_fixture(
            "wizard_build_indexers_file ./idx.json\n", answers=answers)
        self.assert_ok(result)
        data = json.loads(files["idx.json"])
        self.assertEqual(data["servers"][0]["host"], "news.fixture.invalid")
        self.assertIn("Stripped the URL scheme", result.stdout + result.stderr)
        self.assertNotIn("fixture-pass", result.stdout + result.stderr)

    # --- Fix 2: storage prompt --------------------------------------------

    def test_prompt_storage_picks_second_storage(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "STORAGE=small\n"
            "wizard_prompt_storage\n"
            "[[ \"$STORAGE\" == bigstore ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"pvesm": PVESM_TWO},
            answers=["2"],
        )
        self.assert_ok(result)
        self.assertIn("bigstore (10 GiB free)", result.stdout + result.stderr)

    def test_prompt_storage_default_accepts_detected(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "STORAGE=small\n"
            "wizard_prompt_storage\n"
            "[[ \"$STORAGE\" == small ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"pvesm": PVESM_TWO},
            answers=[""],
        )
        self.assert_ok(result)

    def test_prompt_storage_skipped_when_given(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "STORAGE=small\n"
            "wizard_mark_given storage\n"
            "wizard_prompt_storage\n"
            "[[ \"$STORAGE\" == small ]]\n",
            {"pvesm": PVESM_TWO},
            answers=[],
        )
        self.assert_ok(result)

    def test_prompt_storage_single_storage_needs_no_choice(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "STORAGE=only\n"
            "wizard_prompt_storage\n"
            "[[ \"$STORAGE\" == only ]]\n",
            {"pvesm": PVESM_ONE},
            answers=[],
        )
        self.assert_ok(result)

    # --- Fix 3: bridge prompt ---------------------------------------------

    def test_prompt_bridge_picks_second_bridge(self):
        result, _ = self.run_fixture(
            "mkdir -p ./fakenet/vmbr0/bridge ./fakenet/vmbr1/bridge\n"
            "glob_matches() { local -n _gm_out=\"$1\"; shift; "
            "_gm_out=(\"./fakenet/vmbr0/bridge\" \"./fakenet/vmbr1/bridge\"); }\n"
            "BRIDGE=vmbr0\n"
            "wizard_prompt_bridge\n"
            "[[ \"$BRIDGE\" == vmbr1 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=["2"],
        )
        self.assert_ok(result)

    def test_prompt_bridge_default_accepts_detected(self):
        result, _ = self.run_fixture(
            "mkdir -p ./fakenet/vmbr0/bridge ./fakenet/vmbr1/bridge\n"
            "glob_matches() { local -n _gm_out=\"$1\"; shift; "
            "_gm_out=(\"./fakenet/vmbr0/bridge\" \"./fakenet/vmbr1/bridge\"); }\n"
            "BRIDGE=vmbr0\n"
            "wizard_prompt_bridge\n"
            "[[ \"$BRIDGE\" == vmbr0 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=[""],
        )
        self.assert_ok(result)

    def test_prompt_bridge_skipped_when_given(self):
        result, _ = self.run_fixture(
            "mkdir -p ./fakenet/vmbr0/bridge ./fakenet/vmbr1/bridge\n"
            "glob_matches() { local -n _gm_out=\"$1\"; shift; "
            "_gm_out=(\"./fakenet/vmbr0/bridge\" \"./fakenet/vmbr1/bridge\"); }\n"
            "BRIDGE=vmbr0\n"
            "wizard_mark_given bridge\n"
            "wizard_prompt_bridge\n"
            "[[ \"$BRIDGE\" == vmbr0 ]]\n",
            answers=[],
        )
        self.assert_ok(result)

    # --- Fix 2: storage preflight retry -----------------------------------

    def test_wizard_storage_retry_picks_bigger_storage(self):
        # This VM has ~427 MiB free, so the RAM check cannot pass here; an
        # empty MEMORY skips it (preflight is normally reached after
        # validate_inputs, which guarantees numeric MEMORY), isolating the
        # storage retry.
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "MEMORY=\n"
            "DISK=4\n"
            "STORAGE=small\n"
            "WIZARD_RAN=1\n"
            "DRY_RUN=0\n"
            "preflight_creation_resources\n"
            "[[ \"$STORAGE\" == bigstore ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"pvesm": PVESM_TWO},
            answers=["1", "2"],
        )
        self.assert_ok(result)

    def test_wizard_storage_retry_smaller_disk(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "MEMORY=\n"
            "DISK=64\n"
            "STORAGE=bigstore\n"
            "WIZARD_RAN=1\n"
            "DRY_RUN=0\n"
            "preflight_creation_resources\n"
            "[[ \"$DISK\" == 8 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"pvesm": PVESM_FIT8},
            answers=["2", "8"],
        )
        self.assert_ok(result)

    def test_noninteractive_storage_failure_still_dies(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./pvesm\n"
            "MEMORY=\n"
            "DISK=4\n"
            "STORAGE=small\n"
            "WIZARD_RAN=0\n"
            "DRY_RUN=0\n"
            "if (preflight_creation_resources); then exit 90; fi\n",
            {"pvesm": PVESM_TWO},
            answers=[],
        )
        self.assert_ok(result)
        self.assertIn("Free space or pass a smaller --disk", result.stdout + result.stderr)

    # --- Wizard read count (fixes 2 + 3 add prompts) ----------------------

    def test_all_defaults_wizard_consumes_exactly_twelve_reads(self):
        # hostname, ctid, os, cores, memory, disk, gpu, network, domain,
        # backup, keys path, indexers path. Storage is skipped (no pvesm
        # off-host) and bridge is skipped (no bridges in this VM), so
        # neither new prompt reads here; the prompt functions are covered
        # above. The leftover check pins the count: one missing line dies
        # on EOF, one extra line fails the check.
        answers = ["test-lxc", "101", "", "", "", "", "", "", "", "n", "none", "none"]
        result, files = self.run_fixture(
            "run_interactive_wizard\n"
            "[[ \"$WIZARD_RAN\" == 1 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=answers,
        )
        self.assert_ok(result)
        self.assertEqual(files, {})


if __name__ == "__main__":
    unittest.main()
