"""Isolated guided installer tests; never provisions a container or calls providers."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
import sys

from test_script_parity import _find_working_bash


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.env_secrets import parse_env_text


class GuidedLxcKeysTests(unittest.TestCase):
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

    def test_imported_keys_skip_interactive_entry_without_printing_values(self):
        secret = "fixture-only-import-value"
        result, files = self.run_fixture(
            'AIO_ENV_FILE=./import.env\n'
            'wizard_mark_given aio-env-file\n'
            'wizard_choice() { echo unexpected-choice >&2; return 90; }\n'
            'prompt_val() { echo unexpected-prompt >&2; return 91; }\n'
            'wizard_keys_file_step\n'
            '[[ "$AIO_ENV_FILE" == ./import.env ]]\n',
            {"import.env": f"PREMIUMIZE_API_KEY={secret}\n"},
            # One read: "Add more credentials to this file now?" — "n"
            # keeps the imported file as-is.
            answers=["n"],
        )
        self.assert_ok(result)
        self.assertEqual(files["import.env"], f"PREMIUMIZE_API_KEY={secret}\n")
        self.assertIn("PREMIUMIZE_API_KEY", result.stdout + result.stderr)
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_noninteractive_wizard_does_not_read_credentials(self):
        result, files = self.run_fixture(
            'NON_INTERACTIVE=1\n'
            'wizard_keys_file_step() { echo unexpected-keys >&2; return 92; }\n'
            'wizard_indexers_file_step() { echo unexpected-indexers >&2; return 93; }\n'
            'run_interactive_wizard\n',
        )
        self.assert_ok(result)
        self.assertEqual(files, {})
        self.assertNotIn("unexpected", result.stdout + result.stderr)

    def test_guided_provider_and_nntp_values_roundtrip_with_defaults(self):
        key = "fixture-$literal # api=value %"
        password = "fixture-password $literal # with spaces"
        answers = [
            "y", "", key, "", "", "", "", "",  # Seven debrid providers
            "y", "fixture-tmdb", "", "", "", "",  # Five metadata keys
            "n", "n", "n", "n",  # Subtitles, Trakt, Gemini, Easynews
            "y", "news.fixture.invalid", "fixture-user", password,
            "", "", "",  # Default port, TLS, connections
            "n",  # First NZB indexer (added after the Usenet block)
        ]
        result, files = self.run_fixture("wizard_build_keys_file ./keys.env\n", answers=answers)
        self.assert_ok(result)
        values = parse_env_text(files["keys.env"].splitlines())
        self.assertEqual(values, {
            "PREMIUMIZE_API_KEY": key, "TMDB_API_KEY": "fixture-tmdb",
            "USENET_HOST": "news.fixture.invalid", "USENET_USER": "fixture-user",
            "USENET_PASS": password, "USENET_ENABLED": "true", "USENET_PORT": "563",
            "USENET_SSL": "true", "USENET_CONNECTIONS": "10",
        })
        for secret in (key, password, "fixture-user", "fixture-tmdb"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        # Compose preserves dollars inside single-quoted literals; raw interpolation
        # or shell evaluation would alter the fixture values.
        self.assertIn(f"PREMIUMIZE_API_KEY='{key}'", files["keys.env"])

    def test_skipping_all_groups_creates_no_file(self):
        result, files = self.run_fixture(
            'if wizard_build_keys_file ./keys.env; then exit 90; fi\n',
            answers=[""] * 8,  # Five groups + Easynews + Usenet + NZB indexer
        )
        self.assert_ok(result)
        self.assertNotIn("keys.env", files)

    def test_incomplete_easynews_pair_does_not_leave_username(self):
        result, files = self.run_fixture(
            'if wizard_build_keys_file ./keys.env; then exit 90; fi\n',
            answers=["n"] * 5 + ["y", "fixture-user", "", "n", "n"],
        )
        self.assert_ok(result)
        self.assertNotIn("keys.env", files)
        self.assertNotIn("fixture-user", result.stdout + result.stderr)

    def test_unsupported_credential_is_reprompted_without_logging_value(self):
        bad = "fixture-apostrophe'credential"
        result, files = self.run_fixture(
            "wizard_build_keys_file ./keys.env\n",
            answers=["y", bad, "fixture-replacement"] + [""] * 6 + ["n"] * 7,
        )
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "REALDEBRID_API_KEY": "fixture-replacement",
        })
        self.assertNotIn(bad, result.stdout + result.stderr)
        self.assertNotIn("fixture-replacement", result.stdout + result.stderr)

    def test_private_writer_never_overwrites_existing_credentials(self):
        result, files = self.run_fixture(
            'if printf "%s\\n" replacement | wizard_write_private_file ./keys.env; then exit 90; fi\n',
            {"keys.env": "fixture-original\n"},
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"], "fixture-original\n")

    @unittest.skipIf(os.name == "nt", "Requires POSIX permission and symlink semantics")
    def test_private_writer_creates_0600_and_refuses_symlinks(self):
        result, files = self.run_fixture(
            'umask 022\n'
            'printf "%s\\n" fixture-value | wizard_write_private_file ./private.env\n'
            '[[ "$(stat -c %a ./private.env)" == 600 ]]\n'
            'ln -s ./target.env ./link.env\n'
            'if printf "%s\\n" replacement | wizard_write_private_file ./link.env; then exit 90; fi\n',
            {"target.env": "fixture-original\n"},
        )
        self.assert_ok(result)
        self.assertEqual(files["target.env"], "fixture-original\n")

    def test_existing_ct_prompts_to_update_and_imports_keys_and_indexers(self):
        result, _ = self.run_fixture(
            'pct() {\n'
            '  case "${1:-}" in\n'
            '    list) printf "VMID       Status     Lock         Name\\n106        running                 media-lxc\\n" ;;\n'
            '    config) printf "hostname: media-lxc\\ntags: media;docker;docktun\\nnet0: name=eth0,ip=dhcp\\n" ;;\n'
            '    status) echo "status: running" ;;\n'
            '    exec) echo "" ;;\n'
            '  esac\n'
            '}\n'
            'has_controlling_tty() { return 0; }\n'
            'check_ctid_exists_cluster() { [[ "$1" == "106" ]]; }\n'
            'PROXMOX_LXC_SKIP_SELF_UPDATE_CHECK=1\n'
            'CTID=107; DRY_RUN=0\n'
            'wizard_keys_file_step() { AIO_ENV_FILE=./import.env; return 0; }\n'
            'wizard_indexers_file_step() { AIO_INDEXERS_FILE=./import.json; return 0; }\n'
            'run_interactive_wizard\n'
            '[[ "$PROVISION_ONLY" == "1" ]]\n'
            '[[ "$CTID" == "106" ]]\n'
            '[[ "$WIZARD_RAN" == "1" ]]\n'
            '[[ "$AIO_ENV_FILE" == "./import.env" ]]\n'
            '[[ "$AIO_INDEXERS_FILE" == "./import.json" ]]\n',
            {"import.env": "REALDEBRID_API_KEY=fixture-only\n", "import.json": "{}\n"},
            answers=["1"],
        )
        self.assert_ok(result)
        self.assertIn("Detected existing AIOStreams/DockTun LXC", result.stdout + result.stderr)

    def test_interactive_provision_only_runs_keys_and_indexers_prompts(self):
        result, _ = self.run_fixture(
            'has_controlling_tty() { return 0; }\n'
            'DRY_RUN=1; PROVISION_ONLY=1; CTID=106; HOSTNAME=media-lxc\n'
            'wizard_keys_file_step() { AIO_ENV_FILE=./import.env; echo "KEYS_STEP_RAN"; return 0; }\n'
            'wizard_indexers_file_step() { AIO_INDEXERS_FILE=./import.json; echo "INDEXERS_STEP_RAN"; return 0; }\n'
            'run_interactive_wizard\n'
            '[[ "$WIZARD_RAN" == "1" ]]\n'
            '[[ "$AIO_ENV_FILE" == "./import.env" ]]\n'
            '[[ "$AIO_INDEXERS_FILE" == "./import.json" ]]\n',
        )
        self.assert_ok(result)
        self.assertIn("KEYS_STEP_RAN", result.stdout + result.stderr)
        self.assertIn("INDEXERS_STEP_RAN", result.stdout + result.stderr)


    def test_nzb_indexer_pair_is_saved(self):
        answers = ["n"] * 7 + ["y", "https://indexer.fixture.invalid", "fixture-nzb-key"]
        result, files = self.run_fixture("wizard_build_keys_file ./keys.env\n", answers=answers)
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "NZB_INDEXER_URL": "https://indexer.fixture.invalid",
            "NZB_INDEXER_API_KEY": "fixture-nzb-key",
        })
        self.assertNotIn("fixture-nzb-key", result.stdout + result.stderr)

    def test_nzb_indexer_invalid_url_is_skipped(self):
        answers = (["y", "fixture-key"] + [""] * 6 + ["n"] * 4
                   + ["n", "n", "y", "not-a-url"])
        result, files = self.run_fixture("wizard_build_keys_file ./keys.env\n", answers=answers)
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "REALDEBRID_API_KEY": "fixture-key",
        })
        self.assertIn("not a plausible", result.stdout + result.stderr)
        self.assertNotIn("fixture-key", result.stdout + result.stderr)

    def test_nzb_indexer_empty_url_skips_pair(self):
        answers = (["y", "fixture-key"] + [""] * 6 + ["n"] * 4
                   + ["n", "n", "y", ""])
        result, files = self.run_fixture(
            "wizard_build_keys_file ./keys.env\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=answers,
        )
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "REALDEBRID_API_KEY": "fixture-key",
        })

    def test_append_to_existing_file_skips_present_keys(self):
        original = ("# comment line\n"
                    "REALDEBRID_API_KEY='fixture-existing'\n"
                    "TMDB_API_KEY='fixture-tmdb'\n")
        answers = ["y", "fixture-new", "", "", "", "", "",
                   "y", "", "", "", "",
                   "n", "n", "n", "n", "n", "n"]
        mode_check = '[[ "$(stat -c %a ./keys.env)" == 600 ]]\n' if os.name != "nt" else ""
        result, files = self.run_fixture(
            "wizard_build_keys_file ./keys.env\n"
            + mode_check
            + "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            answers=answers,
        )
        self.assert_ok(result)
        # Original content preserved byte-for-byte, new key appended only.
        self.assertEqual(files["keys.env"],
                         original + "PREMIUMIZE_API_KEY='fixture-new'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)
        self.assertNotIn("fixture-tmdb", result.stdout + result.stderr)
        self.assertNotIn("fixture-new", result.stdout + result.stderr)

    def test_append_nothing_new_leaves_file_untouched(self):
        original = (
            "REALDEBRID_API_KEY='fixture-a'\n"
            "PREMIUMIZE_API_KEY='fixture-b'\n"
            "ALLDEBRID_API_KEY='fixture-c'\n"
            "TORBOX_API_KEY='fixture-d'\n"
            "DEBRIDLINK_API_KEY='fixture-e'\n"
            "OFFCLOUD_API_KEY='fixture-f'\n"
            "SEEDR_API_KEY='fixture-g'\n"
            "TMDB_API_KEY='fixture-h'\n"
            "TVDB_API_KEY='fixture-i'\n"
            "FANART_API_KEY='fixture-j'\n"
            "MDBLIST_API_KEY='fixture-k'\n"
            "RPDB_API_KEY='fixture-l'\n"
            "OPENSUBTITLES_API_KEY='fixture-m'\n"
            "SUBDL_API_KEY='fixture-n'\n"
            "SUBSOURCE_API_KEY='fixture-o'\n"
            "WYZIE_API_KEY='fixture-p'\n"
            "TRAKT_CLIENT_ID='fixture-q'\n"
            "TRAKT_CLIENT_SECRET='fixture-r'\n"
            "GEMINI_API_KEY='fixture-s'\n"
        )
        result, files = self.run_fixture(
            "if wizard_build_keys_file ./keys.env; then exit 90; fi\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            # Only Easynews, Usenet and NZB are asked: every group is
            # already complete, so no group prompt may consume a line.
            answers=["n", "n", "n"],
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"], original)

    @unittest.skipIf(os.name == "nt", "Requires POSIX permission and symlink semantics")
    def test_guided_entry_refuses_symlink(self):
        result, files = self.run_fixture(
            "ln -s ./target.env ./link.env\n"
            "if wizard_build_keys_file ./link.env; then exit 90; fi\n",
            {"target.env": "fixture-original\n"},
        )
        self.assert_ok(result)
        self.assertEqual(files["target.env"], "fixture-original\n")
        self.assertNotIn("fixture-original", result.stdout + result.stderr)

    def test_keys_file_step_offers_adding_to_existing_file(self):
        result, files = self.run_fixture(
            "AIO_ENV_FILE=./keys.env\n"
            "wizard_mark_given aio-env-file\n"
            "wizard_keys_file_step\n"
            "[[ \"$AIO_ENV_FILE\" == ./keys.env ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": "REALDEBRID_API_KEY='fixture-existing'\n"},
            answers=["n"],
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"], "REALDEBRID_API_KEY='fixture-existing'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)

    def test_keys_file_step_adds_to_existing_file(self):
        original = "REALDEBRID_API_KEY='fixture-existing'\n"
        answers = ["y", "y", "fixture-new", "", "", "", "", "",
                   "n", "n", "n", "n", "n", "n", "n"]
        result, files = self.run_fixture(
            "AIO_ENV_FILE=./keys.env\n"
            "wizard_mark_given aio-env-file\n"
            "wizard_keys_file_step\n"
            "[[ \"$AIO_ENV_FILE\" == ./keys.env ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            answers=answers,
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"],
                         original + "PREMIUMIZE_API_KEY='fixture-new'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)
        self.assertNotIn("fixture-new", result.stdout + result.stderr)


    def test_nzb_indexer_pair_is_saved(self):
        answers = ["n"] * 7 + ["y", "https://indexer.fixture.invalid", "fixture-nzb-key"]
        result, files = self.run_fixture("wizard_build_keys_file ./keys.env\n", answers=answers)
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "NZB_INDEXER_URL": "https://indexer.fixture.invalid",
            "NZB_INDEXER_API_KEY": "fixture-nzb-key",
        })
        self.assertNotIn("fixture-nzb-key", result.stdout + result.stderr)

    def test_nzb_indexer_invalid_url_is_skipped(self):
        answers = (["y", "fixture-key"] + [""] * 6 + ["n"] * 4
                   + ["n", "n", "y", "not-a-url"])
        result, files = self.run_fixture("wizard_build_keys_file ./keys.env\n", answers=answers)
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "REALDEBRID_API_KEY": "fixture-key",
        })
        self.assertIn("not a plausible", result.stdout + result.stderr)
        self.assertNotIn("fixture-key", result.stdout + result.stderr)

    def test_nzb_indexer_empty_url_skips_pair(self):
        answers = (["y", "fixture-key"] + [""] * 6 + ["n"] * 4
                   + ["n", "n", "y", ""])
        result, files = self.run_fixture(
            "wizard_build_keys_file ./keys.env\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            answers=answers,
        )
        self.assert_ok(result)
        self.assertEqual(parse_env_text(files["keys.env"].splitlines()), {
            "REALDEBRID_API_KEY": "fixture-key",
        })

    def test_append_to_existing_file_skips_present_keys(self):
        original = ("# comment line\n"
                    "REALDEBRID_API_KEY='fixture-existing'\n"
                    "TMDB_API_KEY='fixture-tmdb'\n")
        answers = ["y", "fixture-new", "", "", "", "", "",
                   "y", "", "", "", "",
                   "n", "n", "n", "n", "n", "n"]
        result, files = self.run_fixture(
            "wizard_build_keys_file ./keys.env\n"
            "[[ \"$(stat -c %a ./keys.env)\" == 600 ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            answers=answers,
        )
        self.assert_ok(result)
        # Original content preserved byte-for-byte, new key appended only.
        self.assertEqual(files["keys.env"],
                         original + "PREMIUMIZE_API_KEY='fixture-new'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)
        self.assertNotIn("fixture-tmdb", result.stdout + result.stderr)
        self.assertNotIn("fixture-new", result.stdout + result.stderr)

    def test_append_nothing_new_leaves_file_untouched(self):
        original = (
            "REALDEBRID_API_KEY='fixture-a'\n"
            "PREMIUMIZE_API_KEY='fixture-b'\n"
            "ALLDEBRID_API_KEY='fixture-c'\n"
            "TORBOX_API_KEY='fixture-d'\n"
            "DEBRIDLINK_API_KEY='fixture-e'\n"
            "OFFCLOUD_API_KEY='fixture-f'\n"
            "SEEDR_API_KEY='fixture-g'\n"
            "TMDB_API_KEY='fixture-h'\n"
            "TVDB_API_KEY='fixture-i'\n"
            "FANART_API_KEY='fixture-j'\n"
            "MDBLIST_API_KEY='fixture-k'\n"
            "RPDB_API_KEY='fixture-l'\n"
            "OPENSUBTITLES_API_KEY='fixture-m'\n"
            "SUBDL_API_KEY='fixture-n'\n"
            "SUBSOURCE_API_KEY='fixture-o'\n"
            "WYZIE_API_KEY='fixture-p'\n"
            "TRAKT_CLIENT_ID='fixture-q'\n"
            "TRAKT_CLIENT_SECRET='fixture-r'\n"
            "GEMINI_API_KEY='fixture-s'\n"
        )
        result, files = self.run_fixture(
            "if wizard_build_keys_file ./keys.env; then exit 90; fi\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            # Only Easynews, Usenet and NZB are asked: every group is
            # already complete, so no group prompt may consume a line.
            answers=["n", "n", "n"],
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"], original)

    def test_guided_entry_refuses_symlink(self):
        result, files = self.run_fixture(
            "ln -s ./target.env ./link.env\n"
            "if wizard_build_keys_file ./link.env; then exit 90; fi\n",
            {"target.env": "fixture-original\n"},
        )
        self.assert_ok(result)
        self.assertEqual(files["target.env"], "fixture-original\n")
        self.assertNotIn("fixture-original", result.stdout + result.stderr)

    def test_keys_file_step_offers_adding_to_existing_file(self):
        result, files = self.run_fixture(
            "AIO_ENV_FILE=./keys.env\n"
            "wizard_mark_given aio-env-file\n"
            "wizard_keys_file_step\n"
            "[[ \"$AIO_ENV_FILE\" == ./keys.env ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": "REALDEBRID_API_KEY='fixture-existing'\n"},
            answers=["n"],
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"], "REALDEBRID_API_KEY='fixture-existing'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)

    def test_keys_file_step_adds_to_existing_file(self):
        original = "REALDEBRID_API_KEY='fixture-existing'\n"
        answers = ["y", "y", "fixture-new", "", "", "", "", "",
                   "n", "n", "n", "n", "n", "n", "n"]
        result, files = self.run_fixture(
            "AIO_ENV_FILE=./keys.env\n"
            "wizard_mark_given aio-env-file\n"
            "wizard_keys_file_step\n"
            "[[ \"$AIO_ENV_FILE\" == ./keys.env ]]\n"
            "if read -r _leftover <&3; then exit 91; fi\n",
            {"keys.env": original},
            answers=answers,
        )
        self.assert_ok(result)
        self.assertEqual(files["keys.env"],
                         original + "PREMIUMIZE_API_KEY='fixture-new'\n")
        self.assertNotIn("fixture-existing", result.stdout + result.stderr)
        self.assertNotIn("fixture-new", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
