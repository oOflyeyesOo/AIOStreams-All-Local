"""Tests for the feature batch 4 controls (portal env vars -> AIOStreams config).

Verifies the builder overrides in build_default_config() for:
- Live TV (AIO_LIVE_TV_ENABLED, AIO_LIVE_TV_M3U_URL, AIO_LIVE_TV_XMLTV_URL,
  AIO_LIVE_TV_XTREAM_SERVER / _USERNAME / _PASSWORD): appends the upstream
  builtin m3u / xtream presets, or nothing when disabled or invalid.
- precacheFailover (AIO_PRECACHE_FAILOVER; upstream default false).

Upstream references (verified 2026-12-06 against the AIOStreams main branch):
- packages/core/src/presets/m3u.ts: ID 'm3u', BUILTIN; options playlist
  (url, required), guides (comma-separated string, optional), plus the
  baseOptions name/timeout/resources (url filtered out). generateAddons
  requires an http(s) playlist, splits guides on /[\\s,]+/, and encodes
  {url, guides?} into the manifest URL. SUPPORTED_STREAM_TYPES [live].
- packages/core/src/presets/xtream.ts: ID 'xtream', BUILTIN; options login
  (endpoint, required) with subOptions server (url), username, password.
  generateAddons requires all three and an http(s) server. Xtream lives in
  the same place as M3U (both are presets in the config's presets array).
- packages/core/src/db/schemas.ts: precacheFailover is a boolean on the
  failover object, "Default false".
- aiostreams.org/configuration/environment-variables: USENET_PAR2_REBUILD
  (Par2 Rebuild, boolean, default false) is a runtime setting of the
  AIOStreams service, not a user-config key, so the builder does not touch
  it; it is covered by the portal/compose tests below instead.

The iptv-org preset URLs used in the portal are verified separately: each
one returned HTTP 200 from iptv-org.github.io on 2026-12-06 (index,
countries us/uk/ca/au/de, categories news/sports/movies, languages eng).
"""
import copy
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import init.bootstrap.setup_stack as bootstrap


BATCH4_VARS = (
    "AIO_LIVE_TV_ENABLED",
    "AIO_LIVE_TV_M3U_URL",
    "AIO_LIVE_TV_XMLTV_URL",
    "AIO_LIVE_TV_XTREAM_SERVER",
    "AIO_LIVE_TV_XTREAM_USERNAME",
    "AIO_LIVE_TV_XTREAM_PASSWORD",
    "AIO_PRECACHE_FAILOVER",
)

LIVE_TEMPLATE = (
    Path(__file__).resolve().parents[1]
    / "templates" / "builtin" / "all-local-selfhosted.json"
)

ROOT = Path(__file__).resolve().parents[1]

PRESET_M3U_URL = "https://iptv-org.github.io/iptv/countries/us.m3u"
CUSTOM_M3U_URL = "https://example.com/custom.m3u"
GUIDE_URL = "https://example.com/guide.xml"


def live_config():
    """The live template's config dict, as build_default_config would load it."""
    with open(LIVE_TEMPLATE, encoding="utf-8") as handle:
        return copy.deepcopy(json.load(handle)["config"])


def find_preset(config, instance_id):
    for preset in config.get("presets", []):
        if preset.get("instanceId") == instance_id:
            return preset
    return None


class FeatureBatch4Tests(unittest.TestCase):
    def setUp(self):
        self.orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)

    def batch4_config(self, settings=None, base_config=None):
        for key in BATCH4_VARS:
            os.environ.pop(key, None)
        for key, value in (settings or {}).items():
            os.environ[key] = value
        with patch.object(bootstrap, "TMDB_API_KEY", "fixture-tmdb"), \
             patch.object(bootstrap, "load_env_file"), \
             patch.dict(os.environ, {"TMDB_API_KEY": "fixture-tmdb"}), \
             patch.object(bootstrap, "make_request", return_value={}):
            return bootstrap.build_default_config(
                probe_services=False, base_config=base_config)

    def test_defaults_add_nothing(self):
        # A fresh install that never saves via the portal behaves the way
        # the UI shows: Live TV off, no live presets, and failover without
        # pre-cache failover (the upstream default, false).
        config = self.batch4_config()
        self.assertIsNone(find_preset(config, "live-tv-m3u"))
        self.assertIsNone(find_preset(config, "live-tv-xtream"))
        self.assertFalse(config["failover"]["precacheFailover"])
        # The parallel cap (2) and maxAttempts (3) are untouched.
        self.assertEqual(config["failover"]["parallel"], 2)
        self.assertEqual(config["failover"]["maxAttempts"], 3)

    def test_live_tv_preset_url(self):
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": PRESET_M3U_URL,
        })
        preset = find_preset(config, "live-tv-m3u")
        self.assertEqual(preset, {
            "type": "m3u",
            "instanceId": "live-tv-m3u",
            "enabled": True,
            "options": {
                "name": "Live TV (M3U)",
                "playlist": PRESET_M3U_URL,
                "timeout": 4000,
                "resources": ["catalog", "meta", "stream"],
            },
        })
        # No Xtream login was given, so no Xtream preset is added.
        self.assertIsNone(find_preset(config, "live-tv-xtream"))

    def test_live_tv_custom_url_and_xmltv_guide(self):
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": CUSTOM_M3U_URL,
            "AIO_LIVE_TV_XMLTV_URL": GUIDE_URL,
        })
        preset = find_preset(config, "live-tv-m3u")
        self.assertEqual(preset["options"]["playlist"], CUSTOM_M3U_URL)
        self.assertEqual(preset["options"]["guides"], GUIDE_URL)

    def test_live_tv_guides_keep_only_valid_urls(self):
        # Guides are comma/space separated upstream; an invalid entry is
        # dropped instead of failing the whole preset.
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": PRESET_M3U_URL,
            "AIO_LIVE_TV_XMLTV_URL": f"{GUIDE_URL}, not-a-url, https://example.com/other.xml",
        })
        preset = find_preset(config, "live-tv-m3u")
        self.assertEqual(
            preset["options"]["guides"],
            f"{GUIDE_URL}, https://example.com/other.xml")

    def test_live_tv_invalid_playlist_adds_nothing(self):
        # A non-http(s) playlist, garbage, or a blank URL means "no source":
        # the builder adds nothing instead of writing a preset upstream
        # would reject (generateAddons throws on a non-http playlist).
        for url in ("ftp://example.com/list.m3u", "not-a-url", "", "   "):
            with self.subTest(url=url):
                config = self.batch4_config({
                    "AIO_LIVE_TV_ENABLED": "true",
                    "AIO_LIVE_TV_M3U_URL": url,
                })
                self.assertIsNone(find_preset(config, "live-tv-m3u"))

    def test_live_tv_disabled_adds_nothing(self):
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "false",
            "AIO_LIVE_TV_M3U_URL": PRESET_M3U_URL,
        })
        self.assertIsNone(find_preset(config, "live-tv-m3u"))
        self.assertIsNone(find_preset(config, "live-tv-xtream"))

    def test_live_tv_xtream_login(self):
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_XTREAM_SERVER": "http://provider.example.test:8080",
            "AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user",
            "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-pass",
        })
        preset = find_preset(config, "live-tv-xtream")
        self.assertEqual(preset, {
            "type": "xtream",
            "instanceId": "live-tv-xtream",
            "enabled": True,
            "options": {
                "name": "Live TV (Xtream)",
                "login": {
                    "server": "http://provider.example.test:8080",
                    "username": "xtream-user",
                    "password": "xtream-pass",
                },
                "timeout": 4000,
                "resources": ["catalog", "meta", "stream"],
            },
        })
        # No M3U source was given, so no M3U preset is added.
        self.assertIsNone(find_preset(config, "live-tv-m3u"))

    def test_live_tv_xtream_incomplete_login_adds_nothing(self):
        # Upstream requires all three login fields and an http(s) server;
        # a partial login is dropped instead of written.
        for settings in (
                {"AIO_LIVE_TV_XTREAM_SERVER": "http://provider.example.test:8080",
                 "AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user"},
                {"AIO_LIVE_TV_XTREAM_SERVER": "http://provider.example.test:8080",
                 "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-pass"},
                {"AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user",
                 "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-pass"},
                {"AIO_LIVE_TV_XTREAM_SERVER": "ftp://provider.example.test:8080",
                 "AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user",
                 "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-pass"},
        ):
            with self.subTest(settings=settings):
                config = self.batch4_config(
                    {"AIO_LIVE_TV_ENABLED": "true", **settings})
                self.assertIsNone(find_preset(config, "live-tv-xtream"))

    def test_live_tv_m3u_and_xtream_together(self):
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": PRESET_M3U_URL,
            "AIO_LIVE_TV_XTREAM_SERVER": "http://provider.example.test:8080",
            "AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user",
            "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-pass",
        })
        self.assertIsNotNone(find_preset(config, "live-tv-m3u"))
        self.assertIsNotNone(find_preset(config, "live-tv-xtream"))

    def test_live_tv_disabled_removes_stale_managed_presets(self):
        # The config is rebuilt from the template on each push, so turning
        # Live TV off must drop presets a previous push added.
        base = live_config()
        base["presets"] = [
            {"type": "m3u", "instanceId": "live-tv-m3u", "enabled": True,
             "options": {"name": "Live TV (M3U)", "playlist": PRESET_M3U_URL}},
            {"type": "xtream", "instanceId": "live-tv-xtream", "enabled": True,
             "options": {"name": "Live TV (Xtream)", "login": {}}},
            {"type": "some-other-addon", "instanceId": "keep-me", "enabled": True,
             "options": {"name": "Keep"}},
        ]
        config = self.batch4_config(base_config=base)
        self.assertIsNone(find_preset(config, "live-tv-m3u"))
        self.assertIsNone(find_preset(config, "live-tv-xtream"))
        self.assertIsNotNone(find_preset(config, "keep-me"))

    def test_live_tv_enabled_updates_managed_preset_in_place(self):
        base = live_config()
        base["presets"] = [
            {"type": "m3u", "instanceId": "live-tv-m3u", "enabled": True,
             "options": {"name": "Live TV (M3U)", "playlist": CUSTOM_M3U_URL}},
        ]
        config = self.batch4_config({
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": PRESET_M3U_URL,
        }, base_config=base)
        matches = [p for p in config["presets"]
                   if p.get("instanceId") == "live-tv-m3u"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["options"]["playlist"], PRESET_M3U_URL)

    def test_precache_failover(self):
        config = self.batch4_config({"AIO_PRECACHE_FAILOVER": "true"})
        self.assertTrue(config["failover"]["precacheFailover"])
        config = self.batch4_config({"AIO_PRECACHE_FAILOVER": " TRUE "})
        self.assertTrue(config["failover"]["precacheFailover"])
        config = self.batch4_config({"AIO_PRECACHE_FAILOVER": "bogus"})
        self.assertFalse(config["failover"]["precacheFailover"])
        config = self.batch4_config({"AIO_PRECACHE_FAILOVER": "false"})
        self.assertFalse(config["failover"]["precacheFailover"])


class FeatureBatch4PlumbingTests(unittest.TestCase):
    """The PAR2 toggle is a runtime setting of the AIOStreams service, not
    a user-config key, so it reaches the container through the compose
    environment — not the builder. These tests pin that plumbing: the key
    is documented in .env.example and passed to the aiostreams service in
    every compose file that defines it (plus the all-in-one outer
    passthrough, so the inner stack sees it too)."""

    def _service_env_block(self, path, service):
        text = (ROOT / path).read_text(encoding="utf-8")
        lines = text.splitlines()
        start = next(i for i, line in enumerate(lines)
                     if line == f"  {service}:")
        block = []
        for line in lines[start + 1:]:
            # Service bodies are indented 4+ spaces; a sibling service or
            # top-level key is indented 2 or 0.
            if line and not line.startswith(("    ", "\t")):
                break
            block.append(line)
        return "\n".join(block)

    def test_env_example_documents_batch4_keys(self):
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        for key in (
                "AIO_LIVE_TV_ENABLED", "AIO_LIVE_TV_M3U_URL",
                "AIO_LIVE_TV_XMLTV_URL", "AIO_LIVE_TV_XTREAM_SERVER",
                "AIO_LIVE_TV_XTREAM_USERNAME", "AIO_LIVE_TV_XTREAM_PASSWORD",
                "USENET_PAR2_REBUILD", "AIO_PRECACHE_FAILOVER"):
            with self.subTest(key=key):
                self.assertIn(key, example)

    def test_par2_rebuild_reaches_aiostreams_service(self):
        for path, expected in (
                ("docker-compose.yml",
                 "USENET_PAR2_REBUILD=${USENET_PAR2_REBUILD:-false}"),
                ("compose.manager.yml",
                 "USENET_PAR2_REBUILD=${USENET_PAR2_REBUILD:-false}")):
            with self.subTest(path=path):
                block = self._service_env_block(path, "aiostreams")
                self.assertIn(expected, block)

    def test_par2_rebuild_passes_through_all_in_one_outer(self):
        text = (ROOT / "docker-compose.aio.yml").read_text(encoding="utf-8")
        self.assertIn("USENET_PAR2_REBUILD=${USENET_PAR2_REBUILD:-}", text)

    def test_portal_offers_the_iptv_org_preset_urls(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        for url in (
                "https://iptv-org.github.io/iptv/index.m3u",
                "https://iptv-org.github.io/iptv/countries/us.m3u",
                "https://iptv-org.github.io/iptv/countries/uk.m3u",
                "https://iptv-org.github.io/iptv/countries/ca.m3u",
                "https://iptv-org.github.io/iptv/countries/au.m3u",
                "https://iptv-org.github.io/iptv/countries/de.m3u",
                "https://iptv-org.github.io/iptv/categories/news.m3u",
                "https://iptv-org.github.io/iptv/categories/sports.m3u",
                "https://iptv-org.github.io/iptv/categories/movies.m3u",
                "https://iptv-org.github.io/iptv/languages/eng.m3u"):
            with self.subTest(url=url):
                self.assertIn(url, html)
        # The portal's JS preset list must match the options it offers.
        app_js = (ROOT / "assets" / "app.js").read_text(encoding="utf-8")
        for url in (
                "https://iptv-org.github.io/iptv/index.m3u",
                "https://iptv-org.github.io/iptv/countries/us.m3u"):
            with self.subTest(url=url):
                self.assertIn(url, app_js)


if __name__ == "__main__":
    unittest.main()
