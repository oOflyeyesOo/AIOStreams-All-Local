"""Parity tests for the portal URL lists in setup.sh and setup.ps1.

The 9 portal URLs are printed by both install scripts (setup.sh's
show_links() and setup.ps1's Show-StremioLinks).
They drifted before, so this test pins them: the two scripts must list
the same services, in the same order, at the same ports and paths, and
the expected list itself is pinned so both scripts cannot drift
together. The intentional differences between the scripts are pinned
too: setup.ps1's menu item 1 ("Open Setup Portal", $ListenPort) and
setup.sh's cli_wizard are each other's only, by design.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]

# A portal URL bullet line, as rendered by both scripts:
#   • Appliance Hub (Landing Page): http://localhost:8088
# The bullet is required so the Docker image-tag bullets in the
# Build-AllInOneImage functions (no URL) and the bare localhost URLs
# in the ps1 menu / Open-SetupPortal helper (no bullet) are excluded.
PORTAL_URL_RE = re.compile(r"•\s+(.+?):\s+(http://localhost:\d+(?:/[^\s\"\\]*)?)")

EXPECTED_PORTAL_URLS = [
    ("Appliance Hub (Landing Page)", "http://localhost:8088"),
    ("AIOStreams Portal", "http://localhost:3001"),
    ("AIOStreams Web Player", "http://localhost:3001/jellyfin/web/"),
    ("AIOMetadata", "http://localhost:4005"),
    ("BttrSubs Subtitles", "http://localhost:7000"),
    ("Yomi Anime Meta", "http://localhost:7006"),
    ("Prowlarr Indexers", "http://localhost:9696"),
    ("Zilean Hash Cache", "http://localhost:8181"),
]


def extract_portal_urls(script_text: str) -> list[tuple[str, str]]:
    """Return the ordered (label, url) pairs from the portal URL bullets."""
    return PORTAL_URL_RE.findall(script_text)


class ScriptParityTests(unittest.TestCase):
    def setUp(self):
        self.sh_text = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.ps1_text = (ROOT / "setup.ps1").read_text(encoding="utf-8")

    def test_each_script_lists_eight_portal_urls(self):
        for label, text in (("setup.sh", self.sh_text), ("setup.ps1", self.ps1_text)):
            with self.subTest(script=label):
                self.assertEqual(len(extract_portal_urls(text)), 8, label)

    def test_portal_url_lists_match(self):
        self.assertEqual(
            extract_portal_urls(self.sh_text),
            extract_portal_urls(self.ps1_text),
            "setup.sh and setup.ps1 portal URL lists have drifted apart",
        )

    def test_portal_urls_match_expected_list(self):
        # Pins the list itself, so changing a port in both scripts at
        # once still fails until this expectation is updated deliberately.
        self.assertEqual(
            extract_portal_urls(self.sh_text),
            EXPECTED_PORTAL_URLS,
        )

    def test_intentional_differences_preserved(self):
        # ps1-only: menu item 1 opens the Setup Portal in the browser.
        self.assertIn("function Open-SetupPortal", self.ps1_text)
        self.assertIn('"1" { Open-SetupPortal -ListenPort $Port; pause }', self.ps1_text)
        # sh-only: the interactive CLI configuration wizard.
        self.assertIn("cli_wizard() {", self.sh_text)
        # And neither feature leaked into the other script.
        self.assertNotIn("Open Setup Portal", self.sh_text)
        self.assertNotIn("cli_wizard", self.ps1_text)

    def test_extractor_ignores_non_portal_bullets(self):
        sample = (
            'Write-Host " 1) Open Setup Portal in Browser (http://localhost:8088)"\n'
            'Write-Host "  • aiostreams-aio:latest"\n'
            'Write-Host "  • AIOMetadata:           http://localhost:4005"\n'
        )
        self.assertEqual(
            extract_portal_urls(sample),
            [("AIOMetadata", "http://localhost:4005")],
        )
        # The same sample with a different port must not compare equal:
        # this is the drift the parity test exists to catch.
        self.assertNotEqual(
            extract_portal_urls(sample),
            [("AIOMetadata", "http://localhost:4006")],
        )

    def test_setup_ps1_supports_dryrun_all_remove_orphans_and_python_discovery(self):
        self.assertRegex(self.ps1_text, r"\[switch\]\$DryRun")
        self.assertRegex(self.ps1_text, r"\[switch\]\$All")
        self.assertIn("Invoke-CleanCache -DryRun:$DryRun -All:$All", self.ps1_text)
        self.assertIn('@("compose", "up", "-d", "--remove-orphans")', self.ps1_text)
        self.assertIn("function Find-PythonCommand", self.ps1_text)
        self.assertNotIn("Get-Command python -ErrorAction SilentlyContinue", self.ps1_text)

    def test_setup_sh_preserves_existing_hooks_path(self):
        self.assertIn("git config --get core.hooksPath", self.sh_text)
        bash = _find_working_bash()
        if not bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "core.hooksPath", "/custom/hooks"], cwd=repo, check=True)
            fn_end = self.sh_text.index("\ncheck_prerequisites()")
            ensure_fn = self.sh_text[:fn_end]
            res = subprocess.run(
                [bash, "-c", f"set -e\n{ensure_fn}\nensure_directories >/dev/null"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            hooks = subprocess.check_output(
                ["git", "config", "--get", "core.hooksPath"],
                cwd=repo,
                text=True,
            ).strip()
            self.assertEqual(hooks, "/custom/hooks")


def _find_working_bash() -> str | None:
    """Return a bash executable capable of running POSIX shell scripts, or None."""
    candidates = []
    which_bash = shutil.which("bash")
    if which_bash:
        candidates.append(which_bash)
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if git_bash.is_file():
        candidates.append(str(git_bash))
    for candidate in candidates:
        try:
            probe = subprocess.run(
                [candidate, "-c", "true"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if probe.returncode == 0:
                return candidate
        except OSError:
            continue
    return None


class ProxmoxLxcScriptTests(unittest.TestCase):
    """Regression tests for scripts/proxmox-lxc.sh and its checksum."""

    @classmethod
    def setUpClass(cls):
        cls.script_path = ROOT / "scripts" / "proxmox-lxc.sh"
        cls.sha_path = ROOT / "scripts" / "proxmox-lxc.sh.sha256"
        cls.script_text = cls.script_path.read_text(encoding="utf-8")
        cls.bash = _find_working_bash()

    def _run_bash(self, body: str, cwd: Path | None = None, env: dict[str, str] | None = None):
        if not self.bash:
            self.skipTest("No working bash executable available")
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        return subprocess.run(
            [self.bash, "-c", body],
            cwd=cwd or ROOT,
            env=merged_env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _source_outer_and_payload_script(self) -> str:
        """Return bash code that loads both host and inner LXC functions without running main."""
        outer = re.sub(r'^main "\$@"\s*$', ':', self.script_text, count=1, flags=re.MULTILINE)
        return outer

    def test_checksum_matches_proxmox_lxc_script(self):
        actual = hashlib.sha256(self.script_path.read_bytes()).hexdigest()
        sha_line = self.sha_path.read_text(encoding="utf-8").strip()
        self.assertEqual(sha_line, f"{actual}  proxmox-lxc.sh")
        if self.bash:
            result = self._run_bash(
                'bash scripts/proxmox-lxc.sh --verify-checksum '
                'scripts/proxmox-lxc.sh scripts/proxmox-lxc.sh.sha256'
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_help_urls_match_script_version(self):
        # The --help quickstart/manual-install URLs are pinned to a release
        # tag. v1.4.2 shipped with them still pointing at v1.4.1, so a user
        # copying --help would have installed the previous release and
        # missed the v1.4.2 fixes. Pin them to SCRIPT_VERSION, and pin the
        # installer's default version to the same value.
        match = re.search(
            r'^SCRIPT_VERSION="([^"]+)"', self.script_text, re.MULTILINE
        )
        self.assertIsNotNone(match, "SCRIPT_VERSION not found")
        version = match.group(1)
        help_urls = re.findall(
            r"https://raw\.githubusercontent\.com/[^ \n]*"
            r"proxmox-lxc-v[0-9][^ \n]*",
            self.script_text,
        )
        self.assertGreaterEqual(len(help_urls), 4, help_urls)
        for url in help_urls:
            self.assertIn(f"proxmox-lxc-v{version}/", url, url)
        installer_text = (ROOT / "scripts" / "install-proxmox-lxc.sh").read_text(
            encoding="utf-8"
        )
        installer_match = re.search(
            r'VERSION="\$\{PROXMOX_LXC_VERSION:-v([^}]+)\}"', installer_text
        )
        self.assertIsNotNone(installer_match, "installer default not found")
        self.assertEqual(installer_match.group(1), version)

    def test_bash_syntax_and_compose_run_flags(self):
        if self.bash:
            syntax = subprocess.run(
                [self.bash, "-n", str(self.script_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(syntax.returncode, 0, syntax.stderr)
        self.assertIn("ps --all -q stack-bootstrap", self.script_text)
        self.assertIn("--env-from-file", self.script_text)
        self.assertNotRegex(
            self.script_text,
            r"docker compose[^\n]*\brun\b[^\n]*--env-file\b",
        )

    def test_cleanup_removes_aio_indexers_staging_file(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            staging = tmp_dir / "staging.env"
            staging.write_text("USENET_EXTRA_SERVERS_B64=Zml4dHVyZQ==\n", encoding="utf-8", newline="\n")
            res = self._run_bash(
                f'source ./loader.sh\n'
                f'AIO_INDEXERS_STAGING_FILE=./staging.env\n'
                f'cleanup\n'
                f'[[ ! -e ./staging.env ]]\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertFalse(staging.exists())

    def test_lxc_read_env_value_strips_quotes_and_inline_comments(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            env_file = tmp_dir / ".env"
            env_file.write_text(
                'USENET_ENABLED="true" # enabled\n'
                "USENET_HOST='news.fixture.invalid' # primary\n"
                'EMPTY_HASH= # comment only\n'
                'export SPACED_KEY = true # exported\n',
                encoding="utf-8",
                newline="\n",
            )
            res = self._run_bash(
                'source ./loader.sh\n'
                'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                'printf "E=%s|H=%s|Z=%s|S=%s\\n" '
                '"$(lxc_read_env_value ./.env USENET_ENABLED)" '
                '"$(lxc_read_env_value ./.env USENET_HOST)" '
                '"$(lxc_read_env_value ./.env EMPTY_HASH)" '
                '"$(lxc_read_env_value ./.env SPACED_KEY)"\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("E=true|H=news.fixture.invalid|Z=|S=true", res.stdout)

    def test_lxc_apply_aio_indexers_file_handles_exited_and_missing_container(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            aio_dir = tmp_dir / "aio"
            aio_dir.mkdir()
            (aio_dir / "compose.yml").write_text("services: {}\n", encoding="utf-8")
            (aio_dir / ".env").write_text(
                'USENET_ENABLED="true" # quoted\n'
                'USENET_HOST="news.fixture.invalid" # primary\n',
                encoding="utf-8",
                newline="\n",
            )
            idx_env = tmp_dir / "idx.env"
            idx_env.write_text("USENET_EXTRA_SERVERS_B64=Zml4dHVyZQ==\n", encoding="utf-8", newline="\n")

            bin_dir = tmp_dir / "bin"
            bin_dir.mkdir()
            docker_calls = tmp_dir / "docker.calls"
            docker_mock = bin_dir / "docker"
            docker_mock.write_text(
                '#!/usr/bin/env bash\n'
                'echo "$*" >> "$MOCK_DOCKER_LOG"\n'
                'if [[ "$1" == "inspect" ]]; then\n'
                '  echo "exited"\n'
                '  exit 0\n'
                'fi\n'
                'if [[ "$1" == "compose" ]]; then\n'
                '  shift\n'
                '  while [[ "$#" -gt 0 ]]; do\n'
                '    case "$1" in\n'
                '      -f) shift 2 ;;\n'
                '      config) echo "stack-bootstrap"; exit 0 ;;\n'
                '      ps)\n'
                '        if [[ "$*" == *"--all"* && "${MOCK_PS_EMPTY:-0}" != "1" ]]; then\n'
                '          echo "cid123"\n'
                '        fi\n'
                '        exit 0 ;;\n'
                '      run)\n'
                '        for a in "$@"; do\n'
                '          [[ "$a" == "--env-file" ]] && exit 64\n'
                '        done\n'
                '        exit 0 ;;\n'
                '      *) shift ;;\n'
                '    esac\n'
                '  done\n'
                'fi\n'
                'exit 0\n',
                encoding="utf-8",
                newline="\n",
            )
            if os.name != "nt":
                docker_mock.chmod(0o755)

            for ps_empty, label in (("0", "exited-container"), ("1", "missing-container")):
                with self.subTest(case=label):
                    docker_calls.unlink(missing_ok=True)
                    res = self._run_bash(
                        f'export PATH="$PWD/bin:$PATH"\n'
                        f'export MOCK_DOCKER_LOG="$PWD/docker.calls"\n'
                        f'export MOCK_PS_EMPTY={ps_empty}\n'
                        f'source ./loader.sh\n'
                        f'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                        f'AIO_DIR="$PWD/aio"\n'
                        f'lxc_apply_aio_indexers_file "$PWD/aio/compose.yml" "$PWD/idx.env"\n',
                        cwd=tmp_dir,
                    )
                    self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
                    self.assertIn("AIO_INDEXERS_APPLY_RESULT=ok", res.stdout)
                    calls = docker_calls.read_text(encoding="utf-8")
                    self.assertIn("ps --all -q stack-bootstrap", calls)
                    self.assertIn("--env-from-file", calls)
                    self.assertNotIn("--env-file", calls)

    def test_lxc_aio_up_applies_domain_and_profiles_after_env_init(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            aio_dir = tmp_dir / "aio"
            aio_dir.mkdir()
            (aio_dir / "compose.yml").write_text("services: {}\n", encoding="utf-8")
            (aio_dir / "compose.setup.yml").write_text("services: {}\n", encoding="utf-8")
            (aio_dir / ".env.example").write_text(
                "AIO_ANIME_REPLICAS=0\n"
                "AIO_TUNNEL_REPLICAS=0\n"
                "ENABLE_ANIME_SOURCES=false\n"
                "BASE_URL=https://aio.yourdomain.com\n"
                "AIOMETADATA_HOST=https://aiometa.yourdomain.com\n"
                "ADDON_PASSWORD=\n",
                encoding="utf-8",
                newline="\n",
            )

            bin_dir = tmp_dir / "bin"
            bin_dir.mkdir()
            docker_mock = bin_dir / "docker"
            docker_mock.write_text(
                '#!/usr/bin/env bash\n'
                'if [[ "$1" == "compose" && "$*" == *"env-init"* ]]; then\n'
                '  cp .env.example .env\n'
                '  exit 0\n'
                'fi\n'
                'exit 0\n',
                encoding="utf-8",
                newline="\n",
            )
            if os.name != "nt":
                docker_mock.chmod(0o755)

            res = self._run_bash(
                'export PATH="$PWD/bin:$PATH"\n'
                'source ./loader.sh\n'
                'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                'AIO_DIR="$PWD/aio"\n'
                'AIO_UP=1\n'
                'DRY_RUN=0\n'
                'AIO_DOMAIN="stream.fixture.invalid"\n'
                'AIO_ANIME="1"\n'
                'lxc_aio_up\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            env_text = (aio_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("AIO_ANIME_REPLICAS=1\n", env_text)
            self.assertIn("ENABLE_ANIME_SOURCES=true\n", env_text)
            self.assertIn("BASE_URL=https://stream.fixture.invalid\n", env_text)
            self.assertIn("AIOMETADATA_HOST=https://aiometa.fixture.invalid\n", env_text)

            # Deprecated --aio-profiles='scrapers' keeps anime off; explicit --aio-env-file overrides domain.
            (aio_dir / ".env").unlink()
            override_b64 = base64.b64encode(b"BASE_URL=https://override.fixture.invalid\n").decode()
            res2 = self._run_bash(
                f'export PATH="$PWD/bin:$PATH"\n'
                f'source ./loader.sh\n'
                f'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                f'AIO_DIR="$PWD/aio"\n'
                f'AIO_UP=1\n'
                f'DRY_RUN=0\n'
                f'AIO_DOMAIN="stream.fixture.invalid"\n'
                f'AIO_ANIME="0"\n'
                f'AIO_PROFILES="scrapers"\n'
                f'AIO_ENV_FILE_B64="{override_b64}"\n'
                f'lxc_aio_up\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
            env_text2 = (aio_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("AIO_ANIME_REPLICAS=0\n", env_text2)
            self.assertIn("ENABLE_ANIME_SOURCES=false\n", env_text2)
            self.assertIn("BASE_URL=https://override.fixture.invalid\n", env_text2)
            self.assertIn("AIOMETADATA_HOST=https://aiometa.fixture.invalid\n", env_text2)

    def test_lxc_aio_anime_flag_and_deprecated_aio_profiles_warning(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        res = self._run_bash(
            'source <(sed \'s/^main "\\$@"/:/\' scripts/proxmox-lxc.sh)\n'
            'AIO_ANIME="yes"; AIO_PROFILES=""; validate_aio_profiles\n'
            'printf "YES=%s\\n" "$AIO_ANIME"\n'
            'AIO_ANIME="no"; AIO_PROFILES=""; validate_aio_profiles\n'
            'printf "NO=%s\\n" "$AIO_ANIME"\n'
            'AIO_ANIME="0"; AIO_PROFILES="scrapers,anime-db"; validate_aio_profiles\n'
            'printf "LEGACY_ANIME=%s\\n" "$AIO_ANIME"\n'
            'AIO_ANIME="0"; AIO_PROFILES="scrapers"; validate_aio_profiles\n'
            'printf "LEGACY_SCRAPERS=%s\\n" "$AIO_ANIME"\n',
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("YES=1", res.stdout)
        self.assertIn("NO=0", res.stdout)
        self.assertIn("LEGACY_ANIME=1", res.stdout)
        self.assertIn("LEGACY_SCRAPERS=0", res.stdout)
        self.assertIn("--aio-profiles is deprecated", res.stderr)

    def test_lxc_aio_up_applies_aio_env_file_via_stack_bootstrap_without_clobbering_secrets(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            aio_dir = tmp_dir / "aio"
            aio_dir.mkdir()
            (aio_dir / "compose.yml").write_text("services: {}\n", encoding="utf-8")
            (aio_dir / ".env").write_text(
                "SECRET_KEY=saved_secret_should_stay\n"
                "ADDON_PASSWORD=saved_pw\n",
                encoding="utf-8",
                newline="\n",
            )
            bin_dir = tmp_dir / "bin"
            bin_dir.mkdir()
            docker_calls = tmp_dir / "docker.calls"
            captured_bootstrap_env = tmp_dir / "captured_bootstrap.env"
            docker_mock = bin_dir / "docker"
            docker_mock.write_text(
                '#!/usr/bin/env bash\n'
                'echo "$*" >> "$MOCK_DOCKER_LOG"\n'
                'if [[ "$1" == "compose" ]]; then\n'
                '  shift\n'
                '  while [[ "$#" -gt 0 ]]; do\n'
                '    case "$1" in\n'
                '      -f) shift 2 ;;\n'
                '      config) echo "stack-bootstrap"; exit 0 ;;\n'
                '      ps) exit 0 ;;\n'
                '      up) exit 0 ;;\n'
                '      run)\n'
                '        while [[ "$#" -gt 0 ]]; do\n'
                '          if [[ "$1" == "--env-from-file" ]]; then\n'
                '            cp "$2" "$CAPTURED_BOOTSTRAP_ENV"\n'
                '            shift 2\n'
                '          else\n'
                '            shift\n'
                '          fi\n'
                '        done\n'
                '        exit 0 ;;\n'
                '      *) shift ;;\n'
                '    esac\n'
                '  done\n'
                'fi\n'
                'exit 0\n',
                encoding="utf-8",
                newline="\n",
            )
            if os.name != "nt":
                docker_mock.chmod(0o755)
            env_b64 = base64.b64encode(
                b"SECRET_KEY=attacker_or_new\nREALDEBRID_API_KEY=rd-fixture\nSUBDL_API_KEY=subdl-fixture\n"
            ).decode()
            res = self._run_bash(
                f'export PATH="$PWD/bin:$PATH"\n'
                f'export MOCK_DOCKER_LOG="$PWD/docker.calls"\n'
                f'export CAPTURED_BOOTSTRAP_ENV="$PWD/captured_bootstrap.env"\n'
                f'source ./loader.sh\n'
                f'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                f'AIO_DIR="$PWD/aio"\n'
                f'AIO_UP=1\n'
                f'DRY_RUN=0\n'
                f'AIO_ENV_FILE_B64="{env_b64}"\n'
                f'lxc_aio_up\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            calls = docker_calls.read_text(encoding="utf-8")
            self.assertIn("--env-from-file", calls)
            self.assertIn("stack-bootstrap", calls)
            captured = captured_bootstrap_env.read_text(encoding="utf-8")
            self.assertIn("REALDEBRID_API_KEY=rd-fixture\n", captured)
            self.assertIn("SUBDL_API_KEY=subdl-fixture\n", captured)
            self.assertNotIn("SECRET_KEY=", captured)
            env_text = (aio_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("SECRET_KEY=saved_secret_should_stay\n", env_text)
            self.assertIn("REALDEBRID_API_KEY=rd-fixture\n", env_text)

    def test_systemd_unit_paths_are_unquoted_and_port_portal_used(self):
        self.assertIn("ConditionPathExists=${AIO_DIR}/tools/watchdog.py\n", self.script_text)
        self.assertIn("WorkingDirectory=${AIO_DIR}\n", self.script_text)
        self.assertIn("ConditionPathExists=${AIO_DIR}/.env\n", self.script_text)
        self.assertNotIn('ConditionPathExists="${AIO_DIR}', self.script_text)
        self.assertNotIn('WorkingDirectory="${AIO_DIR}"', self.script_text)
        self.assertIn("PORT_PORTAL=8088\n", self.script_text)
        self.assertNotIn("PORTAL_PORT", self.script_text)

    def test_temp_files_use_lxc_mktemp_and_cleanup_tracks_host_temps(self):
        for fn in (
            "lxc_decode_aio_env_file",
            "lxc_decode_aio_indexers_file",
            "lxc_merge_aio_env_file",
            "lxc_apply_aio_indexers_file",
            "lxc_aio_up",
        ):
            match = re.search(rf"^{fn}\(\)\s*\{{.*?\n\}}", self.script_text, re.MULTILINE | re.DOTALL)
            self.assertIsNotNone(match, fn)
            self.assertNotIn("$(mktemp", match.group(0), fn)

        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            env_b64 = base64.b64encode(b"FOO=bar\n").decode()
            idx_b64 = base64.b64encode(b"USENET_EXTRA_SERVERS_B64=Zml4dHVyZQ==\n").decode()
            res = self._run_bash(
                f'source ./loader.sh\n'
                f'host_mktemp htmp "$PWD/host-tmp.XXXXXX"\n'
                f'[[ -f "$htmp" ]]\n'
                f'cleanup\n'
                f'[[ ! -e "$htmp" ]]\n'
                f'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                f'AIO_ENV_FILE_B64="{env_b64}"\n'
                f'AIO_INDEXERS_B64="{idx_b64}"\n'
                f'lxc_decode_aio_env_file env_f\n'
                f'lxc_decode_aio_indexers_file idx_f\n'
                f'[[ -f "$env_f" && -f "$idx_f" ]]\n'
                f'[[ " ${{TMP_LXC_FILES[*]}} " == *" $env_f "* ]]\n'
                f'[[ " ${{TMP_LXC_FILES[*]}} " == *" $idx_f "* ]]\n'
                f'lxc_cleanup\n'
                f'[[ ! -e "$env_f" && ! -e "$idx_f" ]]\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

    def test_aio_disk_watch_escapes_json_and_validates_https_webhook(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            watch_script = tmp_dir / "aio-disk-watch.sh"
            aio_dir = tmp_dir / "aio"
            aio_dir.mkdir()
            bin_dir = tmp_dir / "bin"
            bin_dir.mkdir()
            curl_log = tmp_dir / "curl.args"
            payload_log = tmp_dir / "curl.payload"

            (bin_dir / "hostname").write_text(
                '#!/usr/bin/env bash\nprintf \'host"with\\quotes\\n\'\n',
                encoding="utf-8", newline="\n",
            )
            (bin_dir / "df").write_text(
                '#!/usr/bin/env bash\nprintf "Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/sda1 100 96 4 96%% /\\n"\n',
                encoding="utf-8", newline="\n",
            )
            (bin_dir / "curl").write_text(
                '#!/usr/bin/env bash\n'
                'printf "%s\\n" "$@" > "$TEST_CURL_ARGS"\n'
                'while [[ "$#" -gt 0 ]]; do\n'
                '  if [[ "$1" == "-d" ]]; then printf "%s" "$2" > "$TEST_CURL_PAYLOAD"; fi\n'
                '  shift\n'
                'done\n',
                encoding="utf-8", newline="\n",
            )
            if os.name != "nt":
                for tool in ("hostname", "df", "curl"):
                    (bin_dir / tool).chmod(0o755)

            gen = self._run_bash(
                f'source ./loader.sh\n'
                f'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                f'lxc_write_file() {{\n'
                f'  local target="$1"\n'
                f'  if [[ "$target" == "/usr/local/bin/aio-disk-watch.sh" ]]; then\n'
                f'    cat > "$PWD/aio-disk-watch.sh"\n'
                f'  else\n'
                f'    cat >/dev/null\n'
                f'  fi\n'
                f'}}\n'
                f'DRY_RUN=1\n'
                f'AIO_DIR="$PWD/aio"\n'
                f'lxc_install_aio_disk_watch\n',
                cwd=tmp_dir,
            )
            self.assertEqual(gen.returncode, 0, gen.stderr + gen.stdout)
            self.assertTrue(watch_script.is_file())

            # Non-HTTPS webhook must be ignored without invoking curl.
            res_http = self._run_bash(
                f'export PATH="$PWD/bin:$PATH"\n'
                f'export TEST_CURL_ARGS="$PWD/curl.args"\n'
                f'export TEST_CURL_PAYLOAD="$PWD/curl.payload"\n'
                f'DISCORD_WEBHOOK_URL="http://insecure.example/hook" bash ./aio-disk-watch.sh\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res_http.returncode, 0, res_http.stderr)
            self.assertFalse(curl_log.exists())

            # HTTPS webhook passes --proto =https and --, and sends valid escaped JSON.
            res_https = self._run_bash(
                f'export PATH="$PWD/bin:$PATH"\n'
                f'export TEST_CURL_ARGS="$PWD/curl.args"\n'
                f'export TEST_CURL_PAYLOAD="$PWD/curl.payload"\n'
                f'DISCORD_WEBHOOK_URL="https://discord.example/api/webhooks/123" bash ./aio-disk-watch.sh\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res_https.returncode, 0, res_https.stderr)
            args = curl_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("--proto", args)
            self.assertIn("=https", args)
            self.assertIn("--", args)
            self.assertEqual(args[-2:], ["--", "https://discord.example/api/webhooks/123"])
            parsed = json.loads(payload_log.read_text(encoding="utf-8"))
            self.assertIn('host"with\\quotes', parsed["embeds"][0]["title"])
            self.assertIn('host"with\\quotes', parsed["embeds"][0]["description"])

    def test_wizard_run_editor_supports_multiword_editor(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            bin_dir = tmp_dir / "bin"
            bin_dir.mkdir()
            ed_log = tmp_dir / "editor.args"
            ed_script = bin_dir / "mock-ed"
            ed_script.write_text(
                '#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "$MOCK_ED_LOG"\n',
                encoding="utf-8", newline="\n",
            )
            if os.name != "nt":
                ed_script.chmod(0o755)
            target = tmp_dir / "keys.env"
            target.write_text("BASE_URL=\n", encoding="utf-8", newline="\n")
            res = self._run_bash(
                f'export PATH="$PWD/bin:$PATH"\n'
                f'export MOCK_ED_LOG="$PWD/editor.args"\n'
                f'source ./loader.sh\n'
                f'has_controlling_tty() {{ return 1; }}\n'
                f'EDITOR="mock-ed --wait --new-window" wizard_run_editor "$PWD/keys.env"\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            args = ed_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(args[:2], ["--wait", "--new-window"])
            self.assertTrue(args[2].endswith("keys.env"))

    def test_verify_checksum_rejects_non_64_hex_checksum(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            bad_sums = tmp_dir / "bad.sha256"
            bad_sums.write_text("not-a-valid-sha256  proxmox-lxc.sh\n", encoding="utf-8", newline="\n")
            res = self._run_bash(
                f'bash "{self.script_path.as_posix()}" --verify-checksum '
                f'"{self.script_path.as_posix()}" "{bad_sums.as_posix()}"',
                cwd=tmp_dir,
            )
            self.assertNotEqual(res.returncode, 0)

    def test_workflows_hardened_permissions_env_and_paths(self):
        aio_wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build-all-in-one.yml").read_text(encoding="utf-8"))
        mgr_wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build-manager-images.yml").read_text(encoding="utf-8"))
        # PyYAML parses top-level YAML `on:` as boolean True.
        aio_on = aio_wf.get("on", aio_wf.get(True))
        self.assertIn("scripts/**", aio_on["push"]["paths"])
        self.assertEqual(aio_wf["permissions"], {"contents": "read"})
        self.assertEqual(mgr_wf["permissions"], {"contents": "read"})
        self.assertFalse(aio_wf["concurrency"]["cancel-in-progress"])
        self.assertFalse(mgr_wf["concurrency"]["cancel-in-progress"])

        self.assertEqual(aio_wf["jobs"]["build-and-push"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(aio_wf["jobs"]["retag-release"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertNotIn("permissions", mgr_wf["jobs"]["verify"])
        self.assertEqual(mgr_wf["jobs"]["release-bundle"]["permissions"], {"contents": "read", "packages": "read"})
        self.assertEqual(mgr_wf["jobs"]["publish"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(mgr_wf["jobs"]["retag-release"]["permissions"], {"contents": "read", "packages": "write"})

        build_steps = aio_wf["jobs"]["build-and-push"]["steps"]
        test_idx = next(i for i, s in enumerate(build_steps) if "check_appliance.py" in s.get("run", ""))
        login_idx = next(i for i, s in enumerate(build_steps) if s.get("uses", "").startswith("docker/login-action"))
        push_idx = next(i for i, s in enumerate(build_steps) if "docker push" in s.get("run", ""))
        self.assertLess(test_idx, login_idx)
        self.assertLess(login_idx, push_idx)

        for label, wf in (("build-all-in-one.yml", aio_wf), ("build-manager-images.yml", mgr_wf)):
            for job_name, job in wf["jobs"].items():
                for step in job["steps"]:
                    run_cmd_text = step.get("run", "")
                    self.assertNotIn("${{ github.event.release.tag_name }}", run_cmd_text, f"{label}:{job_name}")
                    self.assertNotIn("${{ github.repository_owner }}", run_cmd_text, f"{label}:{job_name}")

    def test_proxmox_lxc_cheat_sheet_and_stale_profile_strings(self):
        text = self.script_path.read_text(encoding="utf-8")
        self.assertIn(
            'SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init',
            text,
        )
        cheat_line = next(line for line in text.splitlines() if "1. pct exec %s -- bash -lc" in line)
        self.assertNotIn("\\$(id -u)", cheat_line)
        self.assertNotIn("\\$(id -g)", cheat_line)
        self.assertNotIn("AIOStreams core profile", text)
        self.assertNotIn("with the anime profile", text)
        self.assertIn("docker compose -f \"$compose_file\" up -d --remove-orphans", text)

    def test_proxmox_lxc_migrate_legacy_aio_env_handles_export_empty_and_cf_token(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            env1 = tmp_dir / "case1.env"
            env1.write_text(
                "export COMPOSE_PROFILES=core,anime\n"
                "export AIO_ANIME_REPLICAS=\n"
                "AIO_TUNNEL_REPLICAS=\n",
                encoding="utf-8", newline="\n",
            )
            env2 = tmp_dir / "case2.env"
            env2.write_text(
                "CLOUDFLARE_TUNNEL_TOKEN=test-token-123\n",
                encoding="utf-8", newline="\n",
            )
            res = self._run_bash(
                'source ./loader.sh\n'
                'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                'lxc_migrate_legacy_aio_env "$PWD/case1.env"\n'
                'lxc_migrate_legacy_aio_env "$PWD/case2.env"\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            c1 = env1.read_text(encoding="utf-8")
            self.assertNotIn("COMPOSE_PROFILES=", c1)
            self.assertIn("AIO_ANIME_REPLICAS=1", c1)
            self.assertIn("ENABLE_ANIME_SOURCES=true", c1)
            self.assertIn("AIO_TUNNEL_REPLICAS=0", c1)
            c2 = env2.read_text(encoding="utf-8")
            self.assertIn("AIO_TUNNEL_REPLICAS=1", c2)

    def test_proxmox_lxc_aio_profiles_validation_and_tunnel_preservation(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            bad = self._run_bash(
                f'bash "{self.script_path.as_posix()}" --aio-profiles "" --dry-run',
                cwd=tmp_dir,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("--aio-profiles cannot be empty", bad.stderr + bad.stdout)

            res = self._run_bash(
                'source ./loader.sh\n'
                'eval "$(emit_lxc_payload | sed \'s/^lxc_payload_main "\\$@"/:/\')"\n'
                'AIO_PROFILES="core,tunnel"\n'
                'AIO_ANIME="0"\n'
                'AIO_DOMAIN="aio.example.com"\n'
                'lxc_detect_primary_ip() { echo 127.0.0.1; }\n'
                'if lxc_resolve_aio_urls base meta; then exit 1; fi\n'
                'lxc_detect_primary_ip() { echo 192.0.2.17; }\n'
                'lxc_render_aio_env "REPLACE_WITH_64_HEX_CHARS"\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("AIO_TUNNEL_REPLICAS=1", res.stdout)
            self.assertIn("BASE_URL=http://192.0.2.17:3001", res.stdout)

    def test_proxmox_lxc_load_existing_ct_reprovision_defaults_anime_precedence(self):
        if not self.bash:
            self.skipTest("No working bash executable available")
        with tempfile.TemporaryDirectory() as directory:
            tmp_dir = Path(directory)
            loader = tmp_dir / "loader.sh"
            loader.write_text(self._source_outer_and_payload_script(), encoding="utf-8", newline="\n")
            res = self._run_bash(
                'source ./loader.sh\n'
                'pct() {\n'
                '  case "$1" in\n'
                '    status) echo "status: running" ;;\n'
                '    config) echo "hostname: aio-ct" ;;\n'
                '    exec)\n'
                '      printf "COMPOSE_PROFILES=\\"core, ANIME\\"\\n"\n'
                '      printf "AIO_ANIME_REPLICAS=0\\n"\n'
                '      ;;\n'
                '  esac\n'
                '}\n'
                'AIO_ANIME="1"\n'
                'load_existing_ct_reprovision_defaults 100\n'
                'echo "RESET=$AIO_ANIME"\n'
                'pct() {\n'
                '  case "$1" in\n'
                '    status) echo "status: running" ;;\n'
                '    config) echo "hostname: aio-ct" ;;\n'
                '    exec) printf "AIO_ANIME_REPLICAS=yes\\n" ;;\n'
                '  esac\n'
                '}\n'
                'AIO_ANIME="0"\n'
                'load_existing_ct_reprovision_defaults 100\n'
                'echo "YES=$AIO_ANIME"\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("RESET=0", res.stdout)
            self.assertIn("YES=1", res.stdout)

    def test_setup_scripts_python_315_ps1_exit_checks_and_sh_legacy_start(self):
        sh_text = (ROOT / "setup.sh").read_text(encoding="utf-8")
        ps1_text = (ROOT / "setup.ps1").read_text(encoding="utf-8")
        self.assertIn("python:3.15-alpine", sh_text)
        self.assertIn("python:3.15-alpine", ps1_text)
        self.assertNotIn("python:3.11-slim", sh_text)
        self.assertNotIn("python:3.11-slim", ps1_text)
        self.assertIn('local legacy_arg="$*"', sh_text)
        self.assertIn('start)       shift; start_stack "$@" ;;', sh_text)
        for fn in ("Show-StackStatus", "Invoke-Watchdog", "Invoke-PruneBackups", "Show-StackResources"):
            m = re.search(rf"function {fn} \{{.*?\n\}}", ps1_text, re.DOTALL)
            self.assertIsNotNone(m, fn)
            self.assertIn("$LASTEXITCODE -ne 0", m.group(0), fn)
        self.assertRegex(ps1_text, r"(?s)elseif \(\$Doctor -or \$Repair\).*?\$LASTEXITCODE -ne 0")

    def test_ci_and_pre_push_gate_parity(self):
        wf_text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        gate_text = (ROOT / "scripts" / "pre_push_check.py").read_text(encoding="utf-8")
        self.assertIn("tests.check_service_lists", wf_text)
        self.assertIn("scripts/audit_portal.py", wf_text)
        self.assertIn("AIO_ANIME_REPLICAS=1 AIO_TUNNEL_REPLICAS=1 docker compose --env-file .env.example -f compose.manager.yml config --quiet", wf_text)
        self.assertIn("scripts/audit_portal.py", gate_text)
        self.assertIn("tests/check_update_scripts.py", gate_text)
        self.assertIn("bash -n setup.sh", gate_text)


if __name__ == "__main__":
    unittest.main()
