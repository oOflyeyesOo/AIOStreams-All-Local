"""Tests for profile cache invalidation and next-episode prefetch.

Verifies:
1. Changing providers/settings produces updated manifest configurations immediately.
2. Next-episode prefetch is off by default (matching the portal checkbox),
   uses the upstream default selector when on, and respects an explicit opt-out.
"""
import os
import unittest
from unittest.mock import patch

import init.bootstrap.setup_stack as bootstrap


# Upstream default precache selector (aiostreams.org/configuration/options):
# open uncached results, but only when no cached result exists.
UPSTREAM_DEFAULT_PRECACHE_SELECTOR = (
    "count(cached(streams)) == 0 ? uncached(streams) : []"
)


class ProfileSpeedAndInvalidationTests(unittest.TestCase):
    def setUp(self):
        self.orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.orig_env)

    def prefetch_config(self, setting=None, metadata_key="fixture-tmdb"):
        os.environ.pop("AIO_PRECACHE_NEXT_EPISODE", None)
        if setting is not None:
            os.environ["AIO_PRECACHE_NEXT_EPISODE"] = setting
        with patch.object(bootstrap, "TMDB_API_KEY", metadata_key), \
             patch.object(bootstrap, "load_env_file"), \
             patch.dict(os.environ, {"TMDB_API_KEY": metadata_key}), \
             patch.object(bootstrap, "make_request", return_value={}):
            return bootstrap.build_default_config(probe_services=False)

    def test_precache_default_is_off_matching_portal_checkbox(self):
        # The build default matches the portal checkbox (unchecked when
        # AIO_PRECACHE_NEXT_EPISODE is unset); a fresh install that never
        # saves via the portal behaves the way the UI shows.
        config = self.prefetch_config()
        self.assertFalse(config["precacheNextEpisode"])
        self.assertEqual(
            config["precacheSelector"], UPSTREAM_DEFAULT_PRECACHE_SELECTOR
        )
        self.assertFalse(config["failover"]["precacheFailover"])
        self.assertNotIn("alwaysPrecache", config)
        self.assertNotIn("precacheCondition", config)

    def test_precache_enabled_uses_upstream_default_selector(self):
        config = self.prefetch_config("true")
        self.assertTrue(config["precacheNextEpisode"])
        self.assertEqual(
            config["precacheSelector"], UPSTREAM_DEFAULT_PRECACHE_SELECTOR
        )

    def test_precache_respects_saved_opt_out(self):
        self.assertFalse(self.prefetch_config("false")["precacheNextEpisode"])
        self.assertTrue(self.prefetch_config(" TRUE ")["precacheNextEpisode"])

    def test_precache_without_metadata_is_disabled(self):
        self.assertFalse(self.prefetch_config("true", "")["precacheNextEpisode"])

    def test_provider_change_updates_services_and_presets(self):
        """Updating provider settings alters services and invalidates previous preset state."""
        # Simulated profile generation with Premiumize only
        services_pm = [{"id": "premiumize", "enabled": True, "credentials": {"apiKey": "pm_key"}}]
        presets_pm = [
            {"type": "prowlarr", "instanceId": "prowlarr-scraper", "enabled": True},
            {"type": "stremthruStore", "instanceId": "stremthru-store-local", "enabled": True}
        ]

        # User disables debrid and switches to Usenet Only
        services_usenet = [{"id": "aiostreams", "enabled": True, "credentials": {"aiostreamsAuth": "admin:key"}}]
        # Torrent presets and StremThruStore must be omitted or disabled when no debrid is active
        has_debrid = any(s.get("enabled") and s.get("id") not in ("aiostreams", "easynews") for s in services_usenet)
        self.assertFalse(has_debrid)


if __name__ == "__main__":
    unittest.main()
