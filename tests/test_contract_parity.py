import ast
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "docker" / "all-in-one"))
sys.path.insert(0, str(ROOT))

import portal_server as portal


def _extract_config_import_allowed():
    src = inspect.getsource(portal.AppliancePortalHandler.handle_api_config_import)
    tree = ast.parse(src.lstrip())
    fn = tree.body[0]
    for stmt in fn.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == "allowed" and isinstance(stmt.value, ast.Set):
                    keys = set()
                    for elt in stmt.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            keys.add(elt.value)
                        elif isinstance(elt, ast.Name) and elt.id == "LEGACY_COMPOSE_PROFILES_KEY":
                            keys.add(portal.LEGACY_COMPOSE_PROFILES_KEY)
                    return keys
    raise AssertionError("Could not extract 'allowed' set from handle_api_config_import")


SERVICE_OPTION_KEYS = {
    "PORT_PICTORIUM",
    "SCRAPER_TIMEOUT_MS",
    "AIO_ROOT_REDIRECT_TO_PLAYER",
    "LUMIERE_SEARCH_RESULT_LIMIT",
    "LUMIERE_SEARCH_TIMEOUT_MS",
    "LUMIERE_SEARCH_TTL_SECONDS",
    "ETL_POLL_INTERVAL",
    "ETL_REBUILD_WINDOW",
    "JIKAN_RATE_LIMIT_REQUESTS",
    "JIKAN_RATE_LIMIT_DURATION",
    "JIKAN_MICRO_CACHING_ENABLED",
    "JIKAN_MICRO_CACHING_DURATION",
}

INTENTIONAL_NON_IMPORT_KEYS = {
    "ADDON_PASSWORD",
    "PORT_PORTAL",
    "PORT_AIOSTREAMS",
    "PORT_AIOMETADATA",
    "PORT_BTTRSUBS",
    "CLOUDFLARE_TUNNEL_TOKEN",
    "CLOUDFLARE_ZONE_ID",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ORIGIN_URL",
    "EASYNEWS_PASSWORD",
    "BTTRSUBS_MANIFEST_URL",
    "USENET_PASS",
    "USENET_EXTRA_SERVERS",
    "USENET_EXTRA_INDEXERS",
}


class ContractParityTests(unittest.TestCase):
    def test_allowed_save_env_keys_and_config_import_parity(self):
        import_allowed = _extract_config_import_allowed()
        self.assertTrue(import_allowed.issubset(portal.ALLOWED_SAVE_ENV_KEYS))
        diff = portal.ALLOWED_SAVE_ENV_KEYS - import_allowed
        self.assertEqual(diff, INTENTIONAL_NON_IMPORT_KEYS)
        for key in SERVICE_OPTION_KEYS:
            self.assertIn(key, portal.ALLOWED_SAVE_ENV_KEYS)
            self.assertIn(key, import_allowed)
        self.assertIn("USENET_PRIORITY", import_allowed)

    def test_config_import_accepts_new_service_options_and_usenet_priority(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("ADDON_PASSWORD=test-password\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_file)), \
                 patch.dict(os.environ, {"ADDON_PASSWORD": "test-password", "PORTAL_AUTH_REQUIRED": "true"}):
                server = portal.ThreadingHTTPServer(("127.0.0.1", 0), portal.AppliancePortalHandler)
                import threading
                import http.client
                import base64
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    auth_hdr = "Basic " + base64.b64encode(b"admin:test-password").decode()
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    payload = {
                        "format": "aio-local-config-v1",
                        "values": {
                            "PORT_PICTORIUM": "8092",
                            "SCRAPER_TIMEOUT_MS": "3500",
                            "AIO_ROOT_REDIRECT_TO_PLAYER": "true",
                            "LUMIERE_SEARCH_RESULT_LIMIT": "15",
                            "LUMIERE_SEARCH_TIMEOUT_MS": "4500",
                            "LUMIERE_SEARCH_TTL_SECONDS": "43200",
                            "ETL_POLL_INTERVAL": "24h",
                            "ETL_REBUILD_WINDOW": "01:00-03:00",
                            "JIKAN_RATE_LIMIT_REQUESTS": "45",
                            "JIKAN_RATE_LIMIT_DURATION": "2",
                            "JIKAN_MICRO_CACHING_ENABLED": "false",
                            "JIKAN_MICRO_CACHING_DURATION": "20",
                            "USENET_PRIORITY": "1",
                        },
                    }
                    conn.request("POST", "/api/config-import", json.dumps(payload), {"Authorization": auth_hdr})
                    resp = conn.getresponse()
                    body = json.loads(resp.read())
                    conn.close()
                    self.assertEqual(resp.status, 200, body)
                    self.assertTrue(body.get("success"))
                finally:
                    server.shutdown()
                    server.server_close()

    def test_portal_route_auth_and_403_invariants(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("ADDON_PASSWORD=test-password\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_file)), \
                 patch.dict(os.environ, {"ADDON_PASSWORD": "test-password", "PORTAL_AUTH_REQUIRED": "true"}):
                server = portal.ThreadingHTTPServer(("127.0.0.1", 0), portal.AppliancePortalHandler)
                import threading
                import http.client
                import base64
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    auth_hdr = "Basic " + base64.b64encode(b"admin:test-password").decode()
                    for path in ("/api/env", "/api/status", "/api/logs"):
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("GET", path)
                        self.assertEqual(conn.getresponse().status, 401, path)
                        conn.close()
                    for path in ("/api/save-env", "/api/config-import", "/api/repush-config", "/api/restart"):
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("POST", path, "{}")
                        self.assertEqual(conn.getresponse().status, 401, path)
                        conn.close()

                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("POST", path, "{}", {"Authorization": auth_hdr, "Origin": "https://evil.example"})
                        self.assertEqual(conn.getresponse().status, 403, path)
                        conn.close()

                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("POST", path, "{}", {"Authorization": auth_hdr, "Host": "evil.example"})
                        self.assertEqual(conn.getresponse().status, 403, path)
                        conn.close()

                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("POST", path, "{}", {"Authorization": auth_hdr, "Cookie": "s=1"})
                        self.assertEqual(conn.getresponse().status, 403, path)
                        conn.close()
                finally:
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
