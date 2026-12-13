import io
import json
import os
os.environ["AIO_SKIP_ENV_FILE"] = "true"
import contextlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "bootstrap", Path(__file__).resolve().parents[1] / "init/bootstrap/setup_stack.py")
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)

ANIME_PRESET_TYPES = ("anime-tosho-new", "tsukihime", "neko-bt")


def enabled_anime_presets(config):
    return {p["type"] for p in config.get("presets", [])
            if p.get("type") in ANIME_PRESET_TYPES and p.get("enabled")}


class RepushConfigTests(unittest.TestCase):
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

    def test_push_config_only_runs_only_the_push(self):
        mocks = self._full_setup_mocks()
        with contextlib.ExitStack() as stack:
            patched = [stack.enter_context(m) for m in mocks]
            (wait_aiostreams, configure, wait_prowlarr, _auth, _flaresolverr,
             _indexers, _tune, _usenet_indexer, usenet_sync, metadata, diagnostics) = patched
            self.assertEqual(bootstrap.main(["--push-config-only"]), 0)
            configure.assert_called_once_with()
            wait_aiostreams.assert_called_once()
            wait_prowlarr.assert_not_called()
            usenet_sync.assert_not_called()
            metadata.assert_not_called()
            diagnostics.assert_not_called()

    def test_push_config_only_refuses_when_aiostreams_is_down(self):
        with patch.object(bootstrap, "wait_for_aiostreams", return_value=False), \
                patch.object(bootstrap, "setup_aiostreams_default_user") as configure:
            self.assertEqual(bootstrap.main(["--push-config-only"]), 1)
            configure.assert_not_called()

    def test_push_config_only_fails_when_profile_is_not_provisioned(self):
        with patch.object(bootstrap, "wait_for_aiostreams", return_value=True), \
                patch.object(bootstrap, "setup_aiostreams_default_user", return_value={}) as configure:
            self.assertEqual(bootstrap.main(["--push-config-only"]), 1)
            configure.assert_called_once_with()

    def test_main_without_flag_runs_full_setup(self):
        # Negative control: the flag is what selects the push-only path.
        mocks = self._full_setup_mocks()
        with contextlib.ExitStack() as stack:
            patched = [stack.enter_context(m) for m in mocks]
            (wait_aiostreams, configure, wait_prowlarr, _auth, _flaresolverr,
             _indexers, _tune, _usenet_indexer, usenet_sync, metadata, diagnostics) = patched
            self.assertEqual(bootstrap.main([]), 0)
            configure.assert_called_once()
            wait_prowlarr.assert_called_once()
            usenet_sync.assert_called_once()
            metadata.assert_called_once()
            diagnostics.assert_called_once()

    def _build(self, mode, template, anime, realdebrid=False):
        env = {"STREAMING_MODE": mode, "AIOMETADATA_TEMPLATE": template,
               "ENABLE_ANIME_SOURCES": anime}
        with contextlib.redirect_stdout(io.StringIO()):
            with patch.dict(os.environ, env, clear=False):
                with patch.object(bootstrap, "REALDEBRID_API_KEY", "fixture" if realdebrid else ""):
                    return bootstrap.build_default_config(probe_services=False)

    def test_sources_debrid_only_builds_debrid_with_usenet_failover(self):
        config = self._build("debrid", "tamtaro-aiometadata-with-anime.json", "false", realdebrid=True)
        self.assertEqual(config["failover"]["contentTypes"], ["debrid", "usenet"])
        self.assertEqual(config["cacheAndPlay"]["streamTypes"], ["torrent", "usenet"])
        self.assertIn("dynamicAddonFetching", config)

    def test_sources_usenet_only_builds_usenet_only(self):
        config = self._build("usenet", "usenet-only.json", "false", realdebrid=True)
        self.assertEqual(config["failover"]["contentTypes"], ["usenet"])
        self.assertEqual(config["cacheAndPlay"]["streamTypes"], ["usenet"])
        self.assertNotIn("dynamicAddonFetching", config)

    def test_sources_hybrid_builds_debrid_with_usenet_failover(self):
        config = self._build("hybrid", "tamtaro-aiometadata-with-anime.json", "false", realdebrid=True)
        self.assertEqual(config["failover"]["contentTypes"], ["debrid", "usenet"])
        self.assertIn("dynamicAddonFetching", config)

    def test_anime_toggle_enables_anime_presets_in_usenet_only(self):
        off = self._build("usenet", "usenet-only.json", "false", realdebrid=True)
        on = self._build("usenet", "usenet-only.json", "true", realdebrid=True)
        self.assertEqual(enabled_anime_presets(off), set())
        self.assertEqual(enabled_anime_presets(on), set(ANIME_PRESET_TYPES))

    def test_anime_toggle_has_no_effect_without_debrid_services(self):
        # The anime scrapers are debrid-backed: with no debrid key saved
        # there is nothing for them to fetch through, so they stay off.
        config = self._build("usenet", "usenet-only.json", "true", realdebrid=False)
        self.assertEqual(enabled_anime_presets(config), set())

    def test_anime_template_is_authoritative_for_tamtaro(self):
        # The template decides the anime variant (the Tamtaro templates
        # are the with/without-anime pair, our addons on Tamtaro's
        # structure): with-anime turns the presets on even with the flag
        # off, and without-anime turns them off when the flag is off.
        # The toggle keeps template and flag in agreement, so the two
        # never disagree in practice.
        config = self._build("debrid", "tamtaro-aiometadata-with-anime.json", "false", realdebrid=True)
        self.assertEqual(enabled_anime_presets(config), set(ANIME_PRESET_TYPES))
        config = self._build("debrid", "tamtaro-aiometadata-with-anime.json", "true", realdebrid=True)
        self.assertEqual(enabled_anime_presets(config), set(ANIME_PRESET_TYPES))
        config = self._build("debrid", "tamtaro-aiometadata-without-anime.json", "false", realdebrid=True)
        self.assertEqual(enabled_anime_presets(config), set())
        config = self._build("debrid", "tamtaro-aiometadata-without-anime.json", "true", realdebrid=True)
        self.assertEqual(enabled_anime_presets(config), set(ANIME_PRESET_TYPES))
        config = self._build("debrid", "grabberhawk-aiometadata-config.json", "false", realdebrid=True)
        self.assertEqual(enabled_anime_presets(config), set())

    def test_anime_flag_unset_leaves_template_in_charge(self):
        # With ENABLE_ANIME_SOURCES unset, the template decides: with-anime
        # enables the presets and without-anime leaves them off, so
        # existing installs that never touched the toggle keep the
        # template's meaning.
        for template, expected in (
            ("tamtaro-aiometadata-with-anime.json", set(ANIME_PRESET_TYPES)),
            ("tamtaro-aiometadata-without-anime.json", set()),
        ):
            env = {"STREAMING_MODE": "debrid", "AIOMETADATA_TEMPLATE": template}
            with contextlib.redirect_stdout(io.StringIO()):
                with patch.dict(os.environ, env, clear=False):
                    os.environ.pop("ENABLE_ANIME_SOURCES", None)
                    with patch.object(bootstrap, "REALDEBRID_API_KEY", "fixture"):
                        config = bootstrap.build_default_config(probe_services=False)
            self.assertEqual(enabled_anime_presets(config), expected)

    @staticmethod
    def _isolated_makedirs_patch():
        real_makedirs = os.makedirs

        def _isolated_makedirs(path, *args, **kwargs):
            if str(path).replace(os.sep, "/").startswith("/data"):
                raise OSError("isolated unit test")
            return real_makedirs(path, *args, **kwargs)

        return patch.object(bootstrap.os, "makedirs", side_effect=_isolated_makedirs)

    def test_push_config_only_preserves_saved_aiometadata_preset_and_player_profiles(self):
        saved_manifest = "http://aiometadata:4005/stremio/profile-1/compressed/manifest.json"
        saved_user = {
            "jellyfin": {"ownerName": "Owner"},
            "profiles": [{"id": "guest", "hidden": True}],
            "presets": [{
                "type": "custom",
                "instanceId": "aiometadata-local",
                "enabled": True,
                "options": {"name": "AIOMetadata (Local)", "manifestUrl": saved_manifest},
            }],
        }
        pushed_configs = []

        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/status"):
                return {"status": "ok"}
            if url.endswith("/api/v1/user") and method == "GET":
                return {"success": True}
            if url.endswith("/api/v1/user?raw=true") and method == "GET":
                return {"success": True, "data": {"userData": saved_user}}
            if url.endswith("/api/v1/user") and method == "PUT":
                pushed_configs.append(data["config"])
                return {"success": True}
            if url.endswith("/api/v1/profiles") and method == "GET":
                return {"data": {"profiles": [{"uuid": "u-1", "id": 1, "alias": "local"}]}}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "aiostreams_install.json").write_text(
                json.dumps({"uuid": "u-1", "encrypted_password": "enc-1"}), encoding="utf-8"
            )
            with patch.dict(os.environ, {"AIOMETADATA_PROFILE_UUID": ""}, clear=False), \
                    patch.object(bootstrap, "ADDON_PASSWORD", "test-password"), \
                    patch.object(bootstrap, "DATA_AIOSTREAMS", tmp), \
                    self._isolated_makedirs_patch(), \
                    patch.object(bootstrap, "make_request", side_effect=fake_request), \
                    patch.object(bootstrap, "update_env_file", return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bootstrap.main(["--push-config-only"]), 0)

        self.assertEqual(len(pushed_configs), 1)
        aiom_preset = next(
            (p for p in pushed_configs[0]["presets"] if p.get("instanceId") == "aiometadata-local"),
            None,
        )
        self.assertIsNotNone(aiom_preset)
        self.assertTrue(aiom_preset["enabled"])
        self.assertEqual(aiom_preset["options"]["manifestUrl"], saved_manifest)
        self.assertEqual(pushed_configs[0]["jellyfin"], {"ownerName": "Owner"})
        self.assertEqual(pushed_configs[0]["profiles"], [{"id": "guest", "hidden": True}])

    def test_push_config_only_restores_aiometadata_from_profile_uuid_when_missing_from_user_data(self):
        saved_user = {"presets": []}
        pushed_configs = []

        def fake_request(url, method="GET", data=None, headers=None, timeout=None):
            if url.endswith("/api/v1/status"):
                return {"status": "ok"}
            if url.endswith("/api/v1/user") and method == "GET":
                return {"success": True}
            if url.endswith("/api/v1/user?raw=true") and method == "GET":
                return {"success": True, "data": {"userData": saved_user}}
            if url.endswith("/api/v1/user") and method == "PUT":
                pushed_configs.append(data["config"])
                return {"success": True}
            if url.endswith("/api/v1/profiles") and method == "GET":
                return {"data": {"profiles": [{"uuid": "u-1", "id": 1, "alias": "local"}]}}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "aiostreams_install.json").write_text(
                json.dumps({"uuid": "u-1", "encrypted_password": "enc-1"}), encoding="utf-8"
            )
            with patch.dict(os.environ, {
                        "AIOMETADATA_PROFILE_UUID": "uuid-from-env",
                        "AIOMETADATA_URL": "http://aiometadata:4005",
                    }, clear=False), \
                    patch.object(bootstrap, "ADDON_PASSWORD", "test-password"), \
                    patch.object(bootstrap, "DATA_AIOSTREAMS", tmp), \
                    self._isolated_makedirs_patch(), \
                    patch.object(bootstrap, "make_request", side_effect=fake_request), \
                    patch.object(bootstrap, "update_env_file", return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bootstrap.main(["--push-config-only"]), 0)

        aiom_preset = next(
            (p for p in pushed_configs[0]["presets"] if p.get("instanceId") == "aiometadata-local"),
            None,
        )
        self.assertIsNotNone(aiom_preset)
        self.assertEqual(
            aiom_preset["options"]["manifestUrl"],
            "http://aiometadata:4005/stremio/uuid-from-env/manifest.json",
        )

    def test_push_config_only_omits_aiometadata_when_offline_or_unconfigured(self):
        with patch.dict(os.environ, {"AIOMETADATA_PROFILE_UUID": "uuid-offline", "AIO_AIOMETADATA_PROBE_ATTEMPTS": "1"}, clear=False), \
                patch.object(bootstrap, "is_url_reachable",
                             side_effect=lambda url, timeout=1.0: "aiometadata" not in url), \
                contextlib.redirect_stdout(io.StringIO()):
            offline_cfg = bootstrap.build_default_config(probe_services=True)
        self.assertFalse(any(p.get("instanceId") == "aiometadata-local" for p in offline_cfg["presets"]))

        with patch.dict(os.environ, {"AIOMETADATA_PROFILE_UUID": ""}, clear=False), \
                contextlib.redirect_stdout(io.StringIO()):
            unconfigured_cfg = bootstrap.build_default_config(probe_services=False)
        self.assertFalse(any(p.get("instanceId") == "aiometadata-local" for p in unconfigured_cfg["presets"]))


if __name__ == "__main__":
    unittest.main()
