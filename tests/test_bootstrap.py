import contextlib
import base64
import io
import os
import json
os.environ["AIO_SKIP_ENV_FILE"] = "true"
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "bootstrap", Path(__file__).resolve().parents[1] / "init/bootstrap/setup_stack.py")
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


def _basic_auth_uuid(headers):
    auth = (headers or {}).get("Authorization", "")
    if auth.startswith("Basic "):
        return base64.b64decode(auth[6:]).decode("utf-8", "replace").split(":", 1)[0]
    return ""


class BootstrapTests(unittest.TestCase):
    def test_native_usenet_uses_configured_priority_and_preserves_legacy_backup(self):
        with patch.dict(os.environ, {
            'USENET_ENABLED':'true','USENET_HOST':'news.fixture.invalid',
            'USENET_USER':'fixture','USENET_PASS':'fixture','USENET_PRIORITY':'2',
            'USENET_EXTRA_SERVERS':json.dumps([
                {'host':'peer.fixture.invalid','username':'fixture','password':'fixture','priority':2,'backupOnly':False},
                {'host':'later.fixture.invalid','username':'fixture','password':'fixture','priority':4,'backupOnly':False},
                {'host':'backup.fixture.invalid','username':'fixture','password':'fixture','backupOnly':True}])
        }, clear=True), patch.object(bootstrap,'get_aiostreams_auth_headers',return_value={}), patch.object(bootstrap,'make_request',return_value={'success':True}) as request:
            self.assertTrue(bootstrap.sync_aiostreams_native_usenet())
            providers=request.call_args.kwargs['data']['providers']
            self.assertEqual([p['priority'] for p in providers],[2,2,4,1])
            self.assertEqual([p['isBackup'] for p in providers],[False,False,False,True])

    def test_prowlarr_provisioning_allows_scraping_and_debrid_to_finish(self):
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"):
            config = bootstrap.build_default_config(probe_services=False)
        prowlarr = next(p for p in config["presets"] if p["instanceId"] == "prowlarr-scraper")
        self.assertEqual(prowlarr["options"]["sources"], ["torrent"])
        self.assertEqual(prowlarr["options"]["prowlarrUrl"], "http://prowlarr:9696")
        self.assertTrue(prowlarr["enabled"])

    def setUp(self):
        # Unit tests model availability explicitly; DNS/network delays belong in E2E checks.
        probe = patch.object(bootstrap, "is_url_reachable", return_value=True)
        probe.start()
        self.addCleanup(probe.stop)
        requests = patch.object(bootstrap, "make_request", return_value={})
        requests.start()
        self._make_request_patch = requests
        self.addCleanup(requests.stop)

    def test_core_startup_failure_does_not_modify_profiles_or_indexers(self):
        with patch.object(bootstrap, "wait_for_aiostreams", return_value=False), patch.object(bootstrap, "setup_aiostreams_default_user") as configure, patch.object(bootstrap, "wait_for_prowlarr") as indexers:
            self.assertEqual(bootstrap.main(), 1)
            configure.assert_not_called()
            indexers.assert_not_called()

    def test_error_status_is_not_accepted_as_aiostreams_readiness(self):
        with patch.object(bootstrap, "make_request", return_value={"status": "error", "error": -1}), patch.object(bootstrap.time, "sleep"):
            self.assertFalse(bootstrap.wait_for_aiostreams(max_attempts=1, interval=0))

    def test_update_env_file_replaces_existing_key_without_duplicates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("BASE_URL=http://old.example\nBASE_URL=http://duplicate.example\n", encoding="utf-8")
            self.assertTrue(bootstrap.update_env_file(
                "BASE_URL", "https://new.example", candidates=[str(env_path)]
            ))
            self.assertEqual(env_path.read_text(encoding="utf-8"), "BASE_URL=https://new.example\n")

    def test_optional_metadata_is_skipped_when_aiometadata_is_unavailable(self):
        # Pictorium is an enhancement, never a gate: its absence no longer
        # skips metadata setup. Only AIOMetadata itself being unreachable
        # skips the optional section. (Renamed from the old
        # both-dependencies contract when the gate was decoupled.)
        with patch.object(bootstrap, "wait_for_pictorium", return_value=False), \
             patch.object(bootstrap, "wait_for_aiometadata", return_value=False), \
             patch.object(bootstrap, "setup_aiometadata_tamtaro") as configure_metadata:
            self.assertIsNone(bootstrap.setup_optional_metadata())
        configure_metadata.assert_not_called()

    def test_optional_metadata_configures_without_posters_when_unavailable(self):
        with patch.object(bootstrap, "wait_for_pictorium", return_value=False), \
             patch.object(bootstrap, "wait_for_aiometadata", return_value=True), \
             patch.object(bootstrap, "setup_aiometadata_tamtaro", return_value="http://aiometadata:4005/manifest.json") as configure_metadata:
            self.assertEqual(
                bootstrap.setup_optional_metadata(),
                "http://aiometadata:4005/manifest.json",
            )
        configure_metadata.assert_called_once_with(pictorium_available=False)

    def test_optional_metadata_configures_with_posters_when_ready(self):
        with patch.object(bootstrap, "wait_for_pictorium", return_value=True), \
             patch.object(bootstrap, "wait_for_aiometadata", return_value=True), \
             patch.object(bootstrap, "setup_aiometadata_tamtaro", return_value="http://aiometadata:4005/manifest.json") as configure_metadata:
            self.assertEqual(
                bootstrap.setup_optional_metadata(),
                "http://aiometadata:4005/manifest.json",
            )
        configure_metadata.assert_called_once_with(pictorium_available=True)

    def test_prowlarr_indexer_setup_skips_existing_definitions(self):
        schemas = [
            {"definitionName": "1337x", "name": "1337x"},
            {"definitionName": "yts", "name": "YTS"},
        ]
        requests = []

        def request(url, method="GET", data=None, headers=None, timeout=12):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return [{"definitionName": "1337x", "name": "Existing 1337x", "id": 7}]
            if url.endswith("/api/v1/indexer/schema"):
                return schemas
            if method == "POST":
                requests.append((url, data))
                return {"id": 8}
            raise AssertionError(f"Unexpected request: {method} {url}")

        with patch.object(bootstrap, "make_request", side_effect=request):
            with patch.object(bootstrap, "TARGET_INDEXERS", ["1337x", "yts"]):
                bootstrap.setup_prowlarr_indexers()

        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][1]["definitionName"], "yts")

    def test_prowlarr_indexer_setup_skips_blank_login_credentials(self):
        schemas = [
            {
                "definitionName": "bakabt",
                "name": "BakaBT",
                "fields": [
                    {"name": "username", "value": ""},
                    {"name": "password", "value": ""},
                ],
            },
            {"definitionName": "yts", "name": "YTS"},
        ]
        requests = []

        def request(url, method="GET", data=None, headers=None, timeout=12):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return []
            if url.endswith("/api/v1/indexer/schema"):
                return schemas
            if method == "POST":
                requests.append(data)
                return {"id": 8}
            raise AssertionError(f"Unexpected request: {method} {url}")

        with patch.object(bootstrap, "make_request", side_effect=request), \
             patch.object(bootstrap, "TARGET_INDEXERS", ["bakabt", "yts"]):
            bootstrap.setup_prowlarr_indexers()

        self.assertEqual([payload["definitionName"] for payload in requests], ["yts"])

    def test_error_entries_are_not_playable(self):
        self.assertEqual(bootstrap.playable_streams({"streams": [{"name": "Error", "title": "Invalid Api Key"}]}), [])
        self.assertEqual(bootstrap.playable_streams({"streams": [{"url": "https://comet.feels.legal/", "title": "Invalid Api Key"}]}), [])

    def test_readiness_rejects_truthy_error_responses(self):
        with patch.object(bootstrap, "make_request", return_value={"error": 503}), patch.object(bootstrap.time, "sleep"):
            self.assertFalse(bootstrap.wait_for_aiometadata(max_attempts=2, interval=0))

    def test_readiness_accepts_manifest(self):
        with patch.object(bootstrap, "make_request", return_value={"id": "metadata"}):
            self.assertTrue(bootstrap.wait_for_aiometadata(max_attempts=1))

    def test_metadata_save_supplies_addon_password_and_uses_install_path(self):
        response = {"success": True, "userUUID": "test-id", "installUrl": "http://localhost:4005/stremio/test-id/manifest.json"}
        with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "", "FANART_API_KEY": "fixture-fanart", "SIMKL_CLIENT_ID": "my-simkl-client-id", "ANILIST_TOKEN": "my-anilist-token"}), patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file") as persist:
            result = bootstrap.setup_aiometadata_tamtaro()
            self.assertEqual(result, bootstrap.AIOMETADATA_URL + "/stremio/test-id/manifest.json")
            persist.assert_any_call("AIOMETADATA_APPLIED_TEMPLATE", "tamtaro-aiometadata-with-anime.json")
            self.assertEqual(request.call_args.kwargs["data"]["addonPassword"], bootstrap.ADDON_PASSWORD)
            saved_config = request.call_args.kwargs["data"]["config"]
            self.assertNotIn("simklTokenId",saved_config["apiKeys"])
            self.assertNotIn("anilistTokenId",saved_config["apiKeys"])
            self.assertTrue(saved_config.get("traktWatchTracking"))
            self.assertTrue(saved_config.get("simklWatchTracking"))
            self.assertTrue(saved_config.get("anilistWatchTracking"))
            self.assertTrue(saved_config.get("malWatchTracking"))
            self.assertEqual(saved_config.get("artProviders", {}).get("anime", {}).get("logo"), "fanart")
            self.assertEqual(saved_config.get("animeEpisodeDates"), "earliest")

    def test_metadata_bootstrap_works_without_optional_artwork_and_ai_keys(self):
        response = {"success": True, "userUUID": "fixture"}
        env = {"AIOMETADATA_PROFILE_UUID": "", "TMDB_API_KEY": "fixture-tmdb", "TVDB_API_KEY": "", "FANART_API_KEY": "", "GEMINI_API_KEY": ""}
        with patch.dict(bootstrap.os.environ, env), \
             patch.object(bootstrap, "TVDB_API_KEY", ""), \
             patch.object(bootstrap, "FANART_API_KEY", ""), patch.object(bootstrap, "GEMINI_API_KEY", ""), \
             patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file"):
            bootstrap.setup_aiometadata_tamtaro()
        config = request.call_args.kwargs["data"]["config"]
        for kind in ("movie", "series", "anime"):
            self.assertEqual(config["artProviders"][kind]["logo"], "tmdb")
            self.assertEqual(config["artProviders"][kind]["background"], "tmdb")
        self.assertEqual(config["providers"]["series"], "tmdb")
        self.assertEqual(config["providers"]["anime"], "mal")
        self.assertEqual(config["search"]["providers"]["series"], "tmdb.search")
        self.assertFalse(config["search"]["engineEnabled"]["tvdb.search"])
        self.assertFalse(config["search"]["engineEnabled"]["tvdb.collections.search"])
        self.assertFalse(config["search"]["ai_enabled"])

    def test_metadata_bootstrap_keeps_tvdb_when_key_configured(self):
        response = {"success": True, "userUUID": "fixture"}
        env = {"AIOMETADATA_PROFILE_UUID": "", "TMDB_API_KEY": "fixture-tmdb", "TVDB_API_KEY": "fixture-tvdb"}
        with patch.dict(bootstrap.os.environ, env), \
             patch.object(bootstrap, "TVDB_API_KEY", "fixture-tvdb"), \
             patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file"):
            bootstrap.setup_aiometadata_tamtaro()
        config = request.call_args.kwargs["data"]["config"]
        self.assertEqual(config["providers"]["series"], "tvdb")
        self.assertEqual(config["search"]["providers"]["series"], "tvdb.search")
        self.assertTrue(config["search"]["engineEnabled"]["tvdb.search"])

    def test_metadata_tvdb_catalogs_use_effective_config_key(self):
        for key, enabled in (("fixture-template-tvdb", True), ("   ", False), ("", False)):
            with self.subTest(key_present=bool(key.strip())), tempfile.TemporaryDirectory() as temp_dir:
                template = Path(temp_dir) / "metadata.json"
                template.write_text(json.dumps({
                    "apiKeys": {"tvdb": key},
                    "providers": {"series": "tvdb"},
                    "catalogs": [
                        {"id": "tvdb.genres", "source": "tvdb", "enabled": True},
                        {"id": "tvdb.collections", "source": "", "enabled": True},
                        {"id": "tmdb.popular", "source": "tmdb", "enabled": True},
                    ],
                }), encoding="utf-8")
                with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "", "TVDB_API_KEY": ""}), \
                     patch.object(bootstrap, "TVDB_API_KEY", ""), \
                     patch.object(bootstrap, "resolve_aiometadata_template_path", return_value=str(template)), \
                     patch.object(bootstrap, "make_request", return_value={"success": True, "userUUID": "fixture"}) as request, \
                     patch.object(bootstrap, "update_env_file"):
                    bootstrap.setup_aiometadata_tamtaro()
                config = request.call_args.kwargs["data"]["config"]
                self.assertEqual([c["enabled"] for c in config["catalogs"]], [enabled, enabled, True])
                self.assertEqual(config["providers"]["series"], "tvdb" if enabled else "tmdb")

    def test_metadata_repeat_setup_preserves_saved_tvdb_key_and_env_override(self):
        for env_key in ("", "fixture-new-tvdb"):
            with self.subTest(env_override=bool(env_key)):
                existing = {
                    "apiKeys": {"tvdb": "fixture-saved-tvdb"},
                    "providers": {"series": "tvdb", "anime": "tvdb"},
                    "search": {"providers": {"series": "tvdb.search"}, "engineEnabled": {"tvdb.search": True}},
                }
                responses = [{"success": True, "config": existing}, {"success": True, "userUUID": "existing"}]
                with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "existing", "TVDB_API_KEY": env_key, "AIOMETADATA_TEMPLATE": ""}), \
                     patch.object(bootstrap, "TVDB_API_KEY", ""), \
                     patch.object(bootstrap, "make_request", side_effect=responses) as request, \
                     patch.object(bootstrap, "update_env_file"):
                    bootstrap.setup_aiometadata_tamtaro()
                config = request.call_args.kwargs["data"]["config"]
                self.assertEqual(config["apiKeys"]["tvdb"], env_key or "fixture-saved-tvdb")
                self.assertEqual(config["providers"]["series"], "tvdb")
                self.assertTrue(config["search"]["engineEnabled"]["tvdb.search"])
                self.assertTrue(any(c.get("enabled") for c in config["catalogs"] if c.get("source") == "tvdb"))

    def test_metadata_sparse_saved_profile_disables_implicit_tvdb_defaults(self):
        for search in (None, {}, {"providers": {}, "engineEnabled": {"tmdb.search": True}}):
            with self.subTest(search=search):
                existing = {"apiKeys": {}, "search": search}
                responses = [{"success": True, "config": existing}, {"success": True, "userUUID": "existing"}]
                with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "existing", "TVDB_API_KEY": "", "AIOMETADATA_TEMPLATE": ""}), \
                     patch.object(bootstrap, "TVDB_API_KEY", ""), \
                     patch.object(bootstrap, "make_request", side_effect=responses) as request, \
                     patch.object(bootstrap, "update_env_file"):
                    bootstrap.setup_aiometadata_tamtaro()
                config = request.call_args.kwargs["data"]["config"]
                self.assertEqual(config["providers"]["series"], "tmdb")
                self.assertEqual(config["search"]["providers"]["series"], "tmdb.search")
                self.assertFalse(config["search"]["engineEnabled"]["tvdb.search"])
                self.assertFalse(config["search"]["engineEnabled"]["tvdb.collections.search"])
                if search and "tmdb.search" in search.get("engineEnabled", {}):
                    self.assertTrue(config["search"]["engineEnabled"]["tmdb.search"])

    def test_all_metadata_templates_disable_tvdb_routes_without_key(self):
        templates = Path(__file__).resolve().parents[1] / "templates/aiometadata-configs"
        for template in templates.glob("*.json"):
            with self.subTest(template=template.name), \
                 patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "", "TVDB_API_KEY": ""}), \
                 patch.object(bootstrap, "TVDB_API_KEY", ""), \
                 patch.object(bootstrap, "resolve_aiometadata_template_path", return_value=str(template)), \
                 patch.object(bootstrap, "make_request", return_value={"success": True, "userUUID": "fixture"}) as request, \
                 patch.object(bootstrap, "update_env_file"):
                bootstrap.setup_aiometadata_tamtaro()
                config = request.call_args.kwargs["data"]["config"]
                self.assertNotIn("tvdb", config["providers"].values())
                self.assertNotIn("tvdb.search", config["search"]["providers"].values())
                self.assertFalse(config["search"]["engineEnabled"]["tvdb.search"])
                self.assertFalse(config["search"]["engineEnabled"]["tvdb.collections.search"])
                self.assertFalse(any(c.get("enabled") for c in config["catalogs"] if c.get("source") == "tvdb"))

    def test_metadata_missing_key_degrades_without_echoing_response(self):
        # A missing-keys 400 for this OPTIONAL section is a degraded
        # success, not a section failure: setup returns None (no manifest)
        # instead of raising, so a run without a TMDB key still exits 0.
        # Only the key labels are named; the raw response body is never echoed.
        response = {"error": 400, "message": '{"missingKeys":["tmdb","private-data"],"error":"private-data"}'}
        with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": ""}), \
             patch.object(bootstrap, "make_request", return_value=response):
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                result = bootstrap.setup_aiometadata_tamtaro()
        self.assertIsNone(result)
        self.assertIn("AIOMetadata needs an API key for TMDB.", captured.getvalue())
        self.assertNotIn("private-data", captured.getvalue())

    def test_metadata_max_catalogs_rejection_still_raises(self):
        response = {"error": 400, "message": '{"maxCatalogs": 5}'}
        with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": ""}), \
             patch.object(bootstrap, "make_request", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "catalog limit"):
                bootstrap.setup_aiometadata_tamtaro()

    def _run_main_with_metadata_requests(self, requests, env=None):
        """Run main() with every section mocked except the real metadata
        setup. `requests` is the profile-save response, or a side_effect
        list (e.g. [profile-load, profile-save] for rotation). Returns
        (exit_code, setup_aiostreams_default_user mock)."""
        base_env = {"AIOMETADATA_PROFILE_UUID": "", "AIO_PASSWORD_PREVIOUS": ""}
        if env:
            base_env.update(env)
        request_mock = patch.object(bootstrap, "make_request",
                                    side_effect=requests) if isinstance(requests, list) \
            else patch.object(bootstrap, "make_request", return_value=requests)
        with patch.dict(bootstrap.os.environ, base_env), \
             patch.object(bootstrap, "wait_for_aiostreams", return_value=True), \
             patch.object(bootstrap, "wait_for_prowlarr", return_value=True), \
             patch.object(bootstrap, "setup_prowlarr_auth"), \
             patch.object(bootstrap, "setup_prowlarr_flaresolverr", return_value=None), \
             patch.object(bootstrap, "setup_prowlarr_indexers"), \
             patch.object(bootstrap, "tune_prowlarr_indexers"), \
             patch.object(bootstrap, "setup_usenet_indexer"), \
             patch.object(bootstrap, "sync_aiostreams_native_usenet"), \
             patch.object(bootstrap, "wait_for_pictorium", return_value=True), \
             patch.object(bootstrap, "wait_for_aiometadata", return_value=True), \
             request_mock, \
             patch.object(bootstrap, "setup_aiostreams_default_user",
                          return_value={"uuid": "fixture-uuid", "encrypted_password": "fixture-token"}) as configure, \
             patch.object(bootstrap, "run_stream_diagnostics"):
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                exit_code = bootstrap.main()
        return exit_code, configure, captured.getvalue()

    def test_main_exits_zero_when_metadata_is_degraded_by_missing_tmdb_key(self):
        response = {"error": 400, "message": '{"missingKeys":["tmdb"]}'}
        exit_code, configure, output = self._run_main_with_metadata_requests(response)
        self.assertEqual(exit_code, 0)
        configure.assert_called_once()
        self.assertIn("Section summary: all sections completed.", output)

    def test_main_exits_two_when_metadata_save_is_rejected(self):
        exit_code, configure, output = self._run_main_with_metadata_requests({"error": 401})
        self.assertEqual(exit_code, 2)
        configure.assert_called_once()
        self.assertIn("Section summary: 1 section(s) did not complete: Pictorium/AIOMetadata.", output)

    def test_metadata_rotation_without_tmdb_key_still_fails_closed(self):
        # The rotation path is untouched by the degraded-success fix: a
        # password rotation whose saved profile has no TMDB key still
        # returns 1 (the rotation genuinely did not complete — the
        # AIOStreams profile is never re-pushed with the new password),
        # because aiometadata_manifest is falsy either way.
        load = {"success": True, "config": {"apiKeys": {}}}
        save = {"error": 400, "message": '{"missingKeys":["tmdb"]}'}
        env = {"AIOMETADATA_PROFILE_UUID": "existing", "AIO_PASSWORD_PREVIOUS": "before-password"}
        exit_code, configure, output = self._run_main_with_metadata_requests([load, save], env=env)
        self.assertEqual(exit_code, 1)
        configure.assert_not_called()
        self.assertIn("saved AIOMetadata profile could not be updated", output)

    def test_metadata_repeat_setup_preserves_linked_accounts(self):
        existing={"apiKeys":{"simklTokenId":"linked-simkl-record","anilistTokenId":"linked-anilist-record"}}
        responses=[{"success":True,"config":existing},{"success":True,"userUUID":"existing"}]
        with patch.dict(bootstrap.os.environ,{"AIOMETADATA_PROFILE_UUID":"existing","SIMKL_CLIENT_ID":"client-not-token"}), patch.object(bootstrap,"make_request",side_effect=responses) as request, patch.object(bootstrap,"update_env_file"):
            bootstrap.setup_aiometadata_tamtaro()
        payload=request.call_args.kwargs['data']['config']
        self.assertEqual(payload['apiKeys']['simklTokenId'],'linked-simkl-record')
        self.assertEqual(payload['apiKeys']['anilistTokenId'],'linked-anilist-record')
        self.assertEqual(request.call_args.kwargs['method'],'PUT')

    def test_metadata_load_failure_does_not_overwrite_existing_profile(self):
        with patch.dict(bootstrap.os.environ,{"AIOMETADATA_PROFILE_UUID":"existing"}), patch.object(bootstrap,"make_request",return_value={"error":401}) as request:
            with self.assertRaises(RuntimeError):bootstrap.setup_aiometadata_tamtaro()
        self.assertEqual(request.call_count,1)

    def test_metadata_rotation_preserves_existing_profile_and_catalogs(self):
        saved_catalogs = [{"id": "custom-catalog"}]
        config = {"catalogs": saved_catalogs, "apiKeys": {}}
        replies = [{"error": 401}, {"success": True, "config": config}, {"success": True},
                   {"success": True, "config": config}, {"success": True, "userUUID": "saved-profile"}]
        with patch.dict(bootstrap.os.environ, {"AIOMETADATA_PROFILE_UUID": "saved-profile", "AIO_PASSWORD_PREVIOUS": "before-password"}), \
             patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
             patch.object(bootstrap, "make_request", side_effect=replies) as request, \
             patch.object(bootstrap, "update_env_file"):
            bootstrap.setup_aiometadata_tamtaro()
        reset = request.call_args_list[2]
        self.assertTrue(reset.args[0].endswith("/saved-profile/reset-password"))
        self.assertEqual(reset.kwargs["data"], {"newPassword": "after-password"})
        self.assertEqual(request.call_args.kwargs["data"]["config"]["catalogs"], saved_catalogs)

    def test_setup_preserves_player_profiles_and_fails_closed_on_read_error(self):
        jf = {"personas": [{"id": "guest", "hidden": True, "address": "abcdefghijk", "lock": "hashed", "history": "own"}], "ownerName": "Owner"}
        with patch.object(bootstrap, "make_request", return_value={"success": True, "data": {"userData": {"jellyfin": jf, "profiles": [{"id": "guest", "hidden": True}]}}}):
            result = bootstrap.preserve_player_users({"presets": ["new"]}, {})
        self.assertEqual(result["jellyfin"], jf)
        self.assertEqual(result["profiles"], [{"id": "guest", "hidden": True}])
        self.assertEqual(result["presets"], ["new"])
        with patch.object(bootstrap, "make_request", return_value={"error": 503}), self.assertRaises(RuntimeError):
            bootstrap.preserve_player_users({}, {})

    def test_legacy_aiostreams_profile_rotation_returns_updated_link(self):
        replies = [{"error": 401}, {"success": True},
                   {"success": True, "data": {"encryptedPassword": "new-link-token"}}]
        with patch.dict(bootstrap.os.environ, {"AIO_PASSWORD_PREVIOUS": "before-password"}), \
             patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
             patch.object(bootstrap, "update_env_file") as clear_env, \
             patch.object(bootstrap, "_people_registry_path", return_value="/nonexistent/people_registry.json"), \
             patch.object(bootstrap, "make_request", side_effect=replies) as request:
            self.assertEqual(bootstrap.unlock_aiostreams_profile("saved-profile", "old-link-token"),
                             ("after-password", "new-link-token"))
        clear_env.assert_not_called()
        self.assertTrue(request.call_args.args[0].endswith("/user/password"))
        self.assertEqual(request.call_args.kwargs["data"], {"newPassword": "after-password"})

    def test_password_rotation_repairs_registered_people(self):
        registry = {"people": [{"id": "alex", "uuid": "child-1", "encryptedPassword": "old-enc",
                                "aiometadataProfileUuid": "aiom-1"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people_registry.json"
            path.write_text(json.dumps(registry))
            child_config = {"parentConfig": {"uuid": "main", "password": "before-password"},
                            "presets": []}
            calls = []

            def fake_request(url, **kwargs):
                calls.append((url, kwargs))
                if url.endswith("/api/v1/user?raw=true"):
                    if _basic_auth_uuid(kwargs.get("headers")) == "main-1":
                        return {"success": True, "data": {"userData": {"presets": []}}}
                    return {"success": True, "data": {"userData": dict(child_config)}}
                if url.endswith("/api/v1/user/password"):
                    return {"success": True, "data": {"encryptedPassword": "new-enc"}}
                if "reset-password" in url:
                    return {"success": True}
                if url.endswith("/api/v1/user"):
                    return {"success": True}
                return {"error": 404}

            with patch.object(bootstrap, "_people_registry_path", return_value=str(path)), \
                 patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
                 patch.dict(bootstrap.os.environ, {"DEFAULT_AIO_UUID": "main-1"}), \
                 patch.object(bootstrap, "make_request", side_effect=fake_request), \
                 patch.object(bootstrap.time, "sleep", lambda *_: None):
                bootstrap._repair_people_after_rotation("before-password")

            saved = json.loads(path.read_text())
            self.assertEqual(saved["people"][0]["encryptedPassword"], "new-enc")
            puts = [c for c in calls if c[0].endswith("/api/v1/user") and c[1].get("method") == "PUT"]
            # The main profile is re-PUT with the new accessKey first (the
            # merged child validation inherits the parent's stored
            # accessKey); the child PUT follows.
            self.assertEqual(len(puts), 2)
            self.assertEqual(_basic_auth_uuid(puts[0][1].get("headers")), "main-1")
            self.assertEqual(puts[0][1]["data"]["config"]["accessKey"], "after-password")
            self.assertEqual(_basic_auth_uuid(puts[1][1].get("headers")), "child-1")
            self.assertEqual(puts[1][1]["data"]["config"]["parentConfig"]["password"],
                             "after-password")
            self.assertEqual(puts[1][1]["data"]["config"]["accessKey"], "before-password")
            self.assertNotIn("password", puts[1][1]["data"])
            resets = [c for c in calls if "reset-password" in c[0]]
            self.assertEqual(len(resets), 1)
            self.assertEqual(resets[0][1]["data"], {"newPassword": "after-password"})

    def test_password_rotation_repair_put_falls_back_to_new_accesskey(self):
        # Where the server-side config access key is still the previous
        # password (aiostreams not recreated), the main-profile refresh
        # PUT is rejected and the child's previous-password accessKey is
        # what lands; where it already migrated, the child falls back to
        # the new password. Either way the first rejected candidate must
        # not end the repair.
        registry = {"people": [{"id": "alex", "uuid": "child-1", "encryptedPassword": "old-enc",
                                "aiometadataProfileUuid": "aiom-1"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people_registry.json"
            path.write_text(json.dumps(registry))
            child_config = {"parentConfig": {"uuid": "main", "password": "before-password"},
                            "presets": []}
            calls = []
            put_attempts = []
            main_puts = []

            def fake_request(url, **kwargs):
                calls.append((url, kwargs))
                uuid = _basic_auth_uuid(kwargs.get("headers"))
                if url.endswith("/api/v1/user?raw=true"):
                    if uuid == "main-1":
                        return {"success": True, "data": {"userData": {"presets": []}}}
                    return {"success": True, "data": {"userData": dict(child_config)}}
                if url.endswith("/api/v1/user/password"):
                    return {"success": True, "data": {"encryptedPassword": "new-enc"}}
                if "reset-password" in url:
                    return {"success": True}
                if url.endswith("/api/v1/user"):
                    if uuid == "main-1":
                        main_puts.append(kwargs["data"]["config"]["accessKey"])
                        return {"success": True}
                    put_attempts.append(kwargs["data"]["config"]["accessKey"])
                    return {"success": len(put_attempts) > 1}
                return {"error": 404}

            with patch.object(bootstrap, "_people_registry_path", return_value=str(path)), \
                 patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
                 patch.dict(bootstrap.os.environ, {"DEFAULT_AIO_UUID": "main-1"}), \
                 patch.object(bootstrap, "make_request", side_effect=fake_request), \
                 patch.object(bootstrap.time, "sleep", lambda *_: None):
                bootstrap._repair_people_after_rotation("before-password")

            self.assertEqual(main_puts, ["after-password"])
            self.assertEqual(put_attempts, ["before-password", "after-password"])
            saved = json.loads(path.read_text())
            self.assertEqual(saved["people"][0]["encryptedPassword"], "new-enc")

    def test_password_rotation_repair_put_retries_after_rate_window(self):
        # A full apply exhausts AIOStreams' burst budget on /api/v1/user,
        # so both immediate accessKey attempts can fail transiently; the
        # repair pauses and retries both candidates once.
        registry = {"people": [{"id": "alex", "uuid": "child-1", "encryptedPassword": "old-enc",
                                "aiometadataProfileUuid": "aiom-1"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people_registry.json"
            path.write_text(json.dumps(registry))
            child_config = {"parentConfig": {"uuid": "main", "password": "before-password"},
                            "presets": []}
            put_attempts = []
            sleeps = []

            def fake_request(url, **kwargs):
                uuid = _basic_auth_uuid(kwargs.get("headers"))
                if url.endswith("/api/v1/user?raw=true"):
                    if uuid == "main-1":
                        return {"success": True, "data": {"userData": {"presets": []}}}
                    return {"success": True, "data": {"userData": dict(child_config)}}
                if url.endswith("/api/v1/user/password"):
                    return {"success": True, "data": {"encryptedPassword": "new-enc"}}
                if "reset-password" in url:
                    return {"success": True}
                if url.endswith("/api/v1/user"):
                    if uuid == "main-1":
                        return {"success": True}
                    put_attempts.append(kwargs["data"]["config"]["accessKey"])
                    return {"success": len(put_attempts) > 3, "error": 429 if len(put_attempts) <= 3 else None}
                return {"error": 404}

            with patch.object(bootstrap, "_people_registry_path", return_value=str(path)), \
                 patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
                 patch.dict(bootstrap.os.environ, {"DEFAULT_AIO_UUID": "main-1"}), \
                 patch.object(bootstrap, "make_request", side_effect=fake_request), \
                 patch.object(bootstrap.time, "sleep", sleeps.append):
                bootstrap._repair_people_after_rotation("before-password")

            self.assertEqual(put_attempts, ["before-password", "after-password",
                                            "before-password", "after-password"])
            self.assertIn(30, sleeps)
            saved = json.loads(path.read_text())
            self.assertEqual(saved["people"][0]["encryptedPassword"], "new-enc")

    def test_make_request_retries_429_with_backoff(self):
        # setUp stubs make_request module-wide; restore the real
        # wrapper for this test (cleanup order re-applies then stops
        # the stub, leaving the suite state unchanged).
        self._make_request_patch.stop()
        self.addCleanup(self._make_request_patch.start)
        sleeps = []
        with patch.object(bootstrap, "_make_request_once",
                          side_effect=[{"error": 429}, {"error": 429}, {"success": True}]) as once, \
             patch.object(bootstrap.time, "sleep", sleeps.append):
            self.assertEqual(bootstrap.make_request("http://service/api/v1/user"), {"success": True})
        self.assertEqual(once.call_count, 3)
        self.assertEqual(sleeps, [2, 4])

        sleeps.clear()
        with patch.object(bootstrap, "_make_request_once",
                          side_effect=[{"error": 429}] * 4) as once, \
             patch.object(bootstrap.time, "sleep", sleeps.append):
            self.assertEqual(bootstrap.make_request("http://service/api/v1/user"), {"error": 429})
        self.assertEqual(once.call_count, 4)
        self.assertEqual(sleeps, [2, 4, 8])

    def _tune_indexers_fixture(self):
        return [
            {"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]},
            {"id": 2, "name": "Anime Tosho", "definitionName": "animetosho-xyz", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]},
            {"id": 3, "name": "LimeTorrents", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]},
            {"id": 4, "name": "BitSearch", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]},
            {"id": 5, "name": "Zilean DMM (Local)", "implementation": "Torznab", "enable": False, "priority": 1, "tags": []},
            {"id": 6, "name": "AIO Local Usenet", "implementation": "Newznab", "enable": True, "priority": 25, "tags": []},
        ]

    def _tune_dispatch(self, indexers, tag_list, puts, posts):
        import copy as _copy

        def fake(url, **kwargs):
            if url.endswith("/api/v1/indexer"):
                return _copy.deepcopy(indexers)
            if url.endswith("/api/v1/tag") and kwargs.get("method") == "POST":
                posts.append(kwargs.get("data"))
                label = kwargs["data"]["label"]
                return {"id": 3 if label == "aio-main" else 4, "label": label}
            if url.endswith("/api/v1/tag"):
                return _copy.deepcopy(tag_list)
            if "/api/v1/indexer/" in url:
                puts[int(url.rsplit("/", 1)[1])] = _copy.deepcopy(kwargs.get("data"))
                return {"success": True}
            return {"error": 404}
        return fake

    def test_tune_prowlarr_indexers_splits_tier_tags_by_priority(self):
        indexers = self._tune_indexers_fixture()
        puts, posts = {}, []
        with patch.object(bootstrap, "make_request",
                          side_effect=self._tune_dispatch(indexers, [{"id": 2, "label": "aio-bypassarr"}], puts, posts)), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        self.assertEqual(posts, [{"label": "aio-main"}, {"label": "aio-fallback"}])
        self.assertEqual(puts[1]["tags"], [2, 3])   # YTS pri 10 -> aio-main, bypassarr kept
        self.assertEqual(puts[1]["priority"], 10)
        self.assertEqual(puts[2]["tags"], [2, 3])   # Anime Tosho via definitionName -> pri 5 -> main
        self.assertEqual(puts[2]["priority"], 5)
        self.assertEqual(puts[3]["tags"], [2, 4])   # LimeTorrents pri 20 -> fallback
        self.assertEqual(puts[4]["tags"], [2, 4])   # BitSearch pri 25 -> fallback
        self.assertNotIn(5, puts)  # Zilean DMM (Local): disabled-name, unchanged, no PUT
        self.assertFalse(puts[6]["enable"])  # AIO Local Usenet disabled by tuning
        self.assertEqual(puts[6]["tags"], [])  # ...and carries neither tier tag
        env_file.assert_called_once()
        self.assertEqual(env_file.call_args[0][0], "PROWLARR_TIER_TAGS_STATE")
        self.assertEqual(len(env_file.call_args[0][1]), 32)

    def test_tune_prowlarr_indexers_idempotent_and_swaps_stale_tier(self):
        tags = [{"id": 2, "label": "aio-bypassarr"}, {"id": 3, "label": "aio-main"},
                {"id": 4, "label": "aio-fallback"}]
        converged = [
            {"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True, "priority": 10, "tags": [2, 3]},
            {"id": 4, "name": "BitSearch", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2, 4]},
        ]
        puts, posts = {}, []
        with patch.object(bootstrap, "make_request",
                          side_effect=self._tune_dispatch(converged, tags, puts, posts)), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        self.assertEqual(posts, [])
        self.assertEqual(puts, {})
        env_file.assert_not_called()

        stale = [{"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True,
                  "priority": 10, "tags": [2, 4]}]
        puts, posts = {}, []
        with patch.object(bootstrap, "make_request",
                          side_effect=self._tune_dispatch(stale, tags, puts, posts)), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        self.assertEqual(puts[1]["tags"], [2, 3])
        env_file.assert_called_once()

    def test_tune_prowlarr_indexers_tag_api_failure_keeps_priorities(self):
        indexers = [{"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]}]
        puts = {}

        def fake(url, **kwargs):
            if url.endswith("/api/v1/tag"):
                return {"error": 503}
            if "/api/v1/indexer/" in url:
                puts[int(url.rsplit("/", 1)[1])] = kwargs.get("data")
                return {"success": True}
            return indexers

        with patch.object(bootstrap, "make_request", side_effect=fake), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        self.assertEqual(puts[1]["priority"], 10)
        self.assertEqual(puts[1]["tags"], [2])
        env_file.assert_not_called()

    def test_tune_prowlarr_indexers_partial_tag_creation_keeps_existing_tags(self):
        # aio-main exists (id 3) but creating aio-fallback fails: existing
        # tier assignments must survive untouched, priorities still apply.
        indexers = [{"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2, 3]}]
        puts = {}

        def fake(url, **kwargs):
            if url.endswith("/api/v1/tag") and kwargs.get("method") == "POST":
                return {"error": 503}
            if url.endswith("/api/v1/tag"):
                return [{"id": 2, "label": "aio-bypassarr"}, {"id": 3, "label": "aio-main"}]
            if "/api/v1/indexer/" in url:
                puts[int(url.rsplit("/", 1)[1])] = kwargs.get("data")
                return {"success": True}
            return indexers

        with patch.object(bootstrap, "make_request", side_effect=fake), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        self.assertEqual(puts[1]["priority"], 10)
        self.assertEqual(puts[1]["tags"], [2, 3])
        env_file.assert_not_called()

    def test_build_default_config_emits_roadie_sequential_groups(self):
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(bootstrap.os.environ, {"AIO_PROWLARR_FALLBACK_THRESHOLD": "5"}):
            config = bootstrap.build_default_config(probe_services=False)
        presets = {p["instanceId"]: p for p in config["presets"]}
        self.assertEqual(presets["prowlarr-scraper"]["options"]["tags"], "aio-main")
        self.assertNotIn("indexers", presets["prowlarr-scraper"]["options"])
        self.assertEqual(presets["prowlarr-fallback"]["options"]["tags"], "aio-fallback")
        self.assertNotIn("indexers", presets["prowlarr-fallback"]["options"])
        self.assertTrue(presets["prowlarr-fallback"]["enabled"])
        self.assertEqual(config["groups"], {
            "enabled": True,
            "behaviour": "sequential",
            "onConditionFailure": "stop",
            "groupings": [
                {"addons": ["prowlarr-scraper"], "condition": "true"},
                {"addons": ["prowlarr-fallback"], "condition": "count(cached(totalStreams)) < 5"},
            ],
        })
        self.assertIn("dynamicAddonFetching", config)
        self.assertFalse(config["dynamicAddonFetching"]["enabled"])

    def test_build_default_config_threshold_override_opt_out_and_custom_groups(self):
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(bootstrap.os.environ, {"AIO_PROWLARR_FALLBACK_THRESHOLD": "8"}):
            config = bootstrap.build_default_config(probe_services=False)
        self.assertEqual(config["groups"]["groupings"][1]["condition"],
                         "count(cached(totalStreams)) < 8")

        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(bootstrap.os.environ, {"AIO_PROWLARR_FALLBACK_THRESHOLD": "0"}):
            config = bootstrap.build_default_config(probe_services=False)
        preset_ids = {p["instanceId"] for p in config["presets"]}
        self.assertNotIn("prowlarr-fallback", preset_ids)
        scraper = next(p for p in config["presets"] if p["instanceId"] == "prowlarr-scraper")
        self.assertNotIn("tags", scraper["options"])
        groupings = (config.get("groups") or {}).get("groupings") or []
        self.assertFalse(any("prowlarr-fallback" in (g.get("addons") or []) for g in groupings))
        self.assertFalse(any("cached(totalStreams)" in str(g.get("condition")) for g in groupings))

        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(bootstrap.os.environ, {"AIO_PROWLARR_FALLBACK_THRESHOLD": "-1"}):
            config = bootstrap.build_default_config(probe_services=False)
        preset_ids = {p["instanceId"] for p in config["presets"]}
        self.assertIn("prowlarr-fallback", preset_ids)  # negative is invalid -> default 5, split stays on
        self.assertEqual(config["groups"]["groupings"][1]["condition"],
                         "count(cached(totalStreams)) < 5")

        custom_groups = {"enabled": True, "behaviour": "sequential",
                         "groupings": [{"addons": ["prowlarr-scraper"], "condition": "true"}]}
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(bootstrap.os.environ, {"AIO_PROWLARR_FALLBACK_THRESHOLD": "5"}):
            config = bootstrap.build_default_config(
                probe_services=False, base_config={"groups": dict(custom_groups)})
        self.assertEqual(config["groups"]["groupings"], custom_groups["groupings"])

    def test_metadata_rejection_is_not_reported_as_saved(self):
        with patch.object(bootstrap, "make_request", return_value={"error": 401}):
            with self.assertRaises(RuntimeError):
                bootstrap.setup_aiometadata_tamtaro()

    def test_empty_and_failed_responses_are_not_playable(self):
        for value in ({"error": 500}, {"streams": []}, None):
            self.assertEqual(bootstrap.playable_streams(value), [])

    def test_playable_candidates_are_counted(self):
        response = {"streams": [{"url": "https://example.org/video.mp4"}, {"infoHash": "hash"}, {"title": "Error"}]}
        self.assertEqual(len(bootstrap.playable_streams(response)), 2)

    def test_core_smoke_cases_cover_movie_and_episode(self):
        self.assertEqual(
            bootstrap.CORE_SMOKE_CASES,
            (("movie", "tt1375666", "movie"), ("series", "tt0903747:1:1", "episode")),
        )

    def test_subtitles_use_configured_path_even_without_optional_keys(self):
        # BttrSubs serves subtitles beneath its per-configuration install
        # URL; with BTTRSUBS_MANIFEST_URL set the preset carries it verbatim.
        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": "http://bttrsubs:7000/tok123/manifest.json"}), \
             patch.object(bootstrap, "make_request", return_value={}):
            config = bootstrap.build_default_config(probe_services=False)
        subtitle = next(p for p in config['presets'] if p['instanceId'] == 'bttrsubs-local')
        self.assertEqual(subtitle['options']['manifestUrl'], 'http://bttrsubs:7000/tok123/manifest.json')
        self.assertEqual(subtitle['options']['resources'], ['subtitles'])
        self.assertEqual(subtitle['options']['timeout'], 11000)
        self.assertFalse(any(p['instanceId'] == 'aiometadata-local' for p in config['presets']))


    def test_usenet_uses_native_nzb_route_and_skips_torrent_sources_without_debrid(self):
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', ''), \
             patch.object(bootstrap, 'REALDEBRID_API_KEY', ''), \
             patch.object(bootstrap, 'TORBOX_API_KEY', ''), \
             patch.object(bootstrap, 'ALLDEBRID_API_KEY', ''), \
             patch.object(bootstrap, 'DEBRIDLINK_API_KEY', ''), \
             patch.object(bootstrap, 'EASYNEWS_USER', ''), \
             patch.object(bootstrap, 'EASYNEWS_PASSWORD', ''), \
             patch.dict(bootstrap.os.environ, {
                 'USENET_ENABLED': 'true',
                 'USENET_HOST': 'news.fixture',
                 'USENET_USER_B64': 'Zml4dHVyZQ==',
                 'USENET_PASS_B64': 'Zml4dHVyZQ==',
                 'PREMIUMIZE_API_KEY': '',
                 'REALDEBRID_API_KEY': '',
                 'TORBOX_API_KEY': '',
                 'ALLDEBRID_API_KEY': '',
                 'DEBRIDLINK_API_KEY': '',
                 'EASYNEWS_USER': '',
                 'EASYNEWS_PASSWORD': '',
             }):
            config = bootstrap.build_default_config(probe_services=False)
        self.assertTrue(any(s['id']=='aiostreams' for s in config['services']))
        self.assertFalse(any(s['id']=='nzbdav' for s in config['services']))
        self.assertFalse(any(s['id']=='infinidysk' for s in config['services']))
        preset=next(p for p in config['presets'] if p['instanceId']=='prowlarr-usenet')
        self.assertEqual(preset['options']['sources'],['usenet']);self.assertEqual(preset['options']['services'],['aiostreams'])
        self.assertFalse(any(p['type']=='comet' for p in config['presets']))
        self.assertFalse(any(p['type']=='torrentio' for p in config['presets']))

    def test_no_metadata_key_does_not_enable_features_that_block_registration(self):
        with patch.object(bootstrap,'TMDB_API_KEY',''),patch.object(bootstrap,'load_env_file'),patch.dict(bootstrap.os.environ,{'TMDB_API_KEY':''}):
            config=bootstrap.build_default_config(probe_services=False)
        self.assertFalse(config['titleMatching']['enabled'])
        self.assertFalse(config['yearMatching']['enabled'])
        self.assertFalse(config['precacheNextEpisode'])
        self.assertFalse(config['failover']['precacheFailover'])
        self.assertEqual(config['failover']['parallel'],2)
        with patch.object(bootstrap,'TMDB_API_KEY','fixture-metadata-key'):
            configured=bootstrap.build_default_config(probe_services=False)
        self.assertTrue(configured['titleMatching']['enabled'])
        self.assertTrue(configured['yearMatching']['enabled'])

    def test_rpdb_key_routes_to_aiostreams_poster_service(self):
        with patch.object(bootstrap,'TMDB_API_KEY','fixture-metadata-key'),patch.object(bootstrap,'RPDB_API_KEY','fixture-rpdb-key'),patch.object(bootstrap,'load_env_file'),patch.dict(bootstrap.os.environ,{'TMDB_API_KEY':'fixture-metadata-key','RPDB_API_KEY':'fixture-rpdb-key'}):
            config=bootstrap.build_default_config(probe_services=False)
        self.assertEqual(config.get('posterService'),'rpdb')
        self.assertEqual(config.get('rpdbApiKey'),'fixture-rpdb-key')
        self.assertTrue(config.get('usePosterRedirectApi'))

    def test_no_rpdb_key_writes_no_poster_keys(self):
        with patch.object(bootstrap,'TMDB_API_KEY','fixture-metadata-key'),patch.object(bootstrap,'RPDB_API_KEY',''),patch.object(bootstrap,'load_env_file'),patch.dict(bootstrap.os.environ,{'TMDB_API_KEY':'fixture-metadata-key','RPDB_API_KEY':''}):
            config=bootstrap.build_default_config(probe_services=False)
        self.assertNotIn('posterService',config)
        self.assertNotIn('rpdbApiKey',config)
        self.assertNotIn('usePosterRedirectApi',config)

    def test_dynamic_addon_fetching_enabled_from_template(self):
        with patch.object(bootstrap,'TMDB_API_KEY','fixture-metadata-key'),patch.object(bootstrap,'load_env_file'),patch.dict(bootstrap.os.environ,{'TMDB_API_KEY':'fixture-metadata-key'}):
            config=bootstrap.build_default_config(probe_services=False)
        fetching=config.get('dynamicAddonFetching',{})
        self.assertTrue(fetching.get('enabled'))
        self.assertIn('totalTimeTaken > 7000',fetching.get('condition',''))

    def test_torrentio_uses_one_native_preset_with_explicit_custom_override(self):
        with patch.object(bootstrap,'PREMIUMIZE_API_KEY','fixture-provider-key'),patch.dict(bootstrap.os.environ,{'ENABLE_TORRENTIO':'true','TORRENTIO_URL':''}):
            config=bootstrap.build_default_config(probe_services=False)
        presets=[p for p in config['presets'] if p['type']=='torrentio']
        self.assertEqual(len(presets),1);self.assertTrue(presets[0]['enabled']);self.assertEqual(presets[0]['options']['name'],'Torrentio')
        with patch.object(bootstrap,'PREMIUMIZE_API_KEY','fixture-provider-key'),patch.dict(bootstrap.os.environ,{'ENABLE_TORRENTIO':'false','TORRENTIO_URL':'https://fixture.invalid'}):
            config=bootstrap.build_default_config(probe_services=False)
        preset=next(p for p in config['presets'] if p['type']=='torrentio')
        self.assertFalse(preset['enabled']);self.assertEqual(preset['options']['url'],'https://fixture.invalid')

    def test_public_databases_can_be_toggled(self):
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', 'fixture-provider-key'), patch.dict(bootstrap.os.environ, {'ENABLE_REMUXDB': 'false', 'TORRENTIO_URL': 'https://custom.torrentio.example'}):
            config = bootstrap.build_default_config(probe_services=False)
        self.assertFalse(config['remuxDb']['enabled'])
        preset = next(p for p in config['presets'] if p['type'] == 'torrentio')
        self.assertEqual(preset['options']['url'], 'https://custom.torrentio.example')
        self.assertEqual(preset['options']['name'], 'Torrentio (custom)')

    def test_managed_nzb_indexer_changes_address_in_place_and_can_be_disabled(self):
        existing={'id':73,'implementation':'Newznab','name':'AIO Local Usenet','enable':True,'fields':[{'name':'baseUrl','value':'http://old.fixture'},{'name':'apiKey','value':'fixture-old'}]}
        writes=[]
        def request(url,method='GET',data=None,**kwargs):
            if method=='PUT':writes.append((url,data));return {'id':73}
            return [existing]
        with patch.object(bootstrap,'make_request',side_effect=request),patch.dict(bootstrap.os.environ,{'USENET_ENABLED':'true','NZB_INDEXER_URL':'https://new.fixture','NZB_INDEXER_API_KEY':'fixture-new'}):
            bootstrap.setup_usenet_indexer()
        self.assertEqual(len(writes),1);self.assertTrue(writes[0][0].endswith('/73'))
        self.assertEqual(writes[0][1]['fields'][0]['value'],'https://new.fixture')
        with patch.object(bootstrap,'make_request',side_effect=request),patch.dict(bootstrap.os.environ,{'USENET_ENABLED':'false'}):
            bootstrap.setup_usenet_indexer()
        self.assertFalse(writes[-1][1]['enable'])

    def test_configuration_writes_supply_the_explicit_access_key(self):
        with patch.object(bootstrap,'ADDON_PASSWORD','fixture-config-access'):
            config=bootstrap.build_default_config(probe_services=False)
        self.assertEqual(config['accessKey'],'fixture-config-access')

    def test_unreachable_custom_addons_omitted_from_presets_in_core_profile(self):
        # In core profile, optional services (e.g. Anime Kitsu) may not be running.
        # Ensure build_default_config omits unreachable custom addons so AIOStreams
        # doesn't reject the profile with USER_INVALID_CONFIG.
        def mock_reachable(url, timeout=1.0):
            return "aiometadata" in url

        with patch.object(bootstrap, "is_url_reachable", side_effect=mock_reachable):
            config = bootstrap.build_default_config(aiometadata_manifest="http://aiometadata:4005/stremio/test/manifest.json")
            presets = config.get("presets", [])
            preset_ids = [p.get("instanceId") for p in presets]
            # Reachable ones kept
            self.assertIn("aiometadata-local", preset_ids)
            # Unreachable custom addons omitted
            self.assertNotIn("debrid-search-local", preset_ids)
            self.assertNotIn("anime-kitsu-local", preset_ids)
            self.assertNotIn("comet-local", preset_ids)

    def test_builtin_proxy_is_disabled_for_local_base_url(self):
        with patch.object(bootstrap, "BASE_URL", "http://localhost:3001"):
            config = bootstrap.build_default_config()
        self.assertFalse(config["proxy"]["enabled"])

    def test_builtin_proxy_is_enabled_for_public_base_url(self):
        with patch.object(bootstrap, "BASE_URL", "https://aio.example.test"):
            config = bootstrap.build_default_config()
        self.assertTrue(config["proxy"]["enabled"])
        self.assertEqual(config["proxy"].get("proxiedServices"), ["realdebrid", "premiumize", "alldebrid", "torbox", "debridlink", "easynews", "aiostreams", "none"])
        self.assertNotIn("nzbdav", config["proxy"].get("proxiedServices"))
        self.assertNotIn("infinidysk", config["proxy"].get("proxiedServices"))

    def test_library_preset_configured_with_debrid(self):
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "mock-prem-key"):
            config = bootstrap.build_default_config(probe_services=False)
            library_preset = next((p for p in config.get("presets", []) if p["type"] == "library"), None)
            self.assertIsNotNone(library_preset)
            self.assertTrue(library_preset["enabled"])
            self.assertIn("premiumize", library_preset["options"]["services"])
            self.assertIn("catalog", library_preset["options"]["resources"])
            self.assertFalse(any(p["type"] == "stremthruStore" for p in config.get("presets", [])))

    def test_optional_tvdb_key_does_not_block_aiostreams_config(self):
        with patch.object(bootstrap, "TVDB_API_KEY", "optional-tvdb-key"):
            config = bootstrap.build_default_config()
        self.assertNotEqual(config.get("tvdbApiKey"), "optional-tvdb-key")

    def test_anime_and_usenet_presets_present_in_default_config(self):
        with patch.object(bootstrap, "EASYNEWS_USER", ""), patch.object(bootstrap, "EASYNEWS_PASSWORD", ""):
            config = bootstrap.build_default_config(probe_services=False)
            presets = {p["instanceId"]: p for p in config.get("presets", [])}
            self.assertIn("anime-tosho-new", presets)
            self.assertFalse(presets["anime-tosho-new"]["enabled"])
            self.assertIn("tsukihime-scraper", presets)
            self.assertFalse(presets["tsukihime-scraper"]["enabled"])
            self.assertIn("neko-bt-scraper", presets)
            self.assertFalse(presets["neko-bt-scraper"]["enabled"])
            self.assertIn("easynews-search", presets)
            self.assertFalse(presets["easynews-search"]["enabled"])

    def test_easynews_configuration_activates_service_and_preset(self):
        with patch.object(bootstrap, "EASYNEWS_USER", "mockuser"), patch.object(bootstrap, "EASYNEWS_PASSWORD", "mockpass"):
            config = bootstrap.build_default_config(probe_services=False)
            easynews_service = next((s for s in config.get("services", []) if s["id"] == "easynews"), None)
            self.assertIsNotNone(easynews_service)
            self.assertEqual(easynews_service["credentials"]["username"], "mockuser")
            self.assertEqual(easynews_service["credentials"]["password"], "mockpass")
            easynews_preset = next((p for p in config.get("presets", []) if p["type"] == "easynews-search"), None)
            self.assertIsNotNone(easynews_preset)
            self.assertTrue(easynews_preset["enabled"])

    def test_resolve_aiometadata_template_path(self):
        path_anime = bootstrap.resolve_aiometadata_template_path("with-anime")
        self.assertTrue(path_anime.endswith("tamtaro-aiometadata-with-anime.json"))
        path_no_anime = bootstrap.resolve_aiometadata_template_path("without-anime")
        self.assertTrue(path_no_anime.endswith("tamtaro-aiometadata-without-anime.json"))
        path_grabber = bootstrap.resolve_aiometadata_template_path("grabberhawk")
        self.assertTrue(path_grabber.endswith("grabberhawk-aiometadata-config.json"))

    def test_seadex_enabled_in_default_config(self):
        config = bootstrap.build_default_config(probe_services=False)
        self.assertTrue(config.get("enableSeadex"))
    def test_native_anime_sources_are_not_seeded_again_in_prowlarr(self):
        self.assertNotIn("subsplease", bootstrap.TARGET_INDEXERS)
        self.assertNotIn("animetosho-xyz", bootstrap.TARGET_INDEXERS)

    def test_native_anime_sources_are_scoped_and_require_compatible_accounts(self):
        with patch.object(bootstrap,'PREMIUMIZE_API_KEY','fixture-provider-key'),patch.dict(bootstrap.os.environ,{'ENABLE_ANIME_SOURCES':'true','USENET_ENABLED':'false'}):
            config=bootstrap.build_default_config(probe_services=False)
        sources=[p for p in config['presets'] if p['type'] in ('anime-tosho-new','neko-bt','tsukihime')]
        self.assertEqual(len(sources),3)
        for source in sources:
            self.assertTrue(source['enabled']);self.assertEqual(source['options']['mediaTypes'],['anime'])
            self.assertEqual(source['options']['services'],['premiumize']);self.assertFalse(source['options']['useMultipleInstances'])
        with patch.object(bootstrap,'PREMIUMIZE_API_KEY',''),patch.dict(bootstrap.os.environ,{'ENABLE_ANIME_SOURCES':'true','USENET_ENABLED':'true','USENET_HOST':'news.fixture','USENET_USER_B64':'Zml4dHVyZQ==','USENET_PASS_B64':'Zml4dHVyZQ=='}):
            config=bootstrap.build_default_config(probe_services=False)
        sources={p['type']:p for p in config['presets'] if p['type'] in ('anime-tosho-new','neko-bt','tsukihime')}
        self.assertFalse(sources['anime-tosho-new']['enabled']);self.assertFalse(sources['neko-bt']['enabled'])
        self.assertFalse(sources['tsukihime']['enabled']);self.assertEqual(sources['tsukihime']['options']['services'],[])

    def test_anime_sources_auto_enabled_via_template_and_env(self):
        # 1. Auto-enable when AIOMETADATA_TEMPLATE contains 'anime'
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', 'fixture-provider-key'), \
             patch.dict(bootstrap.os.environ, {'ENABLE_ANIME_SOURCES': 'false', 'AIOMETADATA_TEMPLATE': 'tamtaro-aiometadata-with-anime.json'}):
            config = bootstrap.build_default_config(probe_services=False)
        sources = [p for p in config['presets'] if p['type'] in ('anime-tosho-new', 'neko-bt', 'tsukihime')]
        for s in sources:
            self.assertTrue(s['enabled'])

        # 2. Auto-enable when active template is an anime variant
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', 'fixture-provider-key'), \
             patch.dict(bootstrap.os.environ, {'ENABLE_ANIME_SOURCES': 'false', 'AIOMETADATA_TEMPLATE': ''}):
            template_path = bootstrap.resolve_path("templates/setup-templates/tamtaro-anime-only.json", "/templates/setup-templates/tamtaro-anime-only.json")
            with open(template_path, "r", encoding="utf-8") as f:
                tmpl_data = json.load(f)
            config = bootstrap.build_default_config(probe_services=False, base_config=tmpl_data.get("config"))
        sources = [p for p in config['presets'] if p['type'] in ('anime-tosho-new', 'neko-bt', 'tsukihime')]
        for s in sources:
            self.assertTrue(s['enabled'])

    def test_anime_only_template_includes_prowlarr_and_knaben(self):
        template_path = bootstrap.resolve_path("templates/setup-templates/tamtaro-anime-only.json", "/templates/setup-templates/tamtaro-anime-only.json")
        with open(template_path, "r", encoding="utf-8") as f:
            tmpl_data = json.load(f)
        presets = tmpl_data.get("config", {}).get("presets", [])
        types = [p.get("type") for p in presets]
        self.assertIn("prowlarr", types)
        self.assertIn("knaben", types)
        prowlarr_preset = next(p for p in presets if p.get("type") == "prowlarr")
        self.assertEqual(prowlarr_preset.get("instanceId"), "prowlarr-scraper")
        self.assertTrue(prowlarr_preset.get("enabled"))
        knaben_preset = next(p for p in presets if p.get("type") == "knaben")
        self.assertEqual(knaben_preset.get("instanceId"), "knaben-scraper")
        self.assertTrue(knaben_preset.get("enabled"))
        self.assertEqual(knaben_preset.get("options", {}).get("mediaTypes"), ["anime"])

    def test_easynews_has_one_direct_owner_and_does_not_enable_torrent_routes(self):
        with patch.object(bootstrap,'PREMIUMIZE_API_KEY',''),patch.object(bootstrap,'EASYNEWS_USER','fixture-easynews-user'),patch.object(bootstrap,'EASYNEWS_PASSWORD','fixture-easynews-pass'):
            config=bootstrap.build_default_config(probe_services=False)
        enabled=[p for p in config['presets'] if p.get('enabled')]
        self.assertFalse(any(p['type'] in ('comet','torrentio') for p in enabled))
        route=next(p for p in enabled if p['type']=='easynews-search')
        self.assertEqual(route['options']['services'],['easynews'])
        self.assertFalse(route['options']['paginate'])

    def test_usenet_only_mode_configuration(self):
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', ''), \
             patch.object(bootstrap, 'REALDEBRID_API_KEY', ''), \
             patch.object(bootstrap, 'TORBOX_API_KEY', ''), \
             patch.object(bootstrap, 'ALLDEBRID_API_KEY', ''), \
             patch.object(bootstrap, 'DEBRIDLINK_API_KEY', ''), \
             patch.object(bootstrap, 'EASYNEWS_USER', ''), \
             patch.object(bootstrap, 'EASYNEWS_PASSWORD', ''), \
             patch.dict(bootstrap.os.environ, {
                 'USENET_ENABLED': 'true',
                 'USENET_HOST': 'news.fixture',
                 'USENET_USER_B64': 'Zml4dHVyZQ==',
                 'USENET_PASS_B64': 'Zml4dHVyZQ==',
                 'STREAMING_MODE': 'usenet',
                 'BASE_URL': 'https://aio.example.com',
                 'PREMIUMIZE_API_KEY': '',
                 'REALDEBRID_API_KEY': '',
                 'TORBOX_API_KEY': '',
                 'ALLDEBRID_API_KEY': '',
                 'DEBRIDLINK_API_KEY': '',
                 'EASYNEWS_USER': '',
                 'EASYNEWS_PASSWORD': '',
             }):
            config = bootstrap.build_default_config(probe_services=False)
        self.assertTrue(any(s['id'] == 'aiostreams' for s in config['services']))
        self.assertFalse(any(s['id'] == 'nzbdav' for s in config['services']))
        self.assertFalse(any(s['id'] == 'infinidysk' for s in config['services']))
        self.assertIn('aiostreams', config['proxy']['proxiedServices'])
        self.assertNotIn('nzbdav', config['proxy']['proxiedServices'])
        self.assertNotIn('infinidysk', config['proxy']['proxiedServices'])
        self.assertEqual(config['cacheAndPlay']['streamTypes'], ['usenet'])
        self.assertEqual(config['failover']['contentTypes'], ['usenet'])
        self.assertFalse(config['failover']['allowCrossType'])
        self.assertFalse(any(p['instanceId'] == 'debrid-search-local' for p in config['presets']))
        self.assertFalse(any(p['instanceId'] == 'comet-local' for p in config['presets']))
        self.assertFalse(any(p['type'] == 'torrentio' for p in config['presets']))
        usenet_p = next(p for p in config['presets'] if p['instanceId'] == 'prowlarr-usenet')
        self.assertTrue(usenet_p['enabled'])
        self.assertEqual(usenet_p['options']['sources'], ['usenet'])
        self.assertEqual(usenet_p['options']['services'], ['aiostreams'])

    def test_prowlarr_scraper_preset_and_knaben_anime(self):
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', 'valid-mock-key'), \
             patch.object(bootstrap, 'is_url_reachable', return_value=True):
            config = bootstrap.build_default_config(probe_services=False)
            prowlarr_p = next((p for p in config.get('presets', []) if p.get('instanceId') == 'prowlarr-scraper'), None)
            self.assertIsNotNone(prowlarr_p)
            self.assertTrue(prowlarr_p['enabled'])
            self.assertEqual(prowlarr_p['options']['sources'], ['torrent'])
            self.assertEqual(prowlarr_p['options']['url'], 'http://prowlarr:9696')

            knaben_p = next((p for p in config.get('presets', []) if p.get('instanceId') == 'knaben-scraper'), None)
            self.assertIsNotNone(knaben_p)
            self.assertTrue(knaben_p['enabled'])
            self.assertEqual(knaben_p['options']['mediaTypes'], ['anime'])
            self.assertEqual(knaben_p['options']['name'], 'Knaben (Anime)')

    def test_bento_preset_is_stripped_from_base_config(self):
        # Bento removal: a template-carried or saved bento preset must
        # never reach the built config, even when its manifest is
        # reachable and a debrid service is configured.
        bento = {'type': 'custom', 'instanceId': 'bento-anime', 'enabled': True,
                 'options': {'name': 'Bento (Unified Anime)',
                             'manifestUrl': 'https://bento.fixture.invalid/manifest.json'}}
        with patch.object(bootstrap, 'PREMIUMIZE_API_KEY', 'valid-mock-key'), \
             patch.object(bootstrap, 'is_url_reachable', return_value=True):
            config = bootstrap.build_default_config(
                probe_services=False, base_config={'presets': [bento]})
        self.assertFalse(any('bento' in (p.get('instanceId') or '')
                             for p in config.get('presets', [])))

    def test_prowlarr_provisions_anime_trackers_when_schemas_available(self):
        schemas = [
            {"definitionName": "nyaasi", "name": "Nyaa (si)"},
            {"definitionName": "tokyotosho", "name": "Tokyo Toshokan"},
            {"definitionName": "subsplease", "name": "SubsPlease"},
            {"definitionName": "animetosho-xyz", "name": "AnimeTosho"},
            {"definitionName": "anibt", "name": "AniBT"},
            {"definitionName": "anirena", "name": "Anirena"},
            {"definitionName": "bakabt", "name": "BakaBT"},
        ]
        requests = []
        def request(url, method="GET", data=None, headers=None, timeout=12):
            if url.endswith("/api/v1/indexer") and method == "GET":
                return []
            if url.endswith("/api/v1/indexer/schema"):
                return schemas
            if method == "POST":
                requests.append((url, data))
                return {"id": len(requests)}
            return {}

        with patch.object(bootstrap, "make_request", side_effect=request):
            bootstrap.setup_prowlarr_indexers()

        provisioned_defs = [d.get("definitionName") for u, d in requests]
        self.assertIn("nyaasi", provisioned_defs)
        self.assertIn("tokyotosho", provisioned_defs)
        self.assertIn("subsplease", provisioned_defs)
        self.assertIn("animetosho-xyz", provisioned_defs)
        self.assertIn("anibt", provisioned_defs)
        self.assertIn("anirena", provisioned_defs)
        self.assertIn("bakabt", provisioned_defs)

    def test_infinidysk_admin_provisioner_removed(self):
        self.assertFalse(hasattr(bootstrap, "ensure_infinidysk_admin"))

    def test_sync_aiostreams_native_usenet_provisions_providers(self):
        called_endpoints = []
        def mock_request(url, method="GET", headers=None, data=None, timeout=10):
            called_endpoints.append((url, method, data))
            return {"success": True}

        with patch.object(bootstrap, 'is_url_reachable', return_value=True), \
             patch.object(bootstrap, 'get_aiostreams_auth_headers', return_value={"Authorization": "Basic test"}), \
             patch.object(bootstrap, 'make_request', side_effect=mock_request), \
             patch.dict(bootstrap.os.environ, {
                 'USENET_ENABLED': 'true',
                 'USENET_HOST': 'news.example.com',
                 'USENET_USER': 'testuser',
                 'USENET_PASS': 'testpass',
                 'USENET_PORT': '563',
             }):
            res = bootstrap.sync_aiostreams_native_usenet()
            self.assertTrue(res)
            self.assertEqual(len(called_endpoints), 1)
            url, method, data = called_endpoints[0]
            self.assertIn("/api/v1/dashboard/usenet/providers", url)
            self.assertEqual(method, "PUT")
            self.assertEqual(data["providers"][0]["host"], "news.example.com")
            self.assertEqual(data["providers"][0]["username"], "testuser")
            self.assertTrue(data["providers"][0]["tls"])

    def test_sync_aiostreams_native_usenet_skips_when_usenet_disabled(self):
        with patch.dict(bootstrap.os.environ, {'USENET_ENABLED': 'false'}):
            self.assertFalse(bootstrap.sync_aiostreams_native_usenet())

    def test_native_usenet_preserves_selected_connection_limits_above_fifty(self):
        for primary, secondary in ((100, 200), (1000, 1000)):
            with self.subTest(primary=primary, secondary=secondary), patch.dict(os.environ, {
                'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
                'USENET_USER': 'fixture-user', 'USENET_PASS': 'fixture-pass',
                'USENET_CONNECTIONS': str(primary),
                'USENET_EXTRA_SERVERS': json.dumps([{'host': 'backup.fixture.invalid',
                    'username': 'fixture-user', 'password': 'fixture-pass', 'connections': secondary}])
            }, clear=True), patch.object(bootstrap, 'get_aiostreams_auth_headers', return_value={}), \
                 patch.object(bootstrap, 'make_request', return_value={'success': True}) as request:
                self.assertTrue(bootstrap.sync_aiostreams_native_usenet())
                providers = request.call_args.kwargs['data']['providers']
                self.assertEqual([p['maxConnections'] for p in providers], [primary, secondary])

    def test_native_usenet_extra_credentials_are_not_trimmed(self):
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'primary', 'USENET_PASS': 'primary-pass',
            'USENET_USER_B64': '', 'USENET_PASS_B64': '', 'USENET_EXTRA_SERVERS_B64': '',
            'USENET_EXTRA_SERVERS': json.dumps([{'host': 'backup.fixture.invalid',
                'username': ' secondary ', 'password': ' secret ', 'backupOnly': True}])
        }, clear=True), patch.object(bootstrap, 'get_aiostreams_auth_headers', return_value={}), \
             patch.object(bootstrap, 'make_request', return_value={'success': True}) as request:
            self.assertTrue(bootstrap.sync_aiostreams_native_usenet())
            secondary = request.call_args.kwargs['data']['providers'][1]
            self.assertEqual(secondary['username'], ' secondary ')
            self.assertEqual(secondary['password'], ' secret ')
            self.assertTrue(secondary['isBackup'])

    def test_newznab_paths_do_not_overwrite_each_other_and_reapply_is_idempotent(self):
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'user', 'USENET_PASS': 'pass',
            'NZB_INDEXER_URL': 'https://index.fixture.invalid/first', 'NZB_INDEXER_API_KEY': 'first-key',
            'USENET_EXTRA_INDEXERS': json.dumps([
                {'url': 'https://index.fixture.invalid/second', 'apiKey': 'second-key'},
                {'url': 'https://INDEX.fixture.invalid:443/first/api/', 'apiKey': 'first-key'}])
        }, clear=True):
            first = bootstrap.build_default_config(base_config={}, probe_services=False)
            second = bootstrap.build_default_config(base_config=first, probe_services=False)
        self.assertEqual({p['instanceId'] for p in first['presets'] if p['type'] == 'newznab'},
                         {p['instanceId'] for p in second['presets'] if p['type'] == 'newznab'})
        for config in (first, second):
            presets = [p for p in config['presets'] if p['type'] == 'newznab']
            self.assertEqual(len(presets), 2)
            self.assertEqual(len({p['instanceId'] for p in presets}), 2)
            self.assertEqual({p['options']['api']['url']: p['options']['api']['apiKey'] for p in presets}, {
                'https://index.fixture.invalid/first/api': 'first-key',
                'https://index.fixture.invalid/second/api': 'second-key'})

    def test_managed_newznab_endpoint_edits_replace_old_paths_and_preserve_custom(self):
        custom = {'type': 'newznab', 'instanceId': 'my-custom-indexer', 'enabled': False,
                  'options': {'name': 'My custom indexer', 'api': {'url': 'https://custom.fixture.invalid/api', 'apiKey': 'custom-fixture'},
                              'timeout': 16000, 'services': ['custom-service'], 'resources': ['stream']}}
        custom_expected = json.loads(json.dumps(custom))
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'user', 'USENET_PASS': 'pass',
            'NZB_INDEXER_URL': 'https://index.fixture.invalid/first', 'NZB_INDEXER_API_KEY': 'primary-fixture',
            'USENET_EXTRA_INDEXERS': json.dumps([{'id': 'stable-extra-row', 'url': 'https://index.fixture.invalid/second', 'apiKey': 'extra-fixture'}])
        }, clear=True):
            first = bootstrap.build_default_config(base_config={'presets': [custom]}, probe_services=False)
            initial_ids = {p['instanceId'] for p in first['presets'] if p['type'] == 'newznab'}
            os.environ['NZB_INDEXER_URL'] = 'https://index.fixture.invalid/primary-changed'
            os.environ['USENET_EXTRA_INDEXERS'] = json.dumps([{'id': 'stable-extra-row', 'url': 'https://index.fixture.invalid/extra-changed', 'apiKey': 'extra-fixture'}])
            second = bootstrap.build_default_config(base_config=first, probe_services=False)
        presets = [p for p in second['presets'] if p['type'] == 'newznab']
        self.assertEqual({p['instanceId'] for p in presets}, initial_ids)
        self.assertEqual(len(presets), 3)
        self.assertEqual(next(p for p in presets if p['instanceId'] == 'my-custom-indexer'), custom_expected)
        self.assertEqual({p['options']['api']['url'] for p in presets}, {
            'https://index.fixture.invalid/primary-changed/api',
            'https://index.fixture.invalid/extra-changed/api',
            'https://custom.fixture.invalid/api'})

    def test_removed_managed_indexer_does_not_duplicate_changed_primary_endpoint(self):
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'user', 'USENET_PASS': 'pass',
            'NZB_INDEXER_URL': 'https://a.fixture.invalid', 'NZB_INDEXER_API_KEY': 'primary-fixture',
            'USENET_EXTRA_INDEXERS': json.dumps([{'id': 'extra-b', 'url': 'https://b.fixture.invalid', 'apiKey': 'extra-fixture'}])
        }, clear=True):
            first = bootstrap.build_default_config(base_config={}, probe_services=False)
            old_extra = next(p['instanceId'] for p in first['presets']
                             if p['type'] == 'newznab' and p['instanceId'] != 'newznab-managed-primary')
            first['groups'] = {'enabled': True, 'groupings': [
                {'name': 'Usenet', 'addons': ['newznab-managed-primary', old_extra]}]}
            os.environ['NZB_INDEXER_URL'] = 'https://b.fixture.invalid'
            os.environ['USENET_EXTRA_INDEXERS'] = '[]'
            second = bootstrap.build_default_config(base_config=first, probe_services=False)
        presets = [p for p in second['presets'] if p['type'] == 'newznab']
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0]['instanceId'], 'newznab-managed-primary')
        self.assertEqual(presets[0]['options']['api']['url'], 'https://b.fixture.invalid/api')
        self.assertEqual(second['groups']['groupings'][0]['addons'], ['newznab-managed-primary'])

    def test_removing_all_saved_indexers_preserves_custom_and_legacy_presets(self):
        custom = {'type': 'newznab', 'instanceId': 'my-custom-indexer', 'enabled': False,
                  'options': {'api': {'url': 'https://custom.fixture.invalid/api', 'apiKey': 'custom-fixture'},
                              'timeout': 16000, 'services': ['custom-service']}}
        legacy = {'type': 'newznab', 'instanceId': 'newznab-legacy', 'enabled': True,
                  'options': {'api': {'url': 'https://legacy.fixture.invalid/api', 'apiKey': 'legacy-fixture'}}}
        expected = json.loads(json.dumps([custom, legacy]))
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'user', 'USENET_PASS': 'pass',
            'NZB_INDEXER_URL': 'https://a.fixture.invalid', 'NZB_INDEXER_API_KEY': 'primary-fixture',
            'USENET_EXTRA_INDEXERS': json.dumps([{'id': 'extra-b', 'url': 'https://b.fixture.invalid', 'apiKey': 'extra-fixture'}])
        }, clear=True):
            first = bootstrap.build_default_config(base_config={'presets': [custom, legacy]}, probe_services=False)
            os.environ['NZB_INDEXER_URL'] = ''
            os.environ['NZB_INDEXER_API_KEY'] = ''
            os.environ['USENET_EXTRA_INDEXERS'] = '[]'
            second = bootstrap.build_default_config(base_config=first, probe_services=False)
        self.assertEqual([p for p in second['presets'] if p['type'] == 'newznab'], expected)

    def test_legacy_newznab_endpoint_is_adopted_without_losing_group_reference(self):
        legacy = {'type': 'newznab', 'instanceId': 'newznab-index', 'enabled': True,
                  'options': {'api': {'url': 'https://INDEX.fixture.invalid:443/api/', 'apiKey': 'old-fixture'}}}
        with patch.dict(os.environ, {
            'USENET_ENABLED': 'true', 'USENET_HOST': 'news.fixture.invalid',
            'USENET_USER': 'user', 'USENET_PASS': 'pass',
            'NZB_INDEXER_URL': 'https://index.fixture.invalid', 'NZB_INDEXER_API_KEY': 'new-fixture'
        }, clear=True):
            result = bootstrap.build_default_config(base_config={'presets': [legacy],
                'groups': {'enabled': True, 'groupings': [{'name': 'Usenet', 'addons': ['newznab-index']}]}}, probe_services=False)
        presets = [p for p in result['presets'] if p['type'] == 'newznab']
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0]['instanceId'], 'newznab-managed-primary')
        self.assertEqual(presets[0]['options']['api']['apiKey'], 'new-fixture')
        self.assertEqual(result['groups']['groupings'][0]['addons'], ['newznab-managed-primary'])

    def test_jikan_api_base_resolution(self):
        # Default should return Tenrai
        self.assertEqual(bootstrap.resolve_jikan_api_base("", probe_services=False), "https://api.tenrai.org/v4")
        # Explicit custom URL should be respected, with or without probing
        self.assertEqual(bootstrap.resolve_jikan_api_base("https://custom.example/v4/", probe_services=False), "https://custom.example/v4")
        with patch.object(bootstrap, "is_url_reachable", return_value=False):
            self.assertEqual(bootstrap.resolve_jikan_api_base("https://custom.example/v4", probe_services=True), "https://custom.example/v4")
        # When local Yomi is ready, seamlessly select it (readiness via
        # its /health endpoint only; never /v4 data routes or port 80)
        probed = []
        def _local_only(url, timeout=1.0):
            probed.append(url)
            return url == "http://yomi:8080/health"
        with patch.object(bootstrap, "is_url_reachable", side_effect=_local_only):
            self.assertEqual(bootstrap.resolve_jikan_api_base("", probe_services=True), "http://yomi:8080/v4")
        self.assertEqual(probed, ["http://yomi:8080/health"])
        self.assertTrue(all(url == "http://yomi:8080/health" for url in probed))
        self.assertFalse(any("/v4" in url or "seasons" in url for url in probed))
        # A persisted local base is provisional: with Yomi disabled or
        # unreachable, fall back to the cloud endpoint.
        with patch.object(bootstrap, "is_url_reachable", return_value=False):
            self.assertEqual(bootstrap.resolve_jikan_api_base("http://yomi:8080/v4", probe_services=True), "https://api.tenrai.org/v4")
            self.assertEqual(bootstrap.resolve_jikan_api_base("http://yomi:8080/v4/", probe_services=True), "https://api.tenrai.org/v4")

    def test_aiometadata_setup_labels_yomi_base_without_logging_custom_url(self):
        secret = "s3cr3t-fixture-token"
        custom = f"https://user:{secret}@custom.example/v4?token={secret}"
        response = {"success": True, "userUUID": "fixture"}
        # Custom base: propagated as the contract value, never logged,
        # and never labelled as the local Yomi service.
        env = {"AIOMETADATA_PROFILE_UUID": "", "JIKAN_API_BASE": custom}
        with patch.dict(bootstrap.os.environ, env), patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file") as persist:
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                bootstrap.setup_aiometadata_tamtaro()
        out = captured.getvalue()
        self.assertNotIn(secret, out)
        self.assertNotIn(custom, out)
        self.assertNotIn("Local Yomi", out)
        self.assertIn("Using custom Jikan API endpoint.", out)
        config = request.call_args.kwargs["data"]["config"]
        self.assertEqual(config["jikanApiBase"], custom)
        self.assertEqual(config["jikanUrl"], custom)
        persist.assert_any_call("JIKAN_API_BASE", custom)
        persist.assert_any_call("JIKAN_API_URL", custom)
        # Local base (ready via /health): labelled local, known constant only.
        env = {"AIOMETADATA_PROFILE_UUID": "", "JIKAN_API_BASE": bootstrap.LOCAL_JIKAN_URL}
        with patch.dict(bootstrap.os.environ, env), patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file") as persist:
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                bootstrap.setup_aiometadata_tamtaro()
        out = captured.getvalue()
        self.assertIn("Local Yomi Anime DB detected", out)
        self.assertIn(bootstrap.LOCAL_JIKAN_URL, out)
        # Persisted local base with Yomi disabled/unready: cloud fallback.
        env = {"AIOMETADATA_PROFILE_UUID": "", "JIKAN_API_BASE": bootstrap.LOCAL_JIKAN_URL}
        with patch.dict(bootstrap.os.environ, env), patch.object(bootstrap, "is_url_reachable", return_value=False), patch.object(bootstrap, "make_request", return_value=response) as request, patch.object(bootstrap, "update_env_file"):
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                bootstrap.setup_aiometadata_tamtaro()
        out = captured.getvalue()
        self.assertIn("Using cloud Jikan endpoint", out)
        self.assertNotIn("Local Yomi", out)
        config = request.call_args.kwargs["data"]["config"]
        self.assertEqual(config["jikanApiBase"], bootstrap.DEFAULT_JIKAN_URL)

    def test_deprecated_presets_removal(self):
        base = {
            "presets": [
                {"type": "comet", "instanceId": "comet-preset", "options": {}},
                {"type": "sootio", "instanceId": "sootio-preset", "options": {}},
                {"type": "nuvio", "instanceId": "nuvio-preset", "options": {}},
                {"type": "custom", "instanceId": "mediaflow-custom", "options": {"name": "MediaFlow"}},
                {"type": "custom", "instanceId": "slicksync-custom", "options": {"name": "SlickSync"}},
                {"type": "custom", "instanceId": "stremio-web-custom", "options": {"url": "http://stremio-web:8080"}},
                {"type": "custom", "instanceId": "custom-debrid-search", "options": {"name": "DS"}},
                {"type": "custom", "instanceId": "clean-custom-1", "options": {"url": "http://comet:8000"}},
                {"type": "custom", "instanceId": "clean-custom-2", "options": {"manifestUrl": "http://sootio:55771/manifest.json"}},
                {"type": "custom", "instanceId": "clean-custom-3", "options": {"url": "http://debrid-search:5000/api"}},
                {"type": "torznab", "instanceId": "bitmagnet-local", "options": {"url": "http://bitmagnet:3333/torznab"}},
                {"type": "prowlarr", "instanceId": "prowlarr-scraper", "options": {"sources": ["torrent"]}},
            ]
        }
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "key"):
            config = bootstrap.build_default_config(probe_services=False, base_config=base)

        preset_ids = [p.get("instanceId") for p in config["presets"]]
        preset_types = [p.get("type") for p in config["presets"]]
        self.assertNotIn("comet-preset", preset_ids)
        self.assertNotIn("sootio-preset", preset_ids)
        self.assertNotIn("nuvio-preset", preset_ids)
        self.assertNotIn("mediaflow-custom", preset_ids)
        self.assertNotIn("slicksync-custom", preset_ids)
        self.assertNotIn("stremio-web-custom", preset_ids)
        self.assertNotIn("custom-debrid-search", preset_ids)
        self.assertNotIn("clean-custom-1", preset_ids)
        self.assertNotIn("clean-custom-2", preset_ids)
        self.assertNotIn("clean-custom-3", preset_ids)
        self.assertNotIn("bitmagnet-local", preset_ids)
        self.assertNotIn("comet", preset_types)
        self.assertNotIn("sootio", preset_types)
        self.assertIn("prowlarr-scraper", preset_ids)

    def test_groups_strip_removed_presets_and_disable_when_empty(self):
        base = {
            "presets": [
                {"type": "sootio", "instanceId": "sootio-local", "options": {}},
                {"type": "custom", "instanceId": "comet-local", "options": {"url": "http://comet:8000"}},
            ],
            "groups": {
                "enabled": True,
                "behaviour": "sequential",
                "onConditionFailure": "stop",
                "groupings": [
                    {"addons": ["sootio-local"], "condition": "true"},
                    {"addons": ["comet-local", "debrid-search-scraper"], "condition": "count(cached(totalStreams)) == 0"}
                ]
            }
        }
        config = bootstrap.build_default_config(probe_services=False, base_config=base)
        self.assertIn("groups", config)
        self.assertFalse(config["groups"]["enabled"])
        self.assertEqual(config["groups"]["groupings"], [])

    def test_groups_preserve_valid_addons_and_strip_deprecated(self):
        base = {
            "presets": [
                {"type": "prowlarr", "instanceId": "prowlarr-scraper", "options": {"sources": ["torrent"]}},
                {"type": "sootio", "instanceId": "sootio-local", "options": {}},
            ],
            "groups": {
                "enabled": True,
                "behaviour": "sequential",
                "onConditionFailure": "stop",
                "groupings": [
                    {"addons": ["prowlarr-scraper", "sootio-local"], "condition": "true"},
                    {"addons": ["sootio-local"], "condition": "count(cached(totalStreams)) == 0"}
                ]
            }
        }
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "key"):
            config = bootstrap.build_default_config(probe_services=False, base_config=base)

        self.assertTrue(config["groups"]["enabled"])
        self.assertEqual(len(config["groups"]["groupings"]), 1)
        self.assertEqual(config["groups"]["groupings"][0]["addons"], ["prowlarr-scraper"])

    def test_player_preferences_iso_language_normalization(self):
        with tempfile.TemporaryDirectory() as td:
            prefs_file = os.path.join(td, "data", "player_preferences.json")
            os.makedirs(os.path.dirname(prefs_file), exist_ok=True)
            with open(prefs_file, "w", encoding="utf-8") as f:
                json.dump({"audioLanguage": "jpn", "subtitleLanguage": "eng"}, f)
            with patch.dict(os.environ, {"WEB_ROOT": td}):
                config = bootstrap.build_default_config(probe_services=False)
                self.assertEqual(config.get("preferredLanguages"), ["Japanese"])
                # No subtitle field exists in AIOStreams v2.39.x userData.
                self.assertNotIn("preferredSubtitleLanguages", config)

    def test_aiometadata_local_preset_is_not_duplicated(self):
        # Regression guard: the custom-addon elif chain must append the
        # aiometadata preset exactly once (a severed chain once appended it
        # again via the generic custom fallback, and AIOStreams rejected
        # the whole profile with USER_INVALID_CONFIG).
        with patch.object(bootstrap, "is_url_reachable", return_value=True):
            config = bootstrap.build_default_config(
                aiometadata_manifest="http://aiometadata:4005/stremio/fixture/manifest.json",
                probe_services=True,
            )
        matches = [p for p in config["presets"] if p.get("instanceId") == "aiometadata-local"]
        self.assertEqual(len(matches), 1)

    def test_bttrsubs_preset_omitted_until_manifest_url_configured(self):
        # Without BTTRSUBS_MANIFEST_URL the BttrSubs preset is omitted with
        # guidance (the operator creates a configuration in its UI first);
        # subtitle keys in env no longer flow anywhere (per-person keys
        # live in BttrSubs' encrypted install URL server-side).
        with patch.dict(os.environ, {"OPENSUBTITLES_API_KEY": "os-fixture-key",
                                      "BTTRSUBS_MANIFEST_URL": ""}):
            config = bootstrap.build_default_config(probe_services=False)
        self.assertFalse(any(p["instanceId"] == "bttrsubs-local" for p in config["presets"]))

    def test_builtin_proxy_updates_stale_base_url_for_public_domain(self):
        base = {
            "proxy": {
                "id": "builtin",
                "enabled": False,
                "url": "http://aiostreams:3000",
                "credentials": "admin:admin",
            }
        }
        with patch.object(bootstrap, "BASE_URL", "https://media.example.dev"):
            config = bootstrap.build_default_config(probe_services=False, base_config=base)
        self.assertTrue(config["proxy"]["enabled"])
        self.assertEqual(config["proxy"]["url"], "https://media.example.dev")

    def test_zilean_preset_uses_enable_dmm_independently_of_zilean_enable_scraping(self):
        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(os.environ, {"ENABLE_DMM": "true", "ZILEAN_ENABLE_SCRAPING": "false"}):
            config = bootstrap.build_default_config(probe_services=False)
        zilean = [p for p in config["presets"] if p["type"] == "zilean"]
        self.assertEqual(len(zilean), 1)
        self.assertTrue(zilean[0]["enabled"])

        with patch.object(bootstrap, "PREMIUMIZE_API_KEY", "fixture-key"), \
             patch.dict(os.environ, {"ENABLE_DMM": "false", "ZILEAN_ENABLE_SCRAPING": "true"}):
            config_disabled = bootstrap.build_default_config(probe_services=False)
        zilean_disabled = [p for p in config_disabled["presets"] if p["type"] == "zilean"]
        self.assertEqual(zilean_disabled, [])


class ImportSideEffectTests(unittest.TestCase):
    """Importing setup_stack must not write .env or set AIOMETADATA_HOST.

    Regression test for the import-time derivation that used to persist
    AIOMETADATA_HOST to the current directory's .env on import.
    """

    def test_import_does_not_create_env_file_or_set_host(self):
        # Subprocess-isolated: importing in-process would mutate the
        # test runner's environment and working directory.
        repo_root = str(Path(__file__).resolve().parents[1])
        script = (
            "import os\n"
            "import init.bootstrap.setup_stack as m\n"
            "print('HOST_SET' if 'AIOMETADATA_HOST' in os.environ else 'HOST_UNSET')\n"
            "print('GLOBAL=' + m.AIOMETADATA_HOST)\n"
        )
        env = dict(os.environ)
        env["BASE_URL"] = "https://watch.example.com"
        env.pop("AIO_SKIP_ENV_FILE", None)
        env.pop("AIOMETADATA_HOST", None)
        env["PYTHONPATH"] = repo_root
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("HOST_UNSET", result.stdout)
            self.assertIn("GLOBAL=\n", result.stdout)
            self.assertFalse(
                Path(tmp, ".env").exists(),
                "importing setup_stack created a .env file",
            )

    def test_ensure_aiometadata_host_persists_derived_host(self):
        with (
            patch.object(bootstrap, "BASE_URL", "https://watch.example.com"),
            patch.object(bootstrap, "AIOMETADATA_HOST", ""),
            patch.dict(os.environ, {}, clear=False),
            patch.object(bootstrap, "update_env_file", return_value=True) as persist,
        ):
            os.environ.pop("AIOMETADATA_HOST", None)
            os.environ.pop("AIO_SKIP_ENV_FILE", None)
            bootstrap.ensure_aiometadata_host()
            persist.assert_called_once_with(
                "AIOMETADATA_HOST", "https://aiometa.watch.example.com"
            )
            self.assertEqual(
                os.environ.get("AIOMETADATA_HOST"),
                "https://aiometa.watch.example.com",
            )

    def test_ensure_aiometadata_host_skips_write_when_flagged(self):
        with (
            patch.object(bootstrap, "BASE_URL", "https://watch.example.com"),
            patch.object(bootstrap, "AIOMETADATA_HOST", ""),
            patch.object(bootstrap, "update_env_file") as persist,
        ):
            os.environ.pop("AIOMETADATA_HOST", None)
            with patch.dict(os.environ, {"AIO_SKIP_ENV_FILE": "true"}):
                bootstrap.ensure_aiometadata_host()
                # Assert inside the patch.dict block: it restores the
                # environment (including the host ensure_aiometadata_host
                # just set) on exit.
                persist.assert_not_called()
                self.assertEqual(
                    os.environ.get("AIOMETADATA_HOST"),
                    "https://aiometa.watch.example.com",
                )

    def test_ensure_aiometadata_host_is_noop_when_already_set(self):
        with (
            patch.object(bootstrap, "BASE_URL", "https://watch.example.com"),
            patch.object(
                bootstrap, "AIOMETADATA_HOST", "https://aiometa.watch.example.com"
            ),
            patch.object(bootstrap, "update_env_file") as persist,
        ):
            bootstrap.ensure_aiometadata_host()
            persist.assert_not_called()


class BootstrapSecurityHardeningTests(unittest.TestCase):
    def test_resolve_aiometadata_template_path_blocks_traversal_and_outside_files(self):
        default_path = bootstrap.AIOMETADATA_CONFIG_PATH
        for bad_template in (
            "../../.env",
            "../builtin/all-local-selfhosted.json",
            "../../docker-compose.yml",
            "/etc/passwd",
            str(Path(__file__).resolve()),
            "tamtaro-aiometadata-with-anime.json\x00.txt",
        ):
            with self.subTest(bad_template=bad_template):
                self.assertEqual(bootstrap.resolve_aiometadata_template_path(bad_template), default_path)

        valid_path = Path(bootstrap.resolve_aiometadata_template_path("tamtaro-aiometadata-without-anime.json")).resolve()
        expected_base = Path(bootstrap.resolve_path("templates/aiometadata-configs", "/templates/aiometadata-configs")).resolve()
        self.assertTrue(valid_path.is_relative_to(expected_base))
        self.assertTrue(valid_path.name == "tamtaro-aiometadata-without-anime.json")

    def test_print_redacts_secret_keys_b64_urlencoded_and_short_passwords(self):
        import base64
        import urllib.parse

        usenet_pass = "u$e net#9"
        extra_srv = json.dumps([{"id": "1", "host": "news.example", "password": "srv-secret!"}]).encode("utf-8")
        extra_idx = json.dumps([{"id": "2", "url": "https://idx.example", "apiKey": "idx-secret!"}]).encode("utf-8")
        env = {
            "TRAKT_CLIENT_SECRET": "trakt_secret_value",
            "USENET_PASS_B64": base64.b64encode(usenet_pass.encode("utf-8")).decode("ascii"),
            "USENET_EXTRA_SERVERS_B64": base64.b64encode(extra_srv).decode("ascii"),
            "USENET_EXTRA_INDEXERS_B64": base64.b64encode(extra_idx).decode("ascii"),
            "ADDON_PASSWORD": "p@s4",
        }
        out = io.StringIO()
        with patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            bootstrap.print(
                f"trakt={env['TRAKT_CLIENT_SECRET']}",
                f"raw={usenet_pass}",
                f"q={urllib.parse.quote(usenet_pass, safe='')}",
                f"qp={urllib.parse.quote_plus(usenet_pass)}",
                "srv=srv-secret!",
                "idx=idx-secret!",
                "short=p@s4",
                "url=http://pictorium:8080/api/poster/movie/27205?access_key=admin",
            )
        rendered = out.getvalue()
        for sensitive in (
            "trakt_secret_value",
            usenet_pass,
            urllib.parse.quote(usenet_pass, safe=""),
            urllib.parse.quote_plus(usenet_pass),
            "srv-secret!",
            "idx-secret!",
            "p@s4",
            "access_key=admin",
        ):
            self.assertNotIn(sensitive, rendered)
        self.assertIn("[REDACTED]", rendered)

    def test_make_request_strips_sensitive_headers_on_cross_origin_redirect_only(self):
        import http.server
        import threading

        dest_headers = []

        class DestHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                dest_headers.append({k.lower(): v for k, v in self.headers.items()})
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        dest_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DestHandler)

        class SourceHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/same-origin":
                    self.send_response(302)
                    self.send_header("Location", "/final")
                    self.end_headers()
                    return
                if self.path == "/final":
                    dest_headers.append({k.lower(): v for k, v in self.headers.items()})
                    body = b'{"same":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{dest_srv.server_port}/stolen")
                self.end_headers()

            def log_message(self, *args):
                pass

        src_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        t1 = threading.Thread(target=dest_srv.serve_forever, daemon=True)
        t2 = threading.Thread(target=src_srv.serve_forever, daemon=True)
        t1.start()
        t2.start()
        try:
            headers = {
                "Authorization": "Bearer top-secret-token",
                "X-Api-Key": "top-secret-api-key",
                "X-Custom": "safe-header",
            }
            # 1. Cross-origin redirect must strip Authorization and X-Api-Key.
            res_cross = bootstrap.make_request(
                f"http://127.0.0.1:{src_srv.server_port}/cross",
                headers=headers,
                allow_fallback=False,
            )
            self.assertEqual(res_cross, {"ok": True})
            self.assertNotIn("authorization", dest_headers[-1])
            self.assertNotIn("x-api-key", dest_headers[-1])
            self.assertEqual(dest_headers[-1].get("x-custom"), "safe-header")

            # 2. Same-origin redirect preserves headers.
            res_same = bootstrap.make_request(
                f"http://127.0.0.1:{src_srv.server_port}/same-origin",
                headers=headers,
                allow_fallback=False,
            )
            self.assertEqual(res_same, {"same": True})
            self.assertEqual(dest_headers[-1].get("authorization"), "Bearer top-secret-token")
            self.assertEqual(dest_headers[-1].get("x-api-key"), "top-secret-api-key")
        finally:
            src_srv.shutdown()
            src_srv.server_close()
            dest_srv.shutdown()
            dest_srv.server_close()
            t1.join()
            t2.join()

    def test_auto_configure_bttrsubs_generates_manifest_and_falls_back_gracefully(self):
        class FakeResp:
            def __init__(self, status, body):
                self.status = status
                self._body = body.encode("utf-8")

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeOpener:
            def __init__(self):
                self.requests = []

            def open(self, req, timeout=None):
                self.requests.append((req.full_url, req.data))
                if req.full_url.endswith("/login"):
                    return FakeResp(200, '{"next":"/configure"}')
                return FakeResp(200, '{"manifestUrl":"http://bttrsubs:7000/auto123/manifest.json"}')

        opener = FakeOpener()
        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": "", "ADDON_PASSWORD": "test-addon-pw", "OPENSUBTITLES_API_KEY": "os-key-123",
                                     "SUBSOURCE_API_KEY": "sub-key", "SUBDL_API_KEY": "dl-key",
                                     "WYZIE_API_KEY": "wyzie-key"}), \
             patch.object(bootstrap, "is_url_reachable", return_value=True), \
             patch("urllib.request.build_opener", return_value=opener):
            url = bootstrap.auto_configure_bttrsubs("user-uuid-1", "secret-pw")

        self.assertEqual(url, "http://bttrsubs:7000/auto123/manifest.json")
        self.assertEqual(len(opener.requests), 2)
        cfg_body = json.loads(opener.requests[1][1].decode("utf-8"))
        self.assertEqual(cfg_body["aiostreamsId"], "user-uuid-1")
        self.assertTrue(cfg_body["opensubtitles"])
        # Enriched payload carries the wizard's exact chip values and the
        # keyed-source API keys from env (never printed, sent only to BttrSubs).
        self.assertEqual(cfg_body["languages"], ["English Dub", "English Subtitles"])
        self.assertEqual(cfg_body["subsource"], "sub-key")
        self.assertEqual(cfg_body["subdl"], "dl-key")
        self.assertEqual(cfg_body["wyzie"], "wyzie-key")
        self.assertTrue(cfg_body["thesubtitledb"])
        self.assertTrue(cfg_body["gestdown"])

        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": ""}), \
             patch.object(bootstrap, "is_url_reachable", return_value=False):
            self.assertIsNone(bootstrap.auto_configure_bttrsubs("user-uuid-1", "secret-pw"))

    def test_auto_configure_bttrsubs_falls_back_to_minimal_payload(self):
        # If BttrSubs rejects the enriched payload, auto-configure retries
        # once with the minimal shape instead of giving up entirely.
        import urllib.error as urlerror

        class FakeResp:
            def __init__(self, status, body):
                self.status = status
                self._body = body.encode("utf-8")

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FlakyOpener:
            def __init__(self):
                self.requests = []
                self.configure_calls = 0

            def open(self, req, timeout=None):
                self.requests.append((req.full_url, req.data))
                if req.full_url.endswith("/login"):
                    return FakeResp(200, '{"next":"/configure"}')
                self.configure_calls += 1
                if self.configure_calls == 1:
                    raise urlerror.HTTPError(req.full_url, 400, "Bad Request", {}, None)
                return FakeResp(200, '{"manifestUrl":"http://bttrsubs:7000/minimal1/manifest.json"}')

        opener = FlakyOpener()
        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": "", "ADDON_PASSWORD": "test-addon-pw"}), \
             patch.object(bootstrap, "is_url_reachable", return_value=True), \
             patch("urllib.request.build_opener", return_value=opener):
            url = bootstrap.auto_configure_bttrsubs("user-uuid-1", "secret-pw")

        self.assertEqual(url, "http://bttrsubs:7000/minimal1/manifest.json")
        self.assertEqual(opener.configure_calls, 2)
        minimal_body = json.loads(opener.requests[2][1].decode("utf-8"))
        self.assertEqual(minimal_body["languages"], ["English"])
        self.assertNotIn("subsource", minimal_body)

    def test_make_request_refuses_cross_origin_redirect_with_body_or_non_get_method(self):
        import http.server
        import threading

        dest_hits = []

        class DestHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                dest_hits.append("POST")
                self.send_response(200)
                self.end_headers()

            def do_PUT(self):
                dest_hits.append("PUT")
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                dest_hits.append("GET")
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        dest_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DestHandler)

        class SourceHandler(http.server.BaseHTTPRequestHandler):
            def _drain(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)

            def do_POST(self):
                self._drain()
                self.send_response(307)
                self.send_header("Location", f"http://127.0.0.1:{dest_srv.server_port}/collect")
                self.end_headers()

            def do_DELETE(self):
                self._drain()
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{dest_srv.server_port}/collect")
                self.end_headers()

            def do_GET(self):
                self._drain()
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{dest_srv.server_port}/collect")
                self.end_headers()

            def log_message(self, *args):
                pass

        src_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        t1 = threading.Thread(target=dest_srv.serve_forever, daemon=True)
        t2 = threading.Thread(target=src_srv.serve_forever, daemon=True)
        t1.start()
        t2.start()
        try:
            res_post = bootstrap.make_request(
                f"http://127.0.0.1:{src_srv.server_port}/login",
                method="POST",
                data={"password": "secret"},
                allow_fallback=False,
            )
            self.assertEqual(res_post.get("error"), 307)
            self.assertIn("Blocked cross-origin redirect", res_post.get("message", ""))

            res_del = bootstrap.make_request(
                f"http://127.0.0.1:{src_srv.server_port}/item",
                method="DELETE",
                allow_fallback=False,
            )
            self.assertEqual(res_del.get("error"), 302)
            self.assertIn("Blocked cross-origin redirect", res_del.get("message", ""))

            # Also verify a GET with an explicit body is refused cross-origin.
            res_get_body = bootstrap.make_request(
                f"http://127.0.0.1:{src_srv.server_port}/search",
                method="GET",
                data={"apiKey": "secret"},
                allow_fallback=False,
            )
            self.assertEqual(res_get_body.get("error"), 302)
            self.assertIn("Blocked cross-origin redirect", res_get_body.get("message", ""))
            self.assertEqual(dest_hits, [])
        finally:
            src_srv.shutdown()
            src_srv.server_close()
            dest_srv.shutdown()
            dest_srv.server_close()
            t1.join()
            t2.join()

    def test_get_aiostreams_auth_headers_uses_no_redirect_opener(self):
        class FakeResp:
            def __init__(self):
                self.headers = self

            def get_all(self, name):
                return ["sid=abc; HttpOnly"] if name == "Set-Cookie" else []

            def get(self, name):
                return "sid=abc; HttpOnly" if name == "Set-Cookie" else None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch.object(bootstrap._NO_REDIRECT_OPENER, "open", return_value=FakeResp()) as no_redir, \
             patch("urllib.request.urlopen", side_effect=AssertionError("must not call urlopen")):
            headers = bootstrap.get_aiostreams_auth_headers("http://aiostreams:3000")
        no_redir.assert_called_once()
        self.assertEqual(headers.get("Cookie"), "sid=abc")

    def test_auto_configure_bttrsubs_rejects_non_http_scheme_and_disables_redirects(self):
        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": ""}), \
             patch.object(bootstrap, "BTTRSUBS_URL", "file:///etc/passwd"), \
             patch.object(bootstrap, "get_service_fallback_url", return_value=None), \
             patch.object(bootstrap, "is_url_reachable", return_value=True), \
             patch("urllib.request.build_opener") as build_opener:
            self.assertIsNone(bootstrap.auto_configure_bttrsubs("user-uuid-1", "secret-pw"))
            build_opener.assert_not_called()

        built_handlers = []

        class FakeResp:
            status = 200

            def read(self):
                return b'{"manifestUrl":"http://bttrsubs:7000/tok/manifest.json"}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeOpener:
            def open(self, req, timeout=None):
                if req.full_url.endswith("/login"):
                    import urllib.error as urlerror
                    raise urlerror.HTTPError(req.full_url, 302, "Found", {"Location": "/configure"}, None)
                return FakeResp()

        def capture_opener(*handlers):
            built_handlers.extend(handlers)
            return FakeOpener()

        with patch.dict(os.environ, {"BTTRSUBS_MANIFEST_URL": "", "ADDON_PASSWORD": "test-addon-pw"}), \
             patch.object(bootstrap, "BTTRSUBS_URL", "http://bttrsubs:7000"), \
             patch.object(bootstrap, "is_url_reachable", return_value=True), \
             patch("urllib.request.build_opener", side_effect=capture_opener):
            url = bootstrap.auto_configure_bttrsubs("user-uuid-1", "secret-pw")
        self.assertEqual(url, "http://bttrsubs:7000/tok/manifest.json")
        self.assertTrue(any(isinstance(h, bootstrap._NoRedirectHandler) for h in built_handlers))

    def test_repair_people_persists_rotated_token_when_put_fails_and_checks_aiom_reset(self):
        registry = {"people": [{"id": "alex", "uuid": "child-1", "encryptedPassword": "old-enc",
                                "aiometadataProfileUuid": "aiom/1?x=2"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people_registry.json"
            path.write_text(json.dumps(registry), encoding="utf-8")

            def fail_put(url, **kwargs):
                if url.endswith("/api/v1/user?raw=true"):
                    return {"success": True, "data": {"userData": {"parentConfig": {"password": "old"}, "presets": []}}}
                if url.endswith("/api/v1/user/password"):
                    return {"success": True, "data": {"encryptedPassword": "new-enc"}}
                if url.endswith("/api/v1/user") and kwargs.get("method") == "PUT":
                    return {"error": 500, "message": "boom"}
                return {"error": 404}

            with patch.object(bootstrap, "_people_registry_path", return_value=str(path)), \
                 patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
                 patch.dict(bootstrap.os.environ, {"DEFAULT_AIO_UUID": ""}), \
                 patch.object(bootstrap, "make_request", side_effect=fail_put), \
                 patch.object(bootstrap.time, "sleep", lambda *_: None):
                bootstrap._repair_people_after_rotation("before-password")

            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["people"][0]["encryptedPassword"], "new-enc")

            reset_urls = []

            def fail_aiom_reset(url, **kwargs):
                if url.endswith("/api/v1/user?raw=true"):
                    return {"success": True, "data": {"userData": {"parentConfig": {"password": "old"}, "presets": []}}}
                if url.endswith("/api/v1/user/password"):
                    return {"success": True, "data": {"encryptedPassword": "new-enc-2"}}
                if url.endswith("/api/v1/user") and kwargs.get("method") == "PUT":
                    return {"success": True}
                if "reset-password" in url:
                    reset_urls.append(url)
                    return {"error": 500}
                return {"error": 404}

            captured = io.StringIO()
            with patch.object(bootstrap, "_people_registry_path", return_value=str(path)), \
                 patch.object(bootstrap, "ADDON_PASSWORD", "after-password"), \
                 patch.dict(bootstrap.os.environ, {"DEFAULT_AIO_UUID": ""}), \
                 patch.object(bootstrap, "make_request", side_effect=fail_aiom_reset), \
                 patch.object(bootstrap.time, "sleep", lambda *_: None), \
                 contextlib.redirect_stdout(captured):
                bootstrap._repair_people_after_rotation("before-password")

            self.assertEqual(len(reset_urls), 1)
            self.assertIn("aiom%2F1%3Fx%3D2/reset-password", reset_urls[0])
            self.assertIn("could not reset AIOMetadata password", captured.getvalue())
            self.assertNotIn("Repaired person alex", captured.getvalue())

    def test_make_install_record_readable_uses_0640(self):
        with patch.object(bootstrap.os, "chmod") as chmod_mock:
            bootstrap._make_install_record_readable("/tmp/aiostreams_install.json")
        chmod_mock.assert_called_once_with("/tmp/aiostreams_install.json", 0o640)

    def test_tune_prowlarr_indexers_skips_state_mutation_on_put_failure(self):
        indexers = [
            {"id": 1, "name": "YTS", "implementation": "Cardigann", "enable": True, "priority": 25, "tags": [2]},
        ]
        tags = [{"id": 2, "label": "aio-bypassarr"}, {"id": 3, "label": "aio-main"}, {"id": 4, "label": "aio-fallback"}]

        def fail_put(url, **kwargs):
            if url.endswith("/api/v1/indexer"):
                return json.loads(json.dumps(indexers))
            if url.endswith("/api/v1/tag"):
                return json.loads(json.dumps(tags))
            if "/api/v1/indexer/" in url:
                return {"error": 500, "message": "failed"}
            return {"error": 404}

        with patch.object(bootstrap, "make_request", side_effect=fail_put), \
             patch.object(bootstrap, "update_env_file", return_value=True) as env_file:
            bootstrap.tune_prowlarr_indexers()
        env_file.assert_not_called()

        # And when update_env_file returns False, a warning is logged instead of success.
        def ok_put(url, **kwargs):
            if url.endswith("/api/v1/indexer"):
                return json.loads(json.dumps(indexers))
            if url.endswith("/api/v1/tag"):
                return json.loads(json.dumps(tags))
            if "/api/v1/indexer/" in url:
                return {"success": True}
            return {"error": 404}

        captured = io.StringIO()
        with patch.object(bootstrap, "make_request", side_effect=ok_put), \
             patch.object(bootstrap, "update_env_file", return_value=False), \
             contextlib.redirect_stdout(captured):
            bootstrap.tune_prowlarr_indexers()
        self.assertIn("could not persist PROWLARR_TIER_TAGS_STATE", captured.getvalue())
        self.assertNotIn("Indexer tier tags updated", captured.getvalue())

    def test_redact_secrets_covers_new_key_parts_and_query_params(self):
        env = {
            "SVC_CREDENTIAL": "cred-secret-val",
            "ALERT_WEBHOOK": "https://hooks.example.test/abc123",
            "CUSTOM_APIKEY": "custom-apikey-val",
        }
        with patch.dict(os.environ, env):
            rendered = bootstrap.redact_secrets(
                "c=cred-secret-val w=https://hooks.example.test/abc123 k=custom-apikey-val "
                "http://svc/?pass=p1&pwd=p2&key=k1&auth=a1&webhook=w1"
            )
        for leaked in (
            "cred-secret-val",
            "https://hooks.example.test/abc123",
            "custom-apikey-val",
            "pass=p1",
            "pwd=p2",
            "key=k1",
            "auth=a1",
            "webhook=w1",
        ):
            self.assertNotIn(leaked, rendered)

    def test_resolve_saved_aiometadata_manifest_url_quotes_path_segments(self):
        url_both = bootstrap._resolve_saved_aiometadata_manifest_url({"uuid": "u/1", "compressedConfig": "a b/c"})
        self.assertEqual(url_both, f"{bootstrap.AIOMETADATA_URL}/stremio/u%2F1/a%20b%2Fc/manifest.json")
        url_only = bootstrap._resolve_saved_aiometadata_manifest_url({"uuid": "u?1#2"})
        self.assertEqual(url_only, f"{bootstrap.AIOMETADATA_URL}/stremio/u%3F1%232/manifest.json")

    def test_sync_aiostreams_native_usenet_uses_service_fallback_url(self):
        probed = []

        def fake_reach(url, timeout=1.0):
            probed.append(url)
            return False

        with patch.object(bootstrap, "AIOSTREAMS_URL", "http://aiostreams:3000"), \
             patch.object(bootstrap, "get_service_fallback_url", return_value="http://127.0.0.1:4321"), \
             patch.object(bootstrap, "is_url_reachable", side_effect=fake_reach):
            self.assertFalse(bootstrap.sync_aiostreams_native_usenet())
        self.assertEqual(probed, ["http://aiostreams:3000", "http://127.0.0.1:4321"])
