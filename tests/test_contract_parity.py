import ast
import inspect
import json
import os
import re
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
    "ZILEAN_CPU_LIMIT",
    "ZILEAN_CPU_SHARES",
    "ZILEAN_USE_LUCENE",
    "BUILTIN_DEFAULT_ZILEAN_TIMEOUT",
    "LUMIERE_SUGGEST_TIMEOUT_MS",
    "BACKUP_KEEP_LAST",
    "WATCHDOG_INTERVAL",
}

MEM_LIMIT_KEYS = {
    "ZILEAN_MEM_LIMIT",
    "FLARESOLVERR_MEM_LIMIT",
    "AIOMETADATA_MEM_LIMIT",
    "AIOSTREAMS_MEM_LIMIT",
    "POSTGRES_MEM_LIMIT",
    "PICTORIUM_MEM_LIMIT",
    "PROWLARR_MEM_LIMIT",
    "BTTRSUBS_MEM_LIMIT",
    "ANIME_META_MEM_LIMIT",
    "LUMIERE_MEM_LIMIT",
    "REDIS_MEM_LIMIT",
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

# Intentional exclusions between frontend BUNDLE_IMPORT_ALLOWED_KEYS and backend ALLOWED_SAVE_ENV_KEYS
INTENTIONAL_BACKEND_ONLY_BUNDLE_KEYS = {
    "COMPOSE_PROFILES",  # Legacy key migrated in filterImportedBundleEnv() to AIO_ANIME_REPLICAS / AIO_TUNNEL_REPLICAS
}
INTENTIONAL_FRONTEND_ONLY_BUNDLE_KEYS = set()
PUBLIC_GET_ROUTES = {
    "/manifest.json",  # Public Stremio manifest redirect
}


def _extract_bundle_import_allowed():
    js_text = (ROOT / "assets" / "app.js").read_text(encoding="utf-8")
    m = re.search(r"const\s+BUNDLE_IMPORT_ALLOWED_KEYS\s*=\s*new\s+Set\(\[(.*?)\]\);", js_text, re.DOTALL)
    if not m:
        raise AssertionError("Could not extract BUNDLE_IMPORT_ALLOWED_KEYS from assets/app.js")
    return set(re.findall(r"'([^']+)'", m.group(1)))


def _extract_handler_route_dict(method_obj, dict_name):
    src = inspect.getsource(method_obj)
    tree = ast.parse(src.lstrip())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == dict_name and isinstance(node.value, ast.Dict):
                    routes = []
                    for k in node.value.keys:
                        if isinstance(k, ast.Constant) and isinstance(k.value, str):
                            routes.append(k.value)
                    return routes
    raise AssertionError(f"Could not extract '{dict_name}' from {method_obj.__name__}")


class ContractParityTests(unittest.TestCase):
    def test_allowed_save_env_keys_and_config_import_parity(self):
        import_allowed = _extract_config_import_allowed()
        self.assertTrue(import_allowed.issubset(portal.ALLOWED_SAVE_ENV_KEYS))
        diff = portal.ALLOWED_SAVE_ENV_KEYS - import_allowed
        self.assertEqual(diff, INTENTIONAL_NON_IMPORT_KEYS)
        for key in SERVICE_OPTION_KEYS | MEM_LIMIT_KEYS:
            self.assertIn(key, portal.ALLOWED_SAVE_ENV_KEYS)
            self.assertIn(key, import_allowed)
        self.assertIn("USENET_PRIORITY", import_allowed)

    def test_bundle_import_allowed_keys_parity(self):
        bundle_keys = _extract_bundle_import_allowed()
        backend_only = portal.ALLOWED_SAVE_ENV_KEYS - bundle_keys
        frontend_only = bundle_keys - portal.ALLOWED_SAVE_ENV_KEYS
        self.assertEqual(frontend_only, INTENTIONAL_FRONTEND_ONLY_BUNDLE_KEYS)
        self.assertTrue(INTENTIONAL_BACKEND_ONLY_BUNDLE_KEYS.issubset(backend_only))
        unexpected_backend_only = backend_only - INTENTIONAL_BACKEND_ONLY_BUNDLE_KEYS - MEM_LIMIT_KEYS
        self.assertEqual(unexpected_backend_only, set())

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
                            "ZILEAN_MEM_LIMIT": "3072m",
                            "FLARESOLVERR_MEM_LIMIT": "2G",
                            "AIOMETADATA_MEM_LIMIT": "512m",
                            "AIOSTREAMS_MEM_LIMIT": "1024M",
                            "POSTGRES_MEM_LIMIT": "1g",
                            "PICTORIUM_MEM_LIMIT": "",
                            "PROWLARR_MEM_LIMIT": "384m",
                            "BTTRSUBS_MEM_LIMIT": "256m",
                            "ANIME_META_MEM_LIMIT": "256m",
                            "LUMIERE_MEM_LIMIT": "512m",
                            "REDIS_MEM_LIMIT": "256m",
                            "ZILEAN_CPU_LIMIT": "1.5",
                            "ZILEAN_CPU_SHARES": "512",
                            "ZILEAN_USE_LUCENE": "true",
                            "BUILTIN_DEFAULT_ZILEAN_TIMEOUT": "5000",
                            "LUMIERE_SUGGEST_TIMEOUT_MS": "2000",
                            "BACKUP_KEEP_LAST": "14",
                            "WATCHDOG_INTERVAL": "120",
                        },
                    }
                    conn.request("POST", "/api/config-import", json.dumps(payload), {"Authorization": auth_hdr})
                    resp = conn.getresponse()
                    body = json.loads(resp.read())
                    conn.close()
                    self.assertEqual(resp.status, 200, body)
                    self.assertTrue(body.get("success"))

                    for invalid_values in (
                        {"ZILEAN_MEM_LIMIT": "3072mb"},
                        {"ZILEAN_CPU_LIMIT": "0.1"},
                        {"ZILEAN_CPU_SHARES": "8"},
                        {"BACKUP_KEEP_LAST": "101"},
                        {"WATCHDOG_INTERVAL": "5"},
                        {"LUMIERE_SUGGEST_TIMEOUT_MS": "50"},
                    ):
                        bad_payload = {"format": "aio-local-config-v1", "values": invalid_values}
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("POST", "/api/config-import", json.dumps(bad_payload), {"Authorization": auth_hdr})
                        bad_resp = conn.getresponse()
                        bad_resp.read()
                        conn.close()
                        self.assertEqual(bad_resp.status, 400, invalid_values)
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
                    get_routes = _extract_handler_route_dict(portal.AppliancePortalHandler.do_GET, "get_routes")
                    post_routes = _extract_handler_route_dict(portal.AppliancePortalHandler.do_POST, "post_routes")
                    self.assertGreater(len(get_routes), 10)
                    self.assertGreater(len(post_routes), 10)

                    for path in get_routes:
                        if path in PUBLIC_GET_ROUTES:
                            continue
                        with portal.AUTH_LOCK:
                            portal.AUTH_FAILURES.clear()
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                        conn.request("GET", path)
                        self.assertEqual(conn.getresponse().status, 401, path)
                        conn.close()
                    for path in post_routes:
                        with portal.AUTH_LOCK:
                            portal.AUTH_FAILURES.clear()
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
