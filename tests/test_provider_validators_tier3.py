"""Tier 3: validators for the ten added Test Saved Key providers.

Each check endpoint was verified against the provider's own
documentation (see the notes on PROVIDER_VALIDATORS in
docker/all-in-one/portal_server.py). These tests pin the request (URL,
method, auth header) with a mocked success response, a mocked auth
rejection, and a mocked error body — no live provider is contacted.
"""
import base64
import importlib.util
import json
import re
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "portal", Path(__file__).resolve().parents[1] / "docker/all-in-one/portal_server.py")
portal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portal)

FIXTURE_KEY = "tier3-fixture-key"

# provider, env key, expected request URL with the fixture key, method,
# extra headers (as stored by urllib: keys are capitalised), success
# body, error body.
PROVIDERS = [
    ("rpdb", "RPDB_API_KEY",
     "https://api.ratingposterdb.com/tier3-fixture-key/isValid", "GET", {},
     {"valid": True}, {"error": "bad key"}),
    ("fanart", "FANART_API_KEY",
     "https://webservice.fanart.tv/v3/movies/550?api_key=tier3-fixture-key", "GET", {},
     {"name": "Fight Club"}, {"error": "invalid api key"}),
    ("mdblist", "MDBLIST_API_KEY",
     "https://api.mdblist.com/tmdb/movie/550?apikey=tier3-fixture-key", "GET", {},
     {"title": "Fight Club", "ratings": []}, {"error": "Invalid API key"}),
    ("gemini", "GEMINI_API_KEY",
     "https://generativelanguage.googleapis.com/v1beta/models?key=tier3-fixture-key", "GET", {},
     {"models": [{"name": "models/gemini-2.5-flash"}]}, {"error": "API key not valid"}),
    ("opensubtitles", "OPENSUBTITLES_API_KEY",
     "https://api.opensubtitles.com/api/v1/subtitles?tmdb_id=27205&languages=en", "GET",
     {"Api-key": FIXTURE_KEY},
     {"total_pages": 1, "data": []}, {"error": "You cannot consume this service"}),
    ("subdl", "SUBDL_API_KEY",
     "https://api.subdl.com/api/v1/me?api_key=tier3-fixture-key", "GET", {},
     {"status": True, "username": "fixture"}, {"status": False, "error": "Invalid API key"}),
    ("subsource", "SUBSOURCE_API_KEY",
     "https://api.subsource.net/api/v1/subtitles?movieId=149171&language=english", "GET",
     {"X-api-key": FIXTURE_KEY},
     {"subtitles": []}, {"error": "Invalid API key"}),
    ("wyzie", "WYZIE_API_KEY",
     "https://sub.wyzie.io/search?id=tt0111161&key=tier3-fixture-key", "GET", {},
     [{"id": 1, "url": "https://sub.wyzie.io/c/x/id/1"}], {"error": "Invalid API key"}),
    ("offcloud", "OFFCLOUD_API_KEY",
     "https://offcloud.com/api/proxy?key=tier3-fixture-key", "POST", {},
     [{"id": 1, "name": "proxy-1", "region": "EU"}], {"error": "NOAUTH"}),
    ("seedr", "SEEDR_API_KEY",
     "https://www.seedr.cc/oauth_test/resource.php?access_token=tier3-fixture-key&func=test", "GET", {},
     {"status": "ok"}, {"error": "invalid_token"}),
]


class Tier3ProviderValidatorTests(unittest.TestCase):
    def _mock_response(self, body):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(body).encode()
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    def test_new_providers_validate_with_mocked_success(self):
        for provider, _env_key, url, method, headers, success, _error in PROVIDERS:
            with self.subTest(provider=provider):
                with patch.object(portal.urllib.request, "urlopen") as mock_url:
                    mock_url.return_value = self._mock_response(success)
                    result = portal.validate_provider(provider, FIXTURE_KEY)
                self.assertEqual(result.get("status"), "valid", provider)
                req = mock_url.call_args[0][0]
                self.assertEqual(req.full_url, url, provider)
                self.assertEqual(req.get_method(), method, provider)
                for name, value in headers.items():
                    self.assertEqual(req.headers.get(name), value, provider)

    def test_new_providers_reject_with_mocked_error_body(self):
        for provider, _env_key, _url, _method, _headers, _success, error in PROVIDERS:
            with self.subTest(provider=provider):
                with patch.object(portal.urllib.request, "urlopen") as mock_url:
                    mock_url.return_value = self._mock_response(error)
                    result = portal.validate_provider(provider, FIXTURE_KEY)
                self.assertEqual(result.get("status"), "rejected", provider)

    def test_new_providers_reject_on_http_auth_error(self):
        for provider, _env_key, url, _method, _headers, _success, _error in PROVIDERS:
            with self.subTest(provider=provider):
                with patch.object(portal.urllib.request, "urlopen") as mock_url:
                    mock_url.side_effect = urllib.error.HTTPError(
                        url, 401, "Unauthorized", {}, None)
                    result = portal.validate_provider(provider, FIXTURE_KEY)
                self.assertEqual(result.get("status"), "rejected", provider)

    def test_new_provider_without_a_key_reports_invalid(self):
        with patch.object(portal, "read_saved_env", return_value={}), \
                patch.dict(portal.os.environ, {}, clear=False):
            portal.os.environ.pop("RPDB_API_KEY", None)
            result = portal.validate_provider("rpdb", None)
        self.assertEqual(result.get("status"), "invalid")
        self.assertIn("No credentials configured", result.get("detail", ""))

    def test_seedr_encoded_token_is_decoded_to_the_access_token(self):
        blob = base64.b64encode(json.dumps({
            "access_token": "seedr-raw-token",
            "refresh_token": "seedr-refresh",
            "device_code": "seedr-device",
        }).encode()).decode()
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_url.return_value = self._mock_response({"status": "ok"})
            result = portal.validate_provider("seedr", blob)
        self.assertEqual(result.get("status"), "valid")
        req = mock_url.call_args[0][0]
        self.assertIn("access_token=seedr-raw-token", req.full_url)
        self.assertNotIn(blob, req.full_url)

    def test_seedr_python_repr_token_blob_is_decoded(self):
        # aioseedrcc builds the blob from str(dict), i.e. single quotes.
        blob = base64.b64encode(str({
            "access_token": "seedr-raw-token",
            "refresh_token": "seedr-refresh",
            "device_code": "seedr-device",
        }).encode()).decode()
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_url.return_value = self._mock_response({"status": "ok"})
            result = portal.validate_provider("seedr", blob)
        self.assertEqual(result.get("status"), "valid")
        req = mock_url.call_args[0][0]
        self.assertIn("access_token=seedr-raw-token", req.full_url)

    def test_seedr_bare_access_token_passes_through(self):
        self.assertEqual(
            portal._seedr_access_token("seedr-raw-token"), "seedr-raw-token")
        self.assertEqual(portal._seedr_access_token(""), "")

    def test_app_js_validation_set_matches_server_table(self):
        app_js = (Path(__file__).resolve().parents[1] / "assets/app.js").read_text()
        match = re.search(
            r"const SUPPORTED_VALIDATION_PROVIDERS = new Set\(\[(.*?)\]\);",
            app_js, re.S)
        self.assertIsNotNone(match, "SUPPORTED_VALIDATION_PROVIDERS not found in app.js")
        supported = set(re.findall(r"'([a-z0-9]+)'", match.group(1)))
        # nzb is a special case on both sides (indexer validation, not a
        # PROVIDER_VALIDATORS entry); usenet is server-only.
        self.assertEqual(supported, set(portal.PROVIDER_VALIDATORS) | {"nzb"})


if __name__ == "__main__":
    unittest.main()
