"""Tests pinning the silent-failure safe batch (B1/B2/B5/B6/B8/B9/B11, A3/A7/A11).

Each test pins a failure that used to be swallowed: the observable
behaviour is now a warning/error message, a return value, or a
diagnostics field instead of silence.
"""

import io
import os
os.environ["AIO_SKIP_ENV_FILE"] = "true"
import contextlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import doctor, watchdog

spec = importlib.util.spec_from_file_location(
    "bootstrap", Path(__file__).resolve().parents[1] / "init/bootstrap/setup_stack.py")
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)

ROOT = Path(__file__).resolve().parents[1]


class SilentFailuresBase(unittest.TestCase):
    def setUp(self):
        probe = patch.object(bootstrap, "is_url_reachable", return_value=True)
        probe.start()
        self.addCleanup(probe.stop)
        requests = patch.object(bootstrap, "make_request", return_value={})
        requests.start()
        self.addCleanup(requests.stop)

    def _full_setup_mocks(self):
        return (
            patch.object(bootstrap, "wait_for_aiostreams", return_value=True),
            patch.object(bootstrap, "setup_aiostreams_default_user",
                         return_value={"uuid": "fixture-uuid", "encrypted_password": "fixture-enc"}),
            patch.object(bootstrap, "wait_for_prowlarr", return_value=True),
            patch.object(bootstrap, "setup_prowlarr_auth"),
            patch.object(bootstrap, "setup_prowlarr_flaresolverr", return_value=None),
            patch.object(bootstrap, "setup_prowlarr_indexers"),
            patch.object(bootstrap, "tune_prowlarr_indexers"),
            patch.object(bootstrap, "setup_usenet_indexer"),
            patch.object(bootstrap, "sync_aiostreams_native_usenet"),
            patch.object(bootstrap, "setup_optional_metadata", return_value=None),
            patch.object(bootstrap, "run_stream_diagnostics"),
        )


class LoadEnvFileTests(SilentFailuresBase):
    def test_unreadable_first_candidate_falls_through_to_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_dir = Path(tmp) / "bad"
            good_dir = Path(tmp) / "good"
            bad_dir.mkdir()
            good_dir.mkdir()
            (bad_dir / ".env").write_text("B8_BAD_FIRST=should-not-load\n", encoding="utf-8")
            (good_dir / ".env").write_text("B8_GOOD_KEY=b8-good-value\n", encoding="utf-8")
            real_open = open

            def flaky_open(path, *args, **kwargs):
                if str(path) == str(bad_dir / ".env"):
                    raise PermissionError("fixture unreadable")
                return real_open(path, *args, **kwargs)

            allowed_files = {str(bad_dir / ".env"), str(good_dir / ".env")}
            with patch.dict(os.environ, {"AIO_SKIP_ENV_FILE": "false"}), \
                    patch.object(bootstrap.os, "getcwd", return_value=str(bad_dir)), \
                    patch.object(bootstrap, "__file__",
                                 str(good_dir / "init" / "bootstrap" / "setup_stack.py")), \
                    patch.object(bootstrap.os.path, "isfile",
                                 side_effect=lambda p: str(p) in allowed_files), \
                    patch("builtins.open", side_effect=flaky_open):
                os.environ.pop("B8_GOOD_KEY", None)
                os.environ.pop("B8_BAD_FIRST", None)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    bootstrap.load_env_file()
                self.assertEqual(os.environ.get("B8_GOOD_KEY"), "b8-good-value")
                self.assertNotIn("B8_BAD_FIRST", os.environ)
                self.assertIn("could not read", out.getvalue())

    def test_bad_line_is_skipped_without_killing_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_dir = Path(tmp)
            (env_dir / ".env").write_bytes(b"B8_BAD_KEY=va\x00l\nB8_OK_KEY=b8-ok\n")
            with patch.dict(os.environ, {"AIO_SKIP_ENV_FILE": "false"}), \
                    patch.object(bootstrap.os, "getcwd", return_value=str(env_dir)), \
                    patch.object(bootstrap, "__file__",
                                 str(env_dir / "init" / "bootstrap" / "setup_stack.py")):
                os.environ.pop("B8_BAD_KEY", None)
                os.environ.pop("B8_OK_KEY", None)
                bootstrap.load_env_file()
                self.assertEqual(os.environ.get("B8_OK_KEY"), "b8-ok")
                self.assertNotIn("B8_BAD_KEY", os.environ)


class UpdateEnvFileCheckedTests(SilentFailuresBase):
    def test_ensure_aiometadata_host_reports_unpersisted_host(self):
        with patch.object(bootstrap, "resolve_aiometadata_host_url",
                          return_value="https://aiometa.fixture.example"), \
                patch.object(bootstrap, "update_env_file", return_value=False) as persist, \
                patch.dict(os.environ, {"AIO_SKIP_ENV_FILE": "false",
                                        "BASE_URL": "https://watch.example.com"}), \
                patch.object(bootstrap, "BASE_URL", "https://watch.example.com"), \
                patch.object(bootstrap, "AIOMETADATA_HOST", ""):
            os.environ.pop("AIOMETADATA_HOST", None)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.ensure_aiometadata_host()
            persist.assert_called_once_with(
                "AIOMETADATA_HOST", "https://aiometa.fixture.example")
            self.assertIn("could not persist AIOMETADATA_HOST", out.getvalue())

    def test_metadata_save_reports_unpersisted_template_state(self):
        response = {"success": True, "userUUID": "test-id",
                    "installUrl": "http://localhost:4005/stremio/test-id/manifest.json"}
        env = {"AIOMETADATA_PROFILE_UUID": "", "FANART_API_KEY": "fixture-fanart",
               "SIMKL_CLIENT_ID": "my-simkl-client-id", "ANILIST_TOKEN": "my-anilist-token"}
        with patch.dict(bootstrap.os.environ, env), \
                patch.object(bootstrap, "make_request", return_value=response), \
                patch.object(bootstrap, "update_env_file", return_value=False):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_aiometadata_tamtaro()
            self.assertIn("could not persist", out.getvalue())
            self.assertIn("AIOMETADATA_PROFILE_UUID", out.getvalue())
            self.assertIn("AIOMETADATA_TEMPLATE", out.getvalue())

    def test_default_user_reports_unpersisted_alias_keys(self):
        created = {"done": False}

        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/profiles") and method == "GET":
                if created["done"]:
                    return {"data": {"profiles": [{"uuid": "u1", "id": 5, "alias": "local"}]}}
                return {"data": {"profiles": []}}
            if url.endswith("/api/v1/user") and method == "POST":
                created["done"] = True
                return {"success": True,
                        "data": {"uuid": "u1", "encryptedPassword": "enc1"}}
            return {}

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(bootstrap, "make_request", side_effect=fake_request), \
                patch.object(bootstrap, "get_aiostreams_auth_headers",
                             return_value={"X-Api-Key": "fixture"}), \
                patch.object(bootstrap, "DATA_AIOSTREAMS", tmp), \
                patch.object(bootstrap, "update_env_file", return_value=False), \
                patch.object(bootstrap.os, "makedirs", side_effect=OSError("fixture: no install record")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = bootstrap.setup_aiostreams_default_user()
            self.assertEqual(result["uuid"], "u1")
            self.assertIn("could not persist ALIASED_CONFIGURATIONS", out.getvalue())
            self.assertIn("DEFAULT_AIO_UUID", out.getvalue())
            self.assertIn("DEFAULT_AIO_ENCRYPTED_PASSWORD", out.getvalue())

    def test_main_warns_when_password_rotation_clear_fails(self):
        mocks = self._full_setup_mocks()
        with contextlib.ExitStack() as stack:
            patched = [stack.enter_context(m) for m in mocks]
            metadata = patched[9]
            metadata.return_value = "http://fixture/manifest.json"
            out = io.StringIO()
            with patch.object(bootstrap, "update_env_file", return_value=False), \
                    patch.dict(os.environ, {"AIO_PASSWORD_PREVIOUS": "old-password"}), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(bootstrap.main([]), 0)
            self.assertIn("could not clear AIO_PASSWORD_PREVIOUS", out.getvalue())


class ProwlarrFailureTests(SilentFailuresBase):
    def _indexer_request(self, put_result, post_result):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return [{"id": 7, "definitionName": "nyaasi", "name": "Nyaa.si", "tags": []}]
            if url.endswith("/api/v1/indexer/schema"):
                return [{"definitionName": "nyaasi", "name": "Nyaa.si",
                         "implementation": "Newznab", "fields": []}]
            if "/api/v1/indexer/" in url and method == "PUT":
                return put_result
            if url.endswith("/api/v1/indexer") and method == "POST":
                return post_result
            return {}
        return fake_request

    def test_indexer_put_failure_is_reported(self):
        fake = self._indexer_request({"error": 400, "message": "fixture put failure"}, {})
        with patch.object(bootstrap, "make_request", side_effect=fake):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_prowlarr_indexers(proxy_tag=9)
            self.assertIn("WARNING: could not tag indexer 'Nyaa.si' (id 7)", out.getvalue())
            self.assertIn("fixture put failure", out.getvalue())

    def test_indexer_put_success_is_quiet(self):
        fake = self._indexer_request({"id": 7, "name": "Nyaa.si", "tags": [9]}, {})
        with patch.object(bootstrap, "make_request", side_effect=fake):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_prowlarr_indexers(proxy_tag=9)
            self.assertNotIn("could not tag indexer", out.getvalue())

    def test_indexer_post_failure_is_reported(self):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return []
            if url.endswith("/api/v1/indexer/schema"):
                return [{"definitionName": "nyaasi", "name": "Nyaa.si",
                         "implementation": "Newznab", "fields": []}]
            if url.endswith("/api/v1/indexer") and method == "POST":
                return {"error": 500, "message": "fixture post failure"}
            return {}
        with patch.object(bootstrap, "make_request", side_effect=fake_request):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_prowlarr_indexers(proxy_tag=None)
            self.assertIn("WARNING: could not provision indexer 'Nyaa.si'", out.getvalue())

    def test_prowlarr_auth_failure_does_not_print_success(self):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/config/host") and method == "GET":
                return {"id": 1, "authenticationMethod": "forms"}
            if "/api/v1/config/host/1" in url and method == "PUT":
                return {"error": 401, "message": "fixture auth failure"}
            return {}
        with patch.object(bootstrap, "make_request", side_effect=fake_request):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_prowlarr_auth()
            self.assertNotIn("✓ Prowlarr authentication method updated", out.getvalue())
            self.assertIn("WARNING: Prowlarr authentication method was not updated", out.getvalue())

    def test_prowlarr_auth_success_still_prints_checkmark(self):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/config/host") and method == "GET":
                return {"id": 1, "authenticationMethod": "forms"}
            if "/api/v1/config/host/1" in url and method == "PUT":
                return {"id": 1, "authenticationMethod": "external"}
            return {}
        with patch.object(bootstrap, "make_request", side_effect=fake_request):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.setup_prowlarr_auth()
            self.assertIn("✓ Prowlarr authentication method updated", out.getvalue())


class PictoriumHealthTests(SilentFailuresBase):
    def test_error_bodies_are_not_healthy(self):
        self.assertFalse(bootstrap._pictorium_response_is_healthy({"detail": "Invalid access key"}))
        self.assertFalse(bootstrap._pictorium_response_is_healthy(
            {"error": 401, "message": "access_key invalid"}))
        self.assertFalse(bootstrap._pictorium_response_is_healthy({"error": -1, "message": "down"}))
        self.assertFalse(bootstrap._pictorium_response_is_healthy(None))
        self.assertFalse(bootstrap._pictorium_response_is_healthy({"status": 404, "text": "not found"}))

    def test_success_bodies_are_healthy(self):
        self.assertTrue(bootstrap._pictorium_response_is_healthy({"status": "ok", "posters": []}))
        self.assertTrue(bootstrap._pictorium_response_is_healthy({"status": 200, "text": "<html>"}))
        self.assertTrue(bootstrap._pictorium_response_is_healthy({"posters": []}))

    def test_wait_reports_auth_failure_instead_of_ready(self):
        with patch.object(bootstrap, "make_request",
                          return_value={"detail": "Invalid access key"}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertFalse(bootstrap.wait_for_pictorium(max_attempts=1, interval=0))
            self.assertNotIn("✓ Pictorium is online and ready", out.getvalue())

    def test_wait_reports_ready_on_success(self):
        with patch.object(bootstrap, "make_request", return_value={"status": "ok"}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertTrue(bootstrap.wait_for_pictorium(max_attempts=1, interval=0))
            self.assertIn("✓ Pictorium is online and ready", out.getvalue())


class SectionSummaryTests(SilentFailuresBase):
    def _run_main(self):
        mocks = self._full_setup_mocks()
        stack = contextlib.ExitStack()
        patched = [stack.enter_context(m) for m in mocks]
        return stack, patched

    def test_all_sections_completed_when_nothing_fails(self):
        stack, _patched = self._run_main()
        with stack:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(bootstrap.main([]), 0)
            self.assertIn("Section summary: all sections completed.", out.getvalue())

    def test_failed_section_is_named_and_exits_two(self):
        # Phase 2: a partial run exits 2 (was 0 in Phase 1).
        stack, patched = self._run_main()
        usenet_sync = patched[8]
        usenet_sync.side_effect = RuntimeError("fixture usenet failure")
        with stack:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(bootstrap.main([]), 2)
            self.assertIn(
                "Section summary: 1 section(s) did not complete: Usenet sync.",
                out.getvalue())

    def test_unreachable_prowlarr_is_named(self):
        stack, patched = self._run_main()
        wait_prowlarr = patched[2]
        wait_prowlarr.return_value = False
        with stack:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(bootstrap.main([]), 2)
            self.assertIn("Prowlarr (unreachable)", out.getvalue())

    def test_unprovisioned_profile_still_exits_one(self):
        # Phase 2 only changes the partial-run exit: a profile that was
        # never provisioned still exits 1, not 2.
        stack, patched = self._run_main()
        configure = patched[1]
        configure.return_value = {}
        with stack:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(bootstrap.main([]), 1)
            self.assertIn("AIOStreams profile was not provisioned.", out.getvalue())


class DoctorTests(unittest.TestCase):
    def _patched_run(self, pg_result):
        return (
            patch.object(doctor, "read_env_file", return_value={}),
            patch.object(doctor, "check_docker", return_value={"status": "ok"}),
            patch.object(doctor, "check_containers", return_value=[]),
            patch.object(doctor, "check_postgres", return_value=pg_result),
            patch.object(doctor, "check_redis", return_value={"status": "ok"}),
            patch.object(doctor, "check_debrid", return_value={"status": "ok"}),
            patch.object(doctor, "check_endpoints", return_value=[]),
        )

    def test_missing_databases_are_not_ready(self):
        patches = self._patched_run(
            {"status": "ok", "dbs_ok": False, "present_dbs": ["zilean"]})
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.assertFalse(doctor.run_diagnostics()["overall_healthy"])

    def test_present_databases_are_ready(self):
        patches = self._patched_run(
            {"status": "ok", "dbs_ok": True, "present_dbs": ["zilean", "aiometadata"]})
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.assertTrue(doctor.run_diagnostics()["overall_healthy"])

    def test_read_env_file_uses_shared_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".env").write_text(
                "export B11_EXPORTED=exported\n"
                "#B11_COMMENTED=hidden\n"
                "B11_QUOTED=\"quoted value\"\n"
                "B11_PLAIN=plain\n"
                "B11_EMPTY=\n",
                encoding="utf-8")
            old_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                env = doctor.read_env_file()
            finally:
                os.chdir(old_cwd)
            self.assertEqual(env.get("B11_EXPORTED"), "exported")
            self.assertEqual(env.get("B11_QUOTED"), "quoted value")
            self.assertEqual(env.get("B11_PLAIN"), "plain")
            self.assertEqual(env.get("B11_EMPTY"), "")
            self.assertNotIn("B11_COMMENTED", env)


class WatchdogEnvValueTests(unittest.TestCase):
    def test_env_file_value_uses_shared_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "export B11_WD_EXPORTED=exported\n"
                "B11_WD_QUOTED='single quoted'\n"
                "B11_WD_PLAIN=plain\n",
                encoding="utf-8")
            self.assertEqual(watchdog._env_file_value(env_file, "B11_WD_EXPORTED"), "exported")
            self.assertEqual(watchdog._env_file_value(env_file, "B11_WD_QUOTED"), "single quoted")
            self.assertEqual(watchdog._env_file_value(env_file, "B11_WD_PLAIN"), "plain")
            self.assertEqual(watchdog._env_file_value(env_file, "B11_WD_MISSING"), "")
            self.assertEqual(watchdog._env_file_value(Path(tmp) / "missing.env", "B11_WD_PLAIN"), "")


class BootstrapErrorSurfacingTests(SilentFailuresBase):
    def test_tune_prowlarr_indexers_warns_on_put_error(self):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return [{"id": 12, "name": "Nyaa.si", "implementation": "Cardigann", "enable": False, "priority": 25}]
            if "/api/v1/indexer/12" in url and method == "PUT":
                return {"error": 500, "message": "fixture tune failure"}
            return {}

        with patch.object(bootstrap, "make_request", side_effect=fake_request):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.tune_prowlarr_indexers()
            self.assertIn("WARNING: could not tune indexer 'Nyaa.si' (id 12)", out.getvalue())

    def test_ensure_local_profile_alias_warns_on_patch_error(self):
        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/profiles") and method == "GET":
                return {"data": {"profiles": [{"uuid": "u1", "id": 9, "alias": ""}]}}
            if url.endswith("/api/v1/profiles/9") and method == "PATCH":
                return {"error": 409, "message": "alias conflict"}
            return {}

        with patch.object(bootstrap, "make_request", side_effect=fake_request):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap._ensure_local_profile_alias("u1", "pw", {"X-Api-Key": "fixture"})
            self.assertNotIn("✓ Linked alias 'local'", out.getvalue())
            self.assertIn("WARNING: could not link alias 'local' on profile 9", out.getvalue())


if __name__ == "__main__":
    unittest.main()
