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
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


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
    ("SubSense Subtitles", "http://localhost:3100"),
    ("Anime Kitsu", "http://localhost:7005"),
    ("Prowlarr Indexers", "http://localhost:9696"),
    ("Zilean Hash Cache", "http://localhost:8181"),
    ("StremThru Proxy UI", "http://localhost:8080"),
]


def extract_portal_urls(script_text: str) -> list[tuple[str, str]]:
    """Return the ordered (label, url) pairs from the portal URL bullets."""
    return PORTAL_URL_RE.findall(script_text)


class ScriptParityTests(unittest.TestCase):
    def setUp(self):
        self.sh_text = (ROOT / "setup.sh").read_text(encoding="utf-8")
        self.ps1_text = (ROOT / "setup.ps1").read_text(encoding="utf-8")

    def test_each_script_lists_nine_portal_urls(self):
        for label, text in (("setup.sh", self.sh_text), ("setup.ps1", self.ps1_text)):
            with self.subTest(script=label):
                self.assertEqual(len(extract_portal_urls(text)), 9, label)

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
                "COMPOSE_PROFILES=core\n"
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
                'AIO_PROFILES="core,anime"\n'
                'lxc_aio_up\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            env_text = (aio_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("COMPOSE_PROFILES=core,anime\n", env_text)
            self.assertIn("BASE_URL=https://stream.fixture.invalid\n", env_text)
            self.assertIn("AIOMETADATA_HOST=https://aiometa.fixture.invalid\n", env_text)

            # Explicit --aio-env-file overrides the provisioned domain/profile defaults.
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
                f'AIO_PROFILES="scrapers"\n'
                f'AIO_ENV_FILE_B64="{override_b64}"\n'
                f'lxc_aio_up\n',
                cwd=tmp_dir,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
            env_text2 = (aio_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("COMPOSE_PROFILES=scrapers\n", env_text2)
            self.assertIn("BASE_URL=https://override.fixture.invalid\n", env_text2)
            self.assertIn("AIOMETADATA_HOST=https://aiometa.fixture.invalid\n", env_text2)


if __name__ == "__main__":
    unittest.main()
