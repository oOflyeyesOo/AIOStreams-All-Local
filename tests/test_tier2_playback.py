"""Tests for the Tier 2 playback controls (portal env vars -> AIOStreams config).

Verifies the builder overrides in build_default_config() for:
- autoRemoveDownloads (AIO_AUTO_REMOVE_DOWNLOADS)
- preloadStreams (AIO_PRELOAD_STREAMS)
- autoPlay (AIO_AUTOPLAY_METHOD: off / matchingFile / matchingIndex / firstFile)
- areYouStillThere (AIO_ARE_YOU_STILL_THERE, AIO_AYST_EPISODES,
  AIO_AYST_COOLDOWN_MINUTES; upstream defaults 3 episodes / 60 minutes)
- resultLimits (AIO_RESULT_LIMIT_GLOBAL / AIO_RESULT_LIMIT_RESOLUTION;
  unset means uncapped, the upstream default)
- preferredResolutions (AIO_PREFERRED_RESOLUTION reorders the template list)

Upstream references (verified 2026-12-06 against the AIOStreams main branch):
- packages/core/src/db/schemas.ts: autoRemoveDownloads is a top-level
  boolean; preloadStreams is {enabled, selector?, singleStream?};
  autoPlay is {enabled, method?, attributes?}; areYouStillThere is
  {enabled, episodesBeforeCheck (min 1), cooldownMinutes (min 1)};
  resultLimits is {global?, resolution?, ...} (numbers min 1).
- packages/core/src/utils/constants.ts: AUTO_PLAY_METHODS is
  ['matchingFile', 'matchingIndex', 'firstFile']; DEFAULT_PRELOAD_SELECTOR
  is 'slice(streams, 0, 2)'; RESOLUTIONS is the 10-item upstream list.
- packages/docs/content/docs/configuration/options.mdx: preload opens the
  results the selector picks (default first two), at most once an hour;
  Are You Still There defaults to 3 episodes / 60 minutes; limits only
  count results that survived every filter, and failover only sees the
  results left after limits.
"""
import copy
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import init.bootstrap.setup_stack as bootstrap


TIER2_VARS = (
    "AIO_AUTO_REMOVE_DOWNLOADS",
    "AIO_PRELOAD_STREAMS",
    "AIO_AUTOPLAY_METHOD",
    "AIO_ARE_YOU_STILL_THERE",
    "AIO_AYST_EPISODES",
    "AIO_AYST_COOLDOWN_MINUTES",
    "AIO_RESULT_LIMIT_GLOBAL",
    "AIO_RESULT_LIMIT_RESOLUTION",
    "AIO_PREFERRED_RESOLUTION",
)

LIVE_TEMPLATE = (
    Path(__file__).resolve().parents[1]
    / "templates" / "builtin" / "all-local-selfhosted.json"
)


def live_config():
    """The live template's config dict, as build_default_config would load it."""
    with open(LIVE_TEMPLATE, encoding="utf-8") as handle:
        return copy.deepcopy(json.load(handle)["config"])


class Tier2PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)

    def playback_config(self, settings=None, base_config=None):
        for key in TIER2_VARS:
            os.environ.pop(key, None)
        for key, value in (settings or {}).items():
            os.environ[key] = value
        with patch.object(bootstrap, "TMDB_API_KEY", "fixture-tmdb"), \
             patch.object(bootstrap, "load_env_file"), \
             patch.dict(os.environ, {"TMDB_API_KEY": "fixture-tmdb"}), \
             patch.object(bootstrap, "make_request", return_value={}):
            return bootstrap.build_default_config(
                probe_services=False, base_config=base_config)

    def test_defaults_match_portal(self):
        # A fresh install that never saves via the portal behaves the way
        # the UI shows: both checkboxes off, auto-play on Matching file,
        # Are You Still There off with the upstream 3/60 defaults, no
        # result limits (uncapped), and the template resolution order.
        config = self.playback_config()
        self.assertFalse(config["autoRemoveDownloads"])
        self.assertEqual(config["preloadStreams"], {"enabled": False})
        self.assertEqual(
            config["autoPlay"], {"enabled": True, "method": "matchingFile"})
        self.assertEqual(config["areYouStillThere"], {
            "enabled": False, "episodesBeforeCheck": 3,
            "cooldownMinutes": 60})
        self.assertNotIn("resultLimits", config)
        self.assertEqual(
            config["preferredResolutions"],
            ["2160p", "1440p", "1080p", "720p"])

    def test_auto_remove_downloads(self):
        self.assertTrue(
            self.playback_config(
                {"AIO_AUTO_REMOVE_DOWNLOADS": "true"})["autoRemoveDownloads"])
        self.assertTrue(
            self.playback_config(
                {"AIO_AUTO_REMOVE_DOWNLOADS": " TRUE "})["autoRemoveDownloads"])
        self.assertFalse(
            self.playback_config(
                {"AIO_AUTO_REMOVE_DOWNLOADS": "false"})["autoRemoveDownloads"])

    def test_preload_streams(self):
        config = self.playback_config({"AIO_PRELOAD_STREAMS": "true"})
        self.assertEqual(config["preloadStreams"], {"enabled": True})
        # No selector is written: upstream defaults to the first two
        # (slice(streams, 0, 2)); writing one would duplicate that default.
        self.assertNotIn("selector", config["preloadStreams"])

    def test_preload_keeps_template_selector(self):
        base = live_config()
        base["preloadStreams"] = {
            "enabled": False, "selector": "slice(streams, 0, 1)"}
        config = self.playback_config(
            {"AIO_PRELOAD_STREAMS": "true"}, base_config=base)
        self.assertEqual(config["preloadStreams"], {
            "enabled": True, "selector": "slice(streams, 0, 1)"})

    def test_autoplay_methods(self):
        self.assertEqual(
            self.playback_config(
                {"AIO_AUTOPLAY_METHOD": "matchingIndex"})["autoPlay"],
            {"enabled": True, "method": "matchingIndex"})
        self.assertEqual(
            self.playback_config(
                {"AIO_AUTOPLAY_METHOD": "firstFile"})["autoPlay"],
            {"enabled": True, "method": "firstFile"})
        # Off disables the binge group; no method is written for it.
        self.assertEqual(
            self.playback_config({"AIO_AUTOPLAY_METHOD": "off"})["autoPlay"],
            {"enabled": False})

    def test_autoplay_invalid_method_falls_back_to_matching_file(self):
        self.assertEqual(
            self.playback_config(
                {"AIO_AUTOPLAY_METHOD": "bogus"})["autoPlay"],
            {"enabled": True, "method": "matchingFile"})

    def test_autoplay_keeps_template_attributes(self):
        base = live_config()
        base["autoPlay"] = {
            "enabled": True, "method": "matchingFile",
            "attributes": ["resolution", "quality"]}
        config = self.playback_config(
            {"AIO_AUTOPLAY_METHOD": "matchingIndex"}, base_config=base)
        self.assertEqual(config["autoPlay"], {
            "enabled": True, "method": "matchingIndex",
            "attributes": ["resolution", "quality"]})

    def test_are_you_still_there_custom_values(self):
        config = self.playback_config({
            "AIO_ARE_YOU_STILL_THERE": "true",
            "AIO_AYST_EPISODES": "5",
            "AIO_AYST_COOLDOWN_MINUTES": "30",
        })
        self.assertEqual(config["areYouStillThere"], {
            "enabled": True, "episodesBeforeCheck": 5,
            "cooldownMinutes": 30})

    def test_are_you_still_there_invalid_values_use_upstream_defaults(self):
        # 0, negative, non-numeric and blank values all fall back to the
        # upstream defaults (3 episodes, 60 minutes) instead of writing
        # a value the upstream schema would reject (min 1).
        for episodes, cooldown in (
                ("0", "60"), ("-5", "60"), ("garbage", "60"),
                ("", "60"), ("5", "0"), ("5", "garbage"), ("5", "")):
            with self.subTest(episodes=episodes, cooldown=cooldown):
                config = self.playback_config({
                    "AIO_ARE_YOU_STILL_THERE": "true",
                    "AIO_AYST_EPISODES": episodes,
                    "AIO_AYST_COOLDOWN_MINUTES": cooldown,
                })
                expected_episodes = 5 if episodes == "5" else 3
                expected_cooldown = 60
                self.assertEqual(config["areYouStillThere"], {
                    "enabled": True,
                    "episodesBeforeCheck": expected_episodes,
                    "cooldownMinutes": expected_cooldown})

    def test_result_limits(self):
        config = self.playback_config({
            "AIO_RESULT_LIMIT_GLOBAL": "50",
            "AIO_RESULT_LIMIT_RESOLUTION": "20",
        })
        self.assertEqual(
            config["resultLimits"], {"global": 50, "resolution": 20})
        self.assertEqual(
            self.playback_config(
                {"AIO_RESULT_LIMIT_GLOBAL": "50"})["resultLimits"],
            {"global": 50})
        self.assertEqual(
            self.playback_config(
                {"AIO_RESULT_LIMIT_RESOLUTION": "20"})["resultLimits"],
            {"resolution": 20})

    def test_result_limits_unset_means_uncapped(self):
        # Unset, blank, zero and non-numeric values all leave the key
        # out, so upstream stays uncapped (its default).
        self.assertNotIn("resultLimits", self.playback_config())
        for global_limit, resolution_limit in (
                ("", ""), ("0", ""), ("", "0"),
                ("garbage", "20"), ("50", "garbage")):
            with self.subTest(
                    global_limit=global_limit,
                    resolution_limit=resolution_limit):
                config = self.playback_config({
                    "AIO_RESULT_LIMIT_GLOBAL": global_limit,
                    "AIO_RESULT_LIMIT_RESOLUTION": resolution_limit,
                })
                expected = {}
                if global_limit == "50":
                    expected["global"] = 50
                if resolution_limit == "20":
                    expected["resolution"] = 20
                if expected:
                    self.assertEqual(config["resultLimits"], expected)
                else:
                    self.assertNotIn("resultLimits", config)

    def test_result_limits_merge_with_template(self):
        base = live_config()
        base["resultLimits"] = {"mode": "conjunctive"}
        config = self.playback_config(
            {"AIO_RESULT_LIMIT_GLOBAL": "50"}, base_config=base)
        self.assertEqual(
            config["resultLimits"], {"mode": "conjunctive", "global": 50})

    def test_preferred_resolution_reorder(self):
        self.assertEqual(
            self.playback_config(
                {"AIO_PREFERRED_RESOLUTION": "1080p"})["preferredResolutions"],
            ["1080p", "2160p", "1440p", "720p"])
        self.assertEqual(
            self.playback_config(
                {"AIO_PREFERRED_RESOLUTION": "720p"})["preferredResolutions"],
            ["720p", "2160p", "1440p", "1080p"])
        self.assertEqual(
            self.playback_config(
                {"AIO_PREFERRED_RESOLUTION": "1440p"})["preferredResolutions"],
            ["1440p", "2160p", "1080p", "720p"])
        # The default (2160p) and an invalid value both leave the
        # template order untouched.
        self.assertEqual(
            self.playback_config()["preferredResolutions"],
            ["2160p", "1440p", "1080p", "720p"])
        self.assertEqual(
            self.playback_config(
                {"AIO_PREFERRED_RESOLUTION": "4K"})["preferredResolutions"],
            ["2160p", "1440p", "1080p", "720p"])


if __name__ == "__main__":
    unittest.main()
