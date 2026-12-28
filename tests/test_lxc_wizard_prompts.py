"""Wizard prompt tests: indexers converter scheme stripping, storage and
bridge prompts, the storage preflight retry, locale generation, UFW
DOCKER-USER rules, failed-units diagnostics, the AIOStreams repo prompt,
and the all-defaults wizard read count. Never provisions a container or
calls providers."""

import base64
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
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

# Fake `locale -a`: the wanted locale is missing (only the built-ins).
LOCALE_MISSING = """#!/usr/bin/env bash
if [[ "$1" == "-a" ]]; then
  printf '%s\\n' "C" "C.utf8" "POSIX"
  exit 0
fi
exit 0
"""

# Fake `locale -a`: the wanted locale is already generated.
LOCALE_PRESENT = """#!/usr/bin/env bash
if [[ "$1" == "-a" ]]; then
  printf '%s\\n' "C" "C.utf8" "POSIX" "en_US.utf8"
  exit 0
fi
exit 0
"""

# Fake `locale-gen`: logs the call, succeeds.
LOCALE_GEN = """#!/usr/bin/env bash
printf 'locale-gen %s\\n' "$*" >> calls.log
exit 0
"""

# Fake `locale-gen`: logs the call, fails.
LOCALE_GEN_FAILS = """#!/usr/bin/env bash
printf 'locale-gen %s\\n' "$*" >> calls.log
exit 1
"""

# Fake `update-locale`: logs the call, succeeds.
UPDATE_LOCALE = """#!/usr/bin/env bash
printf 'update-locale %s\\n' "$*" >> calls.log
exit 0
"""

# Fake `apt-get` that "installs" locales by materialising a locale-gen
# stub (copied from locale-gen.real, provided as a separate fixture file).
APT_GET_INSTALLS_LOCALES = """#!/usr/bin/env bash
printf 'apt-get %s\\n' "$*" >> calls.log
cp ./locale-gen.real ./locale-gen
chmod +x ./locale-gen
exit 0
"""

# Fake `iptables`: answers `-S DOCKER-USER` with the injected block.
IPTABLES_WITH_RULES = """#!/usr/bin/env bash
if [[ "$1" == "-S" && "$2" == "DOCKER-USER" ]]; then
  printf '%s\\n' "-N DOCKER-USER" "-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN" "-A DOCKER-USER -j ufw-user-forward" "-A DOCKER-USER -j RETURN"
  exit 0
fi
exit 0
"""

# Fake `iptables`: the DOCKER-USER chain does not exist (no output).
IPTABLES_EMPTY = """#!/usr/bin/env bash
exit 0
"""

# Fake `systemctl --failed`: two failed units.
SYSTEMCTL_FAILED = """#!/usr/bin/env bash
if [[ "$1" == "--failed" ]]; then
  printf '%s\\n' "ssh.service loaded failed failed OpenBSD Secure Shell server" "fail2ban.service loaded failed failed Fail2Ban Service"
  exit 0
fi
exit 0
"""

# Fake `systemctl --failed`: nothing failed.
SYSTEMCTL_CLEAN = """#!/usr/bin/env bash
exit 0
"""

# Minimal stock /etc/ufw/after.rules (no DOCKER-USER block yet).
AFTER_RULES_STOCK = """*filter
:INPUT ACCEPT [0:0]
:FORWARD ACCEPT [0:0]
:OUTPUT ACCEPT [0:0]
:ufw-after-input - [0:0]
:ufw-after-output - [0:0]
:ufw-after-forward - [0:0]
-A ufw-after-input -j RETURN
COMMIT
"""

AFTER6_RULES_STOCK = """*filter
:INPUT ACCEPT [0:0]
:FORWARD ACCEPT [0:0]
:OUTPUT ACCEPT [0:0]
:ufw6-after-input - [0:0]
:ufw6-after-output - [0:0]
:ufw6-after-forward - [0:0]
-A ufw6-after-input -j RETURN
COMMIT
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
            py_shim = ""
            if os.name == "nt":
                py_exec = shlex.quote(Path(sys.executable).as_posix())
                py_shim = f'python3() {{ {py_exec} "$@"; }}; export -f python3\n'
            result = subprocess.run(
                [self.bash, "-c", py_shim + 'source ./loader.sh\n' + body],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            contents = {
                item.name: item.read_text(encoding="utf-8")
                for item in root.iterdir()
                if item.is_file() and item.name not in {"loader.sh", "answers.txt"}
            }
            return result, contents

    def run_payload_fixture(self, body, files=None):
        # Like run_fixture, but for functions defined in the inner LXC
        # payload: emit the payload, strip its trailing
        # `lxc_payload_main "$@"` call, source it, then run the body.
        # Never provisions a container; stub commands live on PATH.
        if not self.bash:
            self.skipTest("No working Bash available")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            loader = re.sub(r'^main "\$@"\s*$', ':', self.source, count=1, flags=re.MULTILINE)
            (root / "loader.sh").write_text(loader, encoding="utf-8", newline="\n")
            for name, value in (files or {}).items():
                (root / name).write_text(value, encoding="utf-8", newline="\n")
            py_shim = ""
            if os.name == "nt":
                py_exec = shlex.quote(Path(sys.executable).as_posix())
                py_shim = f'python3() {{ {py_exec} "$@"; }}; export -f python3\n'
            script = (
                py_shim
                + "source ./loader.sh\n"
                + "emit_lxc_payload > payload.sh\n"
                + "sed -i '/^lxc_payload_main \"\\$@\"$/d' payload.sh\n"
                + "source ./payload.sh\n"
                + body
            )
            result = subprocess.run(
                [self.bash, "-c", script],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            contents = {
                item.name: item.read_text(encoding="utf-8")
                for item in root.iterdir()
                if item.is_file() and item.name not in {"loader.sh", "payload.sh"}
            }
            return result, contents

    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, (result.stdout or "") + (result.stderr or ""))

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

    # --- Wizard read count (fixes 2 + 3 add prompts, repo prompt adds one) -

    def test_all_defaults_wizard_consumes_exactly_thirteen_reads(self):
        # hostname, ctid, os, cores, memory, disk, gpu, network, domain,
        # repo, backup, keys path, indexers path, optional console password,
        # optional portal/addon password.
        # Storage is skipped (no pvesm off-host) and bridge is skipped (no
        # bridges in this VM), so neither new prompt reads here; the prompt
        # functions are covered above. The leftover check pins the count: one
        # missing line dies on EOF, one extra line fails the check.
        answers = ["test-lxc", "101", "", "", "", "", "", "", "", "", "n", "none", "none", "", ""]
        result, files = self.run_fixture(
            "run_interactive_wizard\n"
            "[[ \"$WIZARD_RAN\" == 1 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=answers,
        )
        self.assert_ok(result)

    def test_prompt_addon_password_validates_and_sets_env(self):
        result, _ = self.run_fixture(
            "AIO_ADDON_PASSWORD=\"\"\n"
            "wizard_prompt_addon_password\n"
            "[[ \"$AIO_ADDON_PASSWORD\" == \"MyStrongPass12\" ]]\n"
            "emit_lxc_payload | grep -q 'AIO_ADDON_PASSWORD'\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=["short", "MyStrongPass12", "mismatch", "MyStrongPass12", "MyStrongPass12"],
        )
        self.assert_ok(result)

    # --- Locale fixes ------------------------------------------------------

    def test_host_script_top_exports_quiet_locale(self):
        head = "\n".join(self.source.splitlines()[:25])
        self.assertIn('HOST_WANT_LOCALE="${LC_ALL:-${LANG:-}}"', head)
        self.assertIn('export LC_ALL=C.UTF-8', head)

    def test_payload_main_exports_quiet_locale(self):
        payload = self.source[self.source.index("lxc_payload_main() {"):]
        self.assertIn('LXC_WANT_LOCALE="${LANG:-}"', payload)
        self.assertIn('export LC_ALL=C.UTF-8', payload)

    def test_ensure_host_locale_generates_when_missing(self):
        result, files = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./locale ./locale-gen ./update-locale\n"
            "DRY_RUN=0\n"
            "HOST_WANT_LOCALE=\"en_US.UTF-8\"\n"
            "ensure_host_locale\n",
            {"locale": LOCALE_MISSING, "locale-gen": LOCALE_GEN,
             "update-locale": UPDATE_LOCALE},
        )
        self.assert_ok(result)
        self.assertIn("locale-gen en_US.UTF-8", files.get("calls.log", ""))
        self.assertIn("update-locale LANG=en_US.UTF-8", files.get("calls.log", ""))

    def test_ensure_host_locale_noop_when_present(self):
        result, files = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./locale ./locale-gen ./update-locale\n"
            "DRY_RUN=0\n"
            "HOST_WANT_LOCALE=\"en_US.UTF-8\"\n"
            "ensure_host_locale\n",
            {"locale": LOCALE_PRESENT, "locale-gen": LOCALE_GEN,
             "update-locale": UPDATE_LOCALE},
        )
        self.assert_ok(result)
        self.assertNotIn("calls.log", files)

    def test_ensure_host_locale_noop_when_unset_or_c(self):
        for want in ("", "C", "POSIX"):
            with self.subTest(want=want):
                result, files = self.run_fixture(
                    "export PATH=\"$PWD:$PATH\"\n"
                    "chmod +x ./locale ./locale-gen ./update-locale\n"
                    "DRY_RUN=0\n"
                    "HOST_WANT_LOCALE=\"%s\"\n"
                    "ensure_host_locale\n" % want,
                    {"locale": LOCALE_MISSING, "locale-gen": LOCALE_GEN,
                     "update-locale": UPDATE_LOCALE},
                )
                self.assert_ok(result)
                self.assertNotIn("calls.log", files)

    def test_ensure_host_locale_installs_locales_when_locale_gen_missing(self):
        # PATH excludes /usr/sbin so the real locale-gen cannot satisfy the
        # `command -v locale-gen` check; the stub apt-get "installs" it.
        result, files = self.run_fixture(
            "export PATH=\"$PWD:/usr/bin:/bin\"\n"
            "chmod +x ./locale ./apt-get ./update-locale\n"
            "DRY_RUN=0\n"
            "HOST_WANT_LOCALE=\"en_US.UTF-8\"\n"
            "ensure_host_locale\n",
            {"locale": LOCALE_MISSING, "apt-get": APT_GET_INSTALLS_LOCALES,
             "locale-gen.real": LOCALE_GEN, "update-locale": UPDATE_LOCALE},
        )
        self.assert_ok(result)
        calls = files.get("calls.log", "")
        self.assertIn("apt-get update", calls)
        self.assertIn("apt-get install -y locales", calls)
        self.assertIn("locale-gen en_US.UTF-8", calls)
        self.assertIn("update-locale LANG=en_US.UTF-8", calls)

    def test_ensure_host_locale_failure_warns_without_dying(self):
        result, _ = self.run_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./locale ./locale-gen ./update-locale\n"
            "DRY_RUN=0\n"
            "HOST_WANT_LOCALE=\"en_US.UTF-8\"\n"
            "if ensure_host_locale; then exit 91; fi\n"
            "echo SURVIVED\n",
            {"locale": LOCALE_MISSING, "locale-gen": LOCALE_GEN_FAILS,
             "update-locale": UPDATE_LOCALE},
        )
        self.assert_ok(result)
        self.assertIn("SURVIVED", result.stdout + result.stderr)
        self.assertIn("locale-gen 'en_US.UTF-8' failed", result.stdout + result.stderr)

    def test_payload_locale_missing_triggers_generate(self):
        result, files = self.run_payload_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./locale ./locale-gen ./update-locale\n"
            "DRY_RUN=0\n"
            "LXC_WANT_LOCALE=\"en_US.UTF-8\"\n"
            "lxc_ensure_locale\n",
            {"locale": LOCALE_MISSING, "locale-gen": LOCALE_GEN,
             "update-locale": UPDATE_LOCALE},
        )
        self.assert_ok(result)
        self.assertIn("locale-gen en_US.UTF-8", files.get("calls.log", ""))
        self.assertIn("update-locale LANG=en_US.UTF-8", files.get("calls.log", ""))

    # --- UFW / DOCKER-USER fixes -------------------------------------------

    def test_inject_docker_user_block_defines_forward_chain(self):
        result, files = self.run_payload_fixture(
            "DRY_RUN=0\n"
            "LAN_SUBNETS=\"10.0.0.0/8\"\n"
            "ENABLE_WIREGUARD_PORT=0\n"
            "lxc_inject_docker_user_block ./after.rules ufw-user-forward\n",
            {"after.rules": AFTER_RULES_STOCK},
        )
        self.assert_ok(result)
        text = files["after.rules"]
        self.assertIn(":ufw-user-forward - [0:0]", text)
        self.assertLess(
            text.index(":ufw-user-forward - [0:0]"),
            text.index("-A DOCKER-USER -j ufw-user-forward"),
        )

    def test_inject_docker_user_block_defines_ipv6_forward_chain(self):
        result, files = self.run_payload_fixture(
            "DRY_RUN=0\n"
            "LAN_SUBNETS=\"2001:db8::/32\"\n"
            "ENABLE_WIREGUARD_PORT=0\n"
            "lxc_inject_docker_user_block ./after6.rules ufw6-user-forward\n",
            {"after6.rules": AFTER6_RULES_STOCK},
        )
        self.assert_ok(result)
        text = files["after6.rules"]
        self.assertIn(":ufw6-user-forward - [0:0]", text)
        self.assertLess(
            text.index(":ufw6-user-forward - [0:0]"),
            text.index("-A DOCKER-USER -j ufw6-user-forward"),
        )

    def test_verify_docker_user_rules_passes_when_loaded(self):
        result, _ = self.run_payload_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./iptables\n"
            "DRY_RUN=0\n"
            "lxc_verify_docker_user_rules\n",
            {"iptables": IPTABLES_WITH_RULES},
        )
        self.assert_ok(result)
        self.assertIn("verified in the kernel", result.stdout + result.stderr)

    def test_verify_docker_user_rules_dies_when_missing(self):
        result, _ = self.run_payload_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./iptables\n"
            "DRY_RUN=0\n"
            "if ( lxc_verify_docker_user_rules ); then exit 91; fi\n"
            "echo SURVIVED\n",
            {"iptables": IPTABLES_EMPTY},
        )
        self.assert_ok(result)
        self.assertIn("SURVIVED", result.stdout + result.stderr)
        self.assertIn("not in the kernel", result.stdout + result.stderr)

    def test_verify_docker_user_rules_dry_run_prints(self):
        result, _ = self.run_payload_fixture(
            "DRY_RUN=1\n"
            "lxc_verify_docker_user_rules\n",
        )
        self.assert_ok(result)
        self.assertIn("[DRY-RUN]", result.stdout + result.stderr)

    # --- Failed-units diagnostics ------------------------------------------

    def test_report_failed_units_names_failures(self):
        result, _ = self.run_payload_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./systemctl\n"
            "DRY_RUN=0\n"
            "lxc_report_failed_units\n",
            {"systemctl": SYSTEMCTL_FAILED},
        )
        self.assert_ok(result)
        out = result.stdout + result.stderr
        self.assertIn("ssh.service", out)
        self.assertIn("fail2ban.service", out)

    def test_report_failed_units_quiet_when_clean(self):
        result, _ = self.run_payload_fixture(
            "export PATH=\"$PWD:$PATH\"\n"
            "chmod +x ./systemctl\n"
            "DRY_RUN=0\n"
            "lxc_report_failed_units\n",
            {"systemctl": SYSTEMCTL_CLEAN},
        )
        self.assert_ok(result)
        self.assertNotIn("Failed systemd units", result.stdout + result.stderr)

    def test_report_failed_units_dry_run_prints(self):
        result, _ = self.run_payload_fixture(
            "DRY_RUN=1\n"
            "lxc_report_failed_units\n",
        )
        self.assert_ok(result)
        self.assertIn("[DRY-RUN]", result.stdout + result.stderr)

    # --- AIOStreams repo prompt --------------------------------------------

    def test_is_valid_aio_repo_url(self):
        result, _ = self.run_fixture(
            "is_valid_aio_repo_url \"https://github.com/oOflyeyesOo/AIOStreams-All-Local\"\n"
            "is_valid_aio_repo_url \"git@github.com:oOflyeyesOo/AIOStreams-All-Local.git\"\n"
            "is_valid_aio_repo_url \"ssh://git@github.com/oOflyeyesOo/repo.git\"\n"
            "if is_valid_aio_repo_url \"ftp://example.com/repo\"; then exit 91; fi\n"
            "if is_valid_aio_repo_url \"https://\"; then exit 92; fi\n"
            "if is_valid_aio_repo_url \"-x\"; then exit 93; fi\n",
        )
        self.assert_ok(result)

    def test_repo_prompt_enter_accepts_default(self):
        result, _ = self.run_fixture(
            "AIO_REPO_URL=\"\"\n"
            "wizard_prompt_repo\n"
            "[[ \"$AIO_REPO_URL\" == \"https://github.com/oOflyeyesOo/AIOStreams-All-Local\" ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=[""],
        )
        self.assert_ok(result)

    def test_repo_prompt_none_skips(self):
        result, _ = self.run_fixture(
            "AIO_REPO_URL=\"\"\n"
            "wizard_prompt_repo\n"
            "[[ -z \"$AIO_REPO_URL\" ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=["NONE"],
        )
        self.assert_ok(result)

    def test_repo_prompt_invalid_reprompts_then_accepts(self):
        result, _ = self.run_fixture(
            "AIO_REPO_URL=\"\"\n"
            "wizard_prompt_repo\n"
            "[[ \"$AIO_REPO_URL\" == \"https://github.com/example/repo\" ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=["not a url", "https://github.com/example/repo"],
        )
        self.assert_ok(result)

    def test_repo_prompt_ssh_url_accepted(self):
        result, _ = self.run_fixture(
            "AIO_REPO_URL=\"\"\n"
            "wizard_prompt_repo\n"
            "[[ \"$AIO_REPO_URL\" == \"git@github.com:oOflyeyesOo/AIOStreams-All-Local.git\" ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=["git@github.com:oOflyeyesOo/AIOStreams-All-Local.git"],
        )
        self.assert_ok(result)


if __name__ == "__main__":
    unittest.main()
