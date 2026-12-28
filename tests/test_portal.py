import base64
from email.message import Message
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "portal", Path(__file__).resolve().parents[1] / "docker/all-in-one/portal_server.py")
portal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portal)


class PortalTests(unittest.TestCase):
    def test_update_actions_use_fixed_controller_paths(self):
        state = {"next": 12345, "last": None, "running": False, "results": {}, "rollback": []}
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/test/socket"}), \
             patch.object(portal, "control_request", return_value=(200, {**state, "debug": "private"})) as control:
            self.assertEqual(self.request("/api/updates")[0], 401)
            self.assertEqual(self.request("/api/updates/run", "POST", {}, True,
                                          {"Origin": "https://example.org"})[0], 403)
            self.assertEqual(self.request("/api/updates/custom", "POST", {}, True)[0], 404)
            control.assert_not_called()
            status, body, _ = self.request("/api/updates", auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), state)
            control.assert_called_with("GET", "/updates")
            for action in ("run", "rollback", "enable", "disable"):
                code = 202 if action in ("run", "rollback") else 200
                control.return_value = (code, state)
                path = "/api/updates/" + action
                self.assertEqual(self.request(path, "POST", {"target": "other"}, True)[0], code)
                control.assert_called_with("POST", "/updates/" + action)
            control.return_value = (409, {"error": "private"})
            status, body, _ = self.request("/api/updates/run", "POST", {}, True)
            self.assertEqual(status, 409)
            self.assertNotIn(b"private", body)
            control.side_effect = OSError("private controller failure")
            status, body, _ = self.request("/api/updates", auth=True)
            self.assertEqual(status, 503)
            self.assertNotIn(b"private", body)

    def test_scheduled_snapshots_persist_and_respect_changes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(portal, "WEB_ROOT", temp), \
             patch.object(portal, "read_saved_env", return_value={"BACKUP_SCHEDULE": "daily"}) as config, \
             patch("tools.backup.create_backup") as create:
            portal.scheduled_backup_tick(100)
            portal.scheduled_backup_tick(86499)
            create.assert_not_called()
            portal.scheduled_backup_tick(86500)
            portal.scheduled_backup_tick(86501)
            create.assert_called_once_with(root=Path(temp), configuration_only=True)
            data = json.loads(self.request("/api/backups", auth=True)[1])
            self.assertEqual(data["schedule"], {"frequency": "daily", "last": 86500,
                                               "next": 172900, "status": "complete"})
            config.return_value = {"BACKUP_SCHEDULE": "weekly"}
            portal.scheduled_backup_tick(86502)
            self.assertEqual(portal.backup_schedule()["next"], 86502 + 7 * 86400)
            config.return_value = {"BACKUP_SCHEDULE": "off"}
            portal.scheduled_backup_tick(1000000)
            self.assertIsNone(portal.backup_schedule()["next"])
            create.assert_called_once()
        with self.assertRaises(ValueError):
            portal.validate_env_field_updates({"BACKUP_SCHEDULE": "bogus"})

    def test_failed_scheduled_backup_retries_later(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(portal, "WEB_ROOT", temp), \
             patch.object(portal, "read_saved_env", return_value={}), \
             patch("tools.backup.create_backup", side_effect=OSError("storage full")) as create:
            portal.scheduled_backup_tick(1)
            with self.assertRaises(OSError):
                portal.scheduled_backup_tick(86401)
            self.assertEqual(portal.backup_schedule()["status"], "failed")
            self.assertIsNone(portal.backup_schedule()["last"])
            portal.scheduled_backup_tick(86402)
            create.assert_called_once()

    def test_selected_restart_and_apply_use_distinct_controller_actions(self):
        with patch.dict(portal.os.environ, {'COMPOSE_CONTROL_SOCKET': '/fixture/socket'}), \
             patch.object(portal, 'control_request', return_value=(202, {'success': True})) as control:
            self.assertEqual(self.request('/api/restart', 'POST', {'service': 'zilean'}, auth=True)[0], 202)
            control.assert_called_with('POST', '/restart/zilean')
            self.assertEqual(self.request('/api/restart', 'POST', {'service': 'zilean', 'apply': True}, auth=True)[0], 202)
            control.assert_called_with('POST', '/apply')
            control.return_value = (409, {'success': False})
            self.assertEqual(self.request('/api/restart', 'POST', {'service': 'zilean'}, auth=True)[0], 409)

    def test_restart_rejects_unknown_service_and_invalid_apply_type(self):
        with patch.object(portal.subprocess, 'Popen') as start, patch.object(portal, 'control_request') as control:
            for payload in ({'service': '--all'}, {'apply': 'false'}, []):
                self.assertEqual(self.request('/api/restart', 'POST', payload, auth=True)[0], 400)
        start.assert_not_called()
        control.assert_not_called()

    def test_apply_without_controller_never_reports_a_restart_as_applied(self):
        with patch.dict(portal.os.environ, {'COMPOSE_CONTROL_SOCKET': ''}), \
             patch.object(portal.subprocess, 'Popen') as start, \
             patch.object(portal, 'control_request') as control:
            status, body, _ = self.request('/api/restart', 'POST', {'service': 'zilean', 'apply': True}, auth=True)
        self.assertEqual(status, 503)
        self.assertFalse(json.loads(body)['success'])
        start.assert_not_called()
        control.assert_not_called()

    def test_public_addresses_preserve_lan_and_explicit_ports(self):
        for value in ('http://nas:3000', 'http://192.168.1.50:3001', 'http://[fd00::1]:3001', 'https://watch.example.org'):
            with self.subTest(value=value):
                self.assertFalse(portal.public_address_status(value)['needsAttention'])
                self.assertEqual(portal.normalize_base_url(value), value)
        self.assertEqual(portal.normalize_base_url('nas', 4567), 'http://nas:4567')
        self.assertEqual(portal.public_address_status('http://localhost:3001')['issue'], 'loopback')
        self.assertEqual(portal.public_address_status('http://aiostreams:3000')['issue'], 'internal')


    def test_nntp_success_survives_socket_cleanup(self):
        sock = MagicMock()
        sock.makefile.return_value.readline.side_effect = [b"200 ready\r\n", b"381 password\r\n", b"281 accepted\r\n"]
        with patch("socket.create_connection", return_value=sock):
            ok, detail = portal.test_nntp_login("news.example.org", 119, "fixture-user", "fixture-pass", False)
        self.assertTrue(ok)
        self.assertEqual(detail, "Authentication accepted")
        sock.close.assert_called_once()

    def test_nntp_rejection_and_connection_failure_survive_cleanup(self):
        sock = MagicMock()
        sock.makefile.return_value.readline.side_effect = [b"200 ready\r\n", b"502 denied\r\n"]
        with patch("socket.create_connection", return_value=sock):
            self.assertFalse(portal.test_nntp_login("news.example.org", 119, "fixture", "fixture", False)[0])
        sock.close.assert_called_once()
        with patch("socket.create_connection", side_effect=OSError("fixture connection failed")):
            self.assertFalse(portal.test_nntp_login("news.example.org", 119, "fixture", "fixture", False)[0])

    def test_nntp_busy_server_is_not_a_credential_rejection(self):
        # Roadie distinction: 481/482/502 mentioning connections means every
        # connection is busy streaming; only a plain auth failure rejects.
        sock = MagicMock()
        sock.makefile.return_value.readline.side_effect = [
            b"200 ready\r\n", b"381 password\r\n", b"481 Too many connections open\r\n"]
        with patch("socket.create_connection", return_value=sock):
            ok, detail = portal.test_nntp_login("news.example.org", 119, "fixture", "fixture", False)
        self.assertFalse(ok)
        self.assertTrue(detail.startswith("Busy:"), detail)
        self.assertIn("likely fine", detail)
        sock.close.assert_called_once()

        sock = MagicMock()
        sock.makefile.return_value.readline.side_effect = [b"200 ready\r\n", b"481 authentication failed\r\n"]
        with patch("socket.create_connection", return_value=sock):
            ok, detail = portal.test_nntp_login("news.example.org", 119, "fixture", "fixture", False)
        self.assertFalse(ok)
        self.assertFalse(detail.startswith("Busy:"))
        sock.close.assert_called_once()

    def test_validate_provider_usenet_busy_is_unavailable_not_rejected(self):
        env = {"USENET_HOST": "news.example.org", "USENET_PORT": "119",
               "USENET_USER": "fixture", "USENET_PASS": "fixture", "USENET_SSL": "false"}
        with patch.object(portal, "read_saved_env", return_value=env), \
                patch.object(portal, "test_nntp_login", return_value=(False, "Busy: all connections are busy streaming")):
            result = portal.validate_provider("usenet")
        self.assertEqual(result["status"], "unavailable")
        with patch.object(portal, "read_saved_env", return_value=env), \
                patch.object(portal, "test_nntp_login", return_value=(False, "Authentication rejected: 481 nope")):
            result = portal.validate_provider("usenet")
        self.assertEqual(result["status"], "rejected")

    def test_hybrid_playback_busy_usenet_warns_and_fails_closed(self):
        # Roadie-review residual: hybrid mode must not report overall
        # success when the only auth path (usenet) is busy — the busy
        # troubleshoot text must survive and the stream step is skipped.
        env = {"USENET_HOST": "news.example.org", "USENET_PORT": "119",
               "USENET_USER": "fixture", "USENET_PASS": "fixture", "USENET_SSL": "false"}
        with patch.object(portal, "read_saved_env", return_value=env), \
                patch.object(portal, "test_nntp_login",
                             return_value=(False, "Busy: all connections are busy streaming")):
            result = portal.run_playback_test(mode="hybrid")
        self.assertFalse(result["success"])
        self.assertEqual(result["steps"][0]["status"], "warning")
        self.assertIn("busy streaming", result["troubleshoot"])
        self.assertEqual(result["steps"][1]["status"], "skipped")

    def test_people_short_target_maps_to_native_mounts(self):
        cases = [
            ("/u/alex", ("redirect", "/u/alex/web/")),
            ("/u/alex/", ("redirect", "/u/alex/web/")),
            ("/u/alex/web/", ("proxy", "/jellyfin/u/alex/web/")),
            ("/u/alex/web/manifest.json", ("proxy", "/jellyfin/u/alex/web/manifest.json")),
            ("/u/alex/Users/AuthenticateByName", ("proxy", "/jellyfin/u/alex/Users/AuthenticateByName")),
            ("/u/alex/manifest.json", ("proxy", "/stremio/u/alex/manifest.json")),
            ("/u/alex/configure", ("proxy", "/stremio/u/alex/configure")),
            ("/u/alex/catalog/movie/x.json", ("proxy", "/stremio/u/alex/catalog/movie/x.json")),
            ("/u/alex/stream/movie/tt1.json", ("proxy", "/stremio/u/alex/stream/movie/tt1.json")),
            ("/u/alex/subtitles/movie/tt1.json", ("proxy", "/stremio/u/alex/subtitles/movie/tt1.json")),
            ("/other", None),
            ("/u/", None),
            ("/u/ALEX/web/", None),
            ("/u/a_l_e_x/web/", None),
            ("/u/alex-way-too-long-username-33chars/web/", None),
            ("/jellyfin/u/alex/web/", None),
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                self.assertEqual(portal.people_short_target(path), expected)

    def test_people_bare_alias_redirects_only_known_usernames(self):
        handler = portal.AppliancePortalHandler.__new__(portal.AppliancePortalHandler)
        with patch("tools.people.known_aliases", return_value={"local", "alex"}):
            self.assertTrue(handler._people_bare_alias("/alex"))
            self.assertTrue(handler._people_bare_alias("/local"))
            self.assertFalse(handler._people_bare_alias("/mallory"))
            self.assertFalse(handler._people_bare_alias("/dashboard"))
            self.assertFalse(handler._people_bare_alias("/api"))
            self.assertFalse(handler._people_bare_alias("/u/alex"))
            self.assertFalse(handler._people_bare_alias("/alex/web/"))

    def test_player_user_endpoints_require_admin_and_same_origin(self):
        from tools import player_users
        listing = {"success": True, "revision": "fixture", "users": [], "enabled": True, "pinSignInEnabled": True}
        with patch.object(player_users, "list_users", return_value=listing) as read, patch.object(player_users, "mutate_user", return_value=listing) as write:
            self.assertEqual(self.request('/api/player-users')[0], 401)
            self.assertEqual(self.request('/api/player-users', 'POST', {'action': 'create'})[0], 401)
            read.assert_not_called(); write.assert_not_called()
            status, body, _ = self.request('/api/player-users', auth=True)
            self.assertEqual(status, 200); self.assertEqual(json.loads(body)['users'], [])
            self.assertEqual(self.request('/api/player-users', 'POST', {'action': 'create'}, auth=True, headers={'Origin': 'https://attacker.example'})[0], 403)
            write.assert_not_called()

    def test_appliance_startup_portal_cannot_save_or_launch_host_bootstrap(self):
        with patch.dict(os.environ, {"AIO_STARTUP_ONLY": "true"}), patch.object(portal.subprocess, "Popen") as start:
            self.assertEqual(portal.setup_snapshot()["status"], "running")
            with self.assertRaisesRegex(RuntimeError, "internal network"):
                portal.launch_setup()
            status, _, _ = self.request('/api/save-env', 'POST', {'TMDB_API_KEY': 'fixture'}, auth=True)
            self.assertEqual(status, 503)
            start.assert_not_called()

    def test_usenet_password_is_saved_privately_and_not_returned_by_env(self):
        status,_,_=self.request('/api/save-env','POST',{'USENET_ENABLED':'true','USENET_HOST':'news.fixture','USENET_USER':'fixture-user','USENET_PASS':'fixture$private\'"'},auth=True)
        self.assertEqual(status,200)
        status,body,_=self.request('/api/env',auth=True)
        self.assertEqual(status,200);self.assertNotIn('fixture$private',body.decode())
        result=json.loads(body);self.assertTrue(result['USENET_PASSWORD_SAVED']);self.assertEqual(result['USENET_USER'],'fixture-user')

    def test_integration_probes_use_container_ports(self):
        # Ten integrations: includes Transcoder sidecar in front of AIOStreams.
        self.assertEqual(len(portal.INTEGRATIONS), 10)
        expected = {
            "transcoder": 3001,
            "anime-meta": 8080,
            "pictorium": 8080,
        }
        actual = {host: port for _, host, port, _ in portal.INTEGRATIONS}
        self.assertEqual({host: actual[host] for host in expected}, expected)
        self.assertNotIn("infinidysk", actual)
        self.assertNotIn("stremthru", actual)
        self.assertNotIn("subsense", actual)
        # Mockup-9 infrastructure cards: separate card-only inventory,
        # deliberately outside INTEGRATIONS/HEALTH_PROBES.
        infra_hosts = {host for _, host, _, _ in portal.INFRA_SERVICES}
        self.assertEqual(infra_hosts, {"yomi", "shared-postgres", "shared-redis", "cloudflared"})
        self.assertTrue(infra_hosts.isdisjoint(actual))
        from init.service_inventory import HEALTH_PROBES, MANAGED_SERVICES
        # BttrSubs / redirects 302 -> /configure; probes must hit the raw-200 path.
        self.assertEqual(HEALTH_PROBES["bttrsubs"]["path"], "/manifest.json")
        self.assertTrue({"shared-postgres", "shared-redis", "cloudflared"} <= set(MANAGED_SERVICES))

    def test_diagnostics_redacts_provider_values(self):
        with patch.object(portal, "probe_integration", return_value={
            "name": "Prowlarr", "group": "Indexers", "reachable": True,
        }), patch.object(portal, "read_saved_env", return_value={
            "BASE_URL": "https://example.test",
            "TMDB_API_KEY": "tmdb-secret",
            "REALDEBRID_API_KEY": "provider-secret",
        }):
            status, body, _ = self.request("/api/diagnostics", auth=True)
        self.assertEqual(status, 200)
        payload = json.loads(body.decode())
        self.assertIn("TMDB_API_KEY", payload["configuredKeys"])
        self.assertNotIn("tmdb-secret", body.decode())
        self.assertEqual(payload["checks"][2]["status"], "ready")

    def test_proxy_config_and_update_plan_are_safe(self):
        status, body, _ = self.request("/api/proxy-config?format=traefik&base_url=https%3A%2F%2Faio.example.test", auth=True)
        self.assertEqual(status, 200)
        self.assertIn("Host(`aio.example.test`)", body.decode())
        status, body, _ = self.request("/api/update-plan", auth=True)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body.decode())["backupFirst"])

    def test_provider_validation_does_not_persist_key(self):
        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            status, body, _ = self.request(
                "/api/validate-provider", "POST",
                {"provider": "tmdb", "key": "not-saved"}, auth=True,
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode())["status"], "unavailable")

    def test_smoke_test_reports_playable_streams(self):
        response = type("Response", (), {
            "__enter__": lambda self: self,
            "__exit__": lambda self, *args: None,
            "read": lambda self: json.dumps({"streams": [{"url": "https://cdn.example.test/movie.mp4"}]}).encode(),
        })()
        with patch("urllib.request.urlopen", return_value=response):
            status, body, _ = self.request(
                "/api/smoke-test", "POST", {"kind": "movie", "id": "tt0133093"}, auth=True,
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode())["playableCount"], 1)

    def test_config_export_contains_presence_only(self):
        with patch.object(portal, "read_saved_env", return_value={"TMDB_API_KEY": "secret", "AIO_ANIME_REPLICAS": "0"}):
            status, body, _ = self.request("/api/config-export", auth=True)
        self.assertEqual(status, 200)
        payload = json.loads(body.decode())
        self.assertTrue(payload["secrets"]["TMDB_API_KEY"])
        self.assertEqual(payload["values"]["AIO_ANIME_REPLICAS"], "0")
        self.assertEqual(payload["values"]["AIO_TUNNEL_REPLICAS"], "0")
        self.assertNotIn("tmdb-secret", body.decode())

    def test_optimized_profile_export_uses_bootstrap_configuration(self):
        with patch.object(portal, "WEB_ROOT", str(Path(__file__).resolve().parents[1])), \
             patch("urllib.request.urlopen", side_effect=AssertionError("Export must not contact services")):
            status, body, headers = self.request("/api/export-profile", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="aio-local-optimized-profile.json"')
        payload = json.loads(body.decode())
        self.assertEqual(payload["format"], "aio-local-optimized-profile-v1")
        self.assertIn("services", payload["config"])

    def test_profile_export_after_restart_uses_saved_keys_without_mutating_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / '.env'
            env_file.write_text('PREMIUMIZE_API_KEY=saved-provider-fixture\nBASE_URL=https://watch.example.test\n')
            original = env_file.read_bytes()
            settings = {'PREMIUMIZE_API_KEY': 'saved-provider-fixture', 'BASE_URL': 'https://watch.example.test'}
            with patch.object(portal, 'WEB_ROOT', directory), \
                 patch.object(portal, 'read_saved_env', return_value=settings), \
                 patch.dict(os.environ, {'PREMIUMIZE_API_KEY': '', 'AIOMETADATA_HOST': '', 'AIO_SKIP_ENV_FILE': ''}), \
                 patch('urllib.request.urlopen', side_effect=AssertionError('No live profile expected')):
                before = dict(os.environ)
                result = portal.optimized_profile_export()
                self.assertEqual(dict(os.environ), before)
            self.assertEqual(env_file.read_bytes(), original)
            service = next(s for s in result['config']['services'] if s['id'] == 'premiumize')
            self.assertTrue(service['enabled'])
            self.assertEqual(service['credentials']['apiKey'], settings['PREMIUMIZE_API_KEY'])
            self.assertIn('PREMIUMIZE_API_KEY', result['providerKeys'])

    def test_profile_builder_keeps_concurrent_saved_settings_isolated(self):
        path = str(Path(__file__).resolve().parents[1] / 'init/bootstrap/setup_stack.py')
        with tempfile.TemporaryDirectory() as directory, patch.object(portal, 'WEB_ROOT', directory):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda key: portal.build_export_profile(path, {'PREMIUMIZE_API_KEY': key}),
                                        ['first-provider-fixture', 'second-provider-fixture']))
        keys = [next(s for s in result['services'] if s['id'] == 'premiumize')['credentials']['apiKey'] for result in results]
        self.assertEqual(keys, ['first-provider-fixture', 'second-provider-fixture'])

    def test_profile_builder_masks_child_errors_and_keeps_secrets_out_of_arguments(self):
        with patch.object(portal.subprocess, 'run', return_value=MagicMock(returncode=1, stderr='private-child-fixture')) as run:
            with self.assertRaisesRegex(RuntimeError, '^Profile builder is unavailable$'):
                portal.build_export_profile('builder.py', {'PREMIUMIZE_API_KEY': 'private-provider-fixture'})
            self.assertNotIn('private-provider-fixture', repr(run.call_args.args))
            self.assertEqual(run.call_args.kwargs['env']['AIO_SKIP_ENV_FILE'], 'true')

    def test_profile_export_failure_returns_one_error_response(self):
        with patch.object(portal, "optimized_profile_export", side_effect=RuntimeError("unavailable")):
            status, body, _ = self.request("/api/export-profile", auth=True)
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "The optimized profile is not available yet.")

    def test_config_import_rejects_unsafe_or_unknown_values(self):
        with patch.object(portal, "save_env_updates") as save:
            status, body, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {"BASE_URL": "https://example.test\nBAD"}},
                auth=True, headers={"Content-Type": "application/json"},
            )
        self.assertEqual(status, 400)
        save.assert_not_called()
        status, body, _ = self.request(
            "/api/config-import", "POST",
            {"format": "aio-local-config-v1", "values": {"NOT_ALLOWED": "x"}},
            auth=True, headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        status, body, _ = self.request(
            "/api/config-import", "POST",
            {"format": "aio-local-config-v1", "values": {"JELLYFIN_ENABLED": "true"}},
            auth=True, headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request(
            "/api/config-import", "POST",
            {"format": "aio-local-config-v1", "values": {
                "AIO_AUTO_REMOVE_DOWNLOADS": "true",
                "AIO_PRELOAD_STREAMS": "true",
                "AIO_AUTOPLAY_METHOD": "matchingIndex",
                "AIO_ARE_YOU_STILL_THERE": "true",
                "AIO_AYST_EPISODES": "5",
                "AIO_AYST_COOLDOWN_MINUTES": "30",
                "AIO_RESULT_LIMIT_GLOBAL": "50",
                "AIO_RESULT_LIMIT_RESOLUTION": "20",
                "AIO_PREFERRED_RESOLUTION": "1080p",
            }},
            auth=True, headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        # Blank limits mean uncapped and are accepted; invalid select and
        # number values are rejected like the other Tier 2 validations.
        status, body, _ = self.request(
            "/api/config-import", "POST",
            {"format": "aio-local-config-v1", "values": {
                "AIO_RESULT_LIMIT_GLOBAL": "",
                "AIO_RESULT_LIMIT_RESOLUTION": "",
            }},
            auth=True, headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        for values in (
                {"AIO_AUTOPLAY_METHOD": "bogus"},
                {"AIO_PREFERRED_RESOLUTION": "4K"},
                {"AIO_AYST_EPISODES": "0"},
                {"AIO_RESULT_LIMIT_GLOBAL": "-1"},
                {"AIO_AUTO_REMOVE_DOWNLOADS": "yes"}):
            with self.subTest(values=values):
                status, body, _ = self.request(
                    "/api/config-import", "POST",
                    {"format": "aio-local-config-v1", "values": values},
                    auth=True, headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 400)

    def test_machine_readable_health_endpoints(self):
        # /healthz stays public for probes; /version sits behind auth.
        status, body, _ = self.request("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode())["status"], "ok")
        status, body, _ = self.request("/version")
        self.assertEqual(status, 401)
        status, body, _ = self.request("/version", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode())["version"], portal.APP_VERSION)

    def test_manifest_readiness_requires_valid_manifest(self):
        manifest = {"id": "aio-local", "resources": [{"name": "stream"}]}
        response = type("Response", (), {
            "__enter__": lambda self: self,
            "__exit__": lambda self, *args: None,
            "read": lambda self: json.dumps(manifest).encode(),
        })()
        status, body, _ = self.request("/manifest-ready")
        self.assertEqual(status, 401)
        with patch("urllib.request.urlopen", return_value=response):
            status, body, _ = self.request("/manifest-ready", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode())["manifest"], "aio-local")

    def test_redact_log_path_masks_profile_credentials(self):
        self.assertEqual(
            portal.redact_log_path("/stremio/fixture-uuid/fixture-secret/meta.json"),
            "/stremio/[REDACTED]/meta.json")
        self.assertEqual(
            portal.redact_log_path("/jellyfin/fixture-uuid/fixture-secret/manifest.json"),
            "/jellyfin/[REDACTED]/manifest.json")
        self.assertEqual(portal.redact_log_path("/api/env"), "/api/env")

    def test_server_address_normalization(self):
        for value, expected in (("nas", "http://nas:3001"), ("172.20.0.2", "http://172.20.0.2:3001"),
                                ("172.200.1.2", "https://172.200.1.2"), ("[::1]", "http://[::1]:3001"),
                                ("https://example.org:3000/aio/", "https://example.org:3000/aio")):
            with self.subTest(value=value):
                self.assertEqual(portal.normalize_base_url(value), expected)

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        for name in ("index.html", "dashboard.html"):
            (cls.root / name).write_text("portal page")
        (cls.root / ".env").write_text("TEST_SECRET=hidden\n")
        (cls.root / "assets").mkdir()
        (cls.root / "assets/test.png").write_bytes(b"image")
        (cls.root / "data").mkdir()
        (cls.root / "data/db.sqlite").write_text("private database")
        cls.settings = patch.multiple(portal, WEB_ROOT=str(cls.root),
                                     ENV_PATH=str(cls.root / ".env"),
                                     ENV_EXAMPLE_PATH=str(cls.root / ".env.example"),
                                     PREFERENCES_FILE=str(cls.root / "data/player_preferences.json"),
                                     _PLAYER_PREFS_MEMORY_CACHE=None)
        cls.settings.start()
        cls.auth_env = patch.dict(os.environ, {"ADDON_PASSWORD": "test-password", "PORTAL_AUTH_REQUIRED": "true"})
        cls.auth_env.start()
        cls.server = portal.ThreadingHTTPServer(("127.0.0.1", 0), portal.AppliancePortalHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.settings.stop()
        cls.auth_env.stop()
        cls.temp.cleanup()

    def setUp(self):
        portal.AUTH_FAILURES.clear()

    def request(self, path, method="GET", data=None, auth=False, headers=None):
        request_headers = dict(headers or {})
        if auth:
            request_headers["Authorization"] = "Basic " + base64.b64encode(b"admin:test-password").decode()
        if isinstance(data, (bytes, str)):
            body = data.encode("utf-8") if isinstance(data, str) else data
        else:
            body = json.dumps(data) if data is not None else None
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        connection.request(method, path, body, request_headers)
        try:
            response = connection.getresponse()
            result = response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()
        return result

    def test_cache_cleanup_requires_post(self):
        with patch("tools.clean_cache.clean_stack_cache") as clean:
            status, body, _ = self.request("/api/clean-cache",auth=True)
        self.assertEqual(status,405)
        clean.assert_not_called()

    def test_maintenance_does_not_confuse_configured_keys_with_authorization(self):
        with patch.object(portal,"read_saved_env",return_value={"PREMIUMIZE_API_KEY":"fixture-private","TMDB_API_KEY":"fixture-meta"}):
            status,body,_=self.request('/api/maintenance',auth=True)
        payload=json.loads(body)
        self.assertEqual(status,200)
        self.assertTrue(payload['readiness']['providerConfigured'])
        self.assertEqual(payload['readiness']['authorization'],'not_tested')
        self.assertEqual(payload['readiness']['playback'],'not_tested')
        self.assertNotIn(b'fixture-private',body)
        self.assertEqual(self.request('/api/maintenance',auth=False)[0],401)

    def test_public_health_and_pages(self):
        for path in ("/healthz", "/", "/dashboard", "/admin", "/assets/test.png"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, auth=True)[0], 200)

    def test_private_files_and_directories_blocked(self):
        for path in ("/.env", "/%2eenv", "/data/db.sqlite", "/.git/config", "/", "/templates/"):
            for method in ("GET", "HEAD"):
                if path == "/" and method == "GET":
                    continue
                with self.subTest(path=path, method=method):
                    self.assertEqual(self.request(path, method)[0], 404)

    def test_static_symlink_cannot_expose_env(self):
        link = self.root / "assets/leak.png"
        try:
            link.symlink_to(self.root / ".env")
        except OSError:
            self.skipTest("Symlinks require elevated privileges on Windows")
        try:
            self.assertEqual(self.request("/assets/leak.png")[0], 404)
        finally:
            if link.is_symlink() or link.exists():
                link.unlink()

    def test_api_requires_authentication(self):
        for path in ("/api/env", "/api/status", "/api/logs", "/api/manifest-info", "/api/templates", "/api/setup-status", "/api/integrations"):
            self.assertEqual(self.request(path)[0], 401)
        self.assertEqual(self.request("/api/save", "POST", {})[0], 401)
        self.assertEqual(self.request("/api/setup", "POST")[0], 401)

    def test_open_portal_access_when_auth_disabled(self):
        # PORTAL_AUTH_REQUIRED must be an explicit opt-out; the compose and
        # .env.example defaults are true, and unrecognized values fail closed.
        with patch.dict(os.environ, {"PORTAL_AUTH_REQUIRED": "false", "ADDON_PASSWORD": ""}):
            with patch.object(portal.subprocess, "run", side_effect=OSError()), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
                for path in ("/", "/dashboard", "/admin", "/api/env", "/api/status"):
                    status, body, _ = self.request(path, auth=False)
                    self.assertEqual(status, 200, f"Path {path} failed with status {status}")
                status, _, _ = self.request("/api/save-env", "POST", {"BASE_URL": "http://127.0.0.1:3001"}, auth=False)
                self.assertEqual(status, 200)

    def test_auth_fails_closed_on_unrecognized_values(self):
        # Typos, whitespace, and unrecognized words must never disable auth.
        with patch.object(portal.subprocess, "run", side_effect=OSError()), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
            for raw in ("tru", "on", "enabled", " "):
                with patch.dict(os.environ, {"PORTAL_AUTH_REQUIRED": raw, "ADDON_PASSWORD": "test-password"}):
                    self.assertEqual(self.request("/api/env", auth=False)[0], 401)
            # Only explicit opt-outs open the portal.
            for raw in ("false", "0", "no", "off"):
                with patch.dict(os.environ, {"PORTAL_AUTH_REQUIRED": raw, "ADDON_PASSWORD": "test-password"}):
                    self.assertEqual(self.request("/api/env", auth=False)[0], 200)

    def test_config_bundle_raw_requires_post(self):
        # The bundle carries every configured secret; a drive-by GET must be
        # refused and only the same-origin POST flow may fetch it.
        self.assertEqual(self.request("/api/config-bundle-raw", auth=True)[0], 405)
        status, _, _ = self.request("/api/config-bundle-raw", "POST", {}, auth=True)
        self.assertEqual(status, 200)

    def test_templates_require_authentication(self):
        template = self.root / "templates" / "auth-gate.json"
        template.parent.mkdir(parents=True, exist_ok=True)
        template.write_text("{}")
        self.assertEqual(self.request("/templates/auth-gate.json", auth=False)[0], 401)
        self.assertEqual(self.request("/templates/auth-gate.json", method="HEAD", auth=False)[0], 401)
        self.assertEqual(self.request("/templates/missing.json", method="HEAD", auth=False)[0], 401)
        status, _, _ = self.request("/templates/auth-gate.json", auth=True)
        self.assertEqual(status, 200)
        head_status, _, _ = self.request("/templates/auth-gate.json", method="HEAD", auth=True)
        self.assertEqual(head_status, 200)

    def test_password_policy_rejects_short_and_common_passwords(self):
        # Minimum length twelve plus a common-password denylist; the refusal
        # never echoes the rejected value back.
        with patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal, "save_env_updates") as save:
            for bad in ("short12", "password1234", "adminpassword", "123456789012", "supersecretkey"):
                status, body, _ = self.request("/api/save-env", "POST", {"ADDON_PASSWORD": bad}, auth=True)
                self.assertEqual(status, 400, f"{bad} must be rejected")
                self.assertNotIn(bad.encode(), body)
            save.assert_not_called()
            status, _, _ = self.request("/api/save-env", "POST",
                                         {"ADDON_PASSWORD": "vault-harbor-ember-91"}, auth=True)
            self.assertEqual(status, 200)
            save.assert_called_once()

    def test_setup_launch_status(self):
        with patch.object(portal, "launch_setup", return_value=True):
            self.assertEqual(self.request("/api/setup", "POST", auth=True)[0], 202)
        with patch.object(portal, "launch_setup", return_value=False):
            self.assertEqual(self.request("/api/setup", "POST", auth=True)[0], 409)

    def test_export_requires_valid_manifest(self):
        with patch.object(portal.urllib.request, "urlopen", side_effect=OSError("offline")):
            self.assertEqual(self.request("/api/export-manifest", auth=True)[0], 503)

    def test_manifest_info_is_read_only(self):
        with patch.object(portal.subprocess, "Popen") as process, patch.object(portal.urllib.request, "urlopen") as network:
            self.assertEqual(self.request("/api/manifest-info", auth=True)[0], 200)
            process.assert_not_called()
            network.assert_not_called()

    def test_configured_controller_handles_setup_and_status(self):
        with patch.dict(portal.os.environ, {"COMPOSE_CONTROL_SOCKET": "/test/socket"}), patch.object(portal, "control_request", return_value=(202, {"success": True})) as control:
            self.assertTrue(portal.launch_setup())
            control.assert_called_with("POST", "/apply")
        with patch.dict(portal.os.environ, {"COMPOSE_CONTROL_SOCKET": "/test/socket"}), patch.object(portal, "control_request", return_value=(200, {"status": "running"})):
            self.assertEqual(portal.setup_snapshot()["status"], "running")

    def test_unavailable_controller_returns_service_unavailable(self):
        with patch.dict(portal.os.environ, {"COMPOSE_CONTROL_SOCKET": "/test/socket"}), patch.object(portal, "control_request", side_effect=OSError("offline")):
            self.assertEqual(self.request("/api/setup-status", auth=True)[0], 503)
            self.assertEqual(self.request("/api/setup", "POST", auth=True)[0], 503)

    def test_public_addresses_follow_base_without_overwriting_custom_hosts(self):
        portal.save_env_updates({"BASE_URL": "http://oldnas:3000", "AIOMETADATA_HOST": "http://oldnas:4005", "TORRENTIO_URL": "https://player.example.org"})
        self.assertEqual(self.request("/api/save", "POST", {"BASE_URL": "http://newnas:3000"}, True)[0], 200)
        content = (self.root / ".env").read_text()
        self.assertIn("AIOMETADATA_HOST=http://newnas:4005", content)
        self.assertIn("TORRENTIO_URL=https://player.example.org", content)

    def test_authorized_templates(self):
        self.assertEqual(self.request("/api/templates", auth=True)[0], 200)

    def test_page_prompts_for_login(self):
        status, _, headers = self.request("/")
        self.assertEqual(status, 401)
        self.assertIn("WWW-Authenticate", headers)

    def test_transcoder_options_survive_import_and_reload(self):
        options = {
            "TRANSCODER_HWACCEL": "none", "TRANSCODER_PREFERRED_LANG": "jpn,eng",
            "TRANSCODER_MAX_BITRATE": "5M", "TRANSCODER_MAX_HEIGHT": "720",
            "TRANSCODER_CACHE_MB": "512",
        }
        with patch.dict(os.environ), tempfile.TemporaryDirectory() as tmp:
            with patch.object(portal, "ENV_PATH", str(Path(tmp) / ".env")):
                status, _, _ = self.request("/api/config-import", "POST", {
                    "format": "aio-local-config-v1", "values": options,
                }, auth=True)
                self.assertEqual(status, 200)
                status, body, _ = self.request("/api/env", auth=True)
                self.assertEqual(status, 200)
                restored = json.loads(body)
                self.assertEqual({k: restored[k] for k in options}, options)

    def test_env_read_skips_service_probes(self):
        with patch.object(portal.subprocess, "run") as command, patch.object(portal.urllib.request, "urlopen") as probe:
            self.assertEqual(self.request("/api/env", auth=True)[0], 200)
            command.assert_not_called()
            probe.assert_not_called()

    def test_saved_credentials_are_never_returned_to_browser(self):
        portal.save_env_updates({"TEST_SECRET": "private-test-value", "PREMIUMIZE_API_KEY": "private-provider-key", "SIMKL_CLIENT_ID": "simkl-id-value", "ANILIST_TOKEN": "anilist-token-value"})
        for path in ("/api/env", "/api/status"):
            with patch.object(portal.subprocess, "run", side_effect=OSError()), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
                status, body, _ = self.request(path, auth=True)
            self.assertEqual(status, 200)
            self.assertNotIn(b"private-test-value", body)
            self.assertNotIn(b"private-provider-key", body)
            self.assertNotIn(b"simkl-id-value", body)
            self.assertNotIn(b"anilist-token-value", body)
            result = json.loads(body)
            state = result if path == "/api/env" else result["env"]
            self.assertIn("PREMIUMIZE_API_KEY", state["configuredKeys"])
            self.assertIn("SIMKL_CLIENT_ID", state["configuredKeys"])
            self.assertIn("ANILIST_TOKEN", state["configuredKeys"])
            self.assertNotIn("PREMIUMIZE_API_KEY", state)
            self.assertNotIn("SIMKL_CLIENT_ID", state)
            self.assertNotIn("ANILIST_TOKEN", state)

    def test_cross_origin_write_blocked(self):
        self.assertEqual(self.request("/api/save", "POST", {}, True,
                                      {"Origin": "https://untrusted.example"})[0], 403)

    def test_authentication_rate_limit(self):
        portal.AUTH_FAILURES.clear()
        for _ in range(portal.AUTH_FAILURE_LIMIT):
            self.assertEqual(self.request("/api/status")[0], 401)
        self.assertEqual(self.request("/api/status")[0], 429)
        portal.AUTH_FAILURES.clear()

    def test_no_wildcard_cors_or_cache(self):
        headers = self.request("/healthz")[2]
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_assets_cache_control_headers(self):
        headers = self.request("/assets/test.png")[2]
        self.assertEqual(headers.get("Cache-Control"), "no-cache, no-store, must-revalidate")

    def test_invalid_config_does_not_change_file(self):
        before = (self.root / ".env").read_bytes()
        for value in ([1], {"bad-key": "x"}, {"KEY": "x\nINJECTED=yes"},
                      {"KEY": {"nested": 1}}, {"KEY": "${HOST_SECRET}"}):
            self.assertEqual(self.request("/api/save", "POST", value, True)[0], 400)
            self.assertEqual((self.root / ".env").read_bytes(), before)

    def test_save_preserves_existing_settings_without_spawning_processes(self):
        with patch.object(portal.subprocess, "Popen") as launch:
            status, body, _ = self.request("/api/save", "POST", {"TMDB_API_KEY": "test"}, True)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(body)["applied"])
            launch.assert_not_called()
        content = (self.root / ".env").read_text()
        self.assertIn("TEST_SECRET=hidden", content)
        self.assertEqual(content.count("TMDB_API_KEY="), 1)

    def test_concurrent_saves_retain_all_keys(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda number: portal.save_env_updates({f"CONCURRENT_{number}": str(number)}), range(20)))
        content = (self.root / ".env").read_text()
        for number in range(20):
            self.assertIn(f"CONCURRENT_{number}={number}\n", content)

    def test_derive_aiometadata_host(self):
        self.assertEqual(portal.derive_aiometadata_host("http://localhost:3000"), "http://localhost:4005")
        self.assertEqual(portal.derive_aiometadata_host("http://192.168.1.50:3000"), "http://192.168.1.50:4005")
        self.assertEqual(portal.derive_aiometadata_host("https://aio.example.com"), "https://aiometa.example.com")
        self.assertEqual(portal.derive_aiometadata_host("https://stream.example.com"), "https://aiometa.stream.example.com")
        self.assertEqual(portal.derive_aiometadata_host("https://aio.example.com", "https://custom-meta.example.com"), "https://custom-meta.example.com")

    def test_aiostreams_admin_url(self):
        # BASE_URL on a different host than the request host is kept as-is
        # (it routes to AIOStreams itself).
        self.assertEqual(
            portal.aiostreams_admin_url("https://aio.example.com", "https://aio.example.com", "localhost:8080", 3001),
            "https://aio.example.com/admin",
        )
        # BASE_URL pointing back at this portal would serve the portal's own
        # dashboard at /admin — link the direct AIOStreams port instead.
        self.assertEqual(
            portal.aiostreams_admin_url("https://aio.example.com", "https://aio.example.com", "aio.example.com", 3001),
            "https://aio.example.com:3001/admin",
        )
        self.assertEqual(
            portal.aiostreams_admin_url("https://aio.example.com", "https://AIO.Example.COM", "aio.example.com:8080", 3001),
            "https://aio.example.com:3001/admin",
        )
        # No configured BASE_URL: dashboard_origin already produced the
        # direct origin, so /admin on it is correct.
        self.assertEqual(
            portal.aiostreams_admin_url("http://192.168.1.5:3001", "", "192.168.1.5:8080", 3001),
            "http://192.168.1.5:3001/admin",
        )
        # Invalid configured port falls back to 3001; IPv6 hosts stay bracketed.
        self.assertEqual(
            portal.aiostreams_admin_url("https://aio.example.com", "https://aio.example.com", "aio.example.com", "junk"),
            "https://aio.example.com:3001/admin",
        )
        self.assertEqual(
            portal.aiostreams_admin_url("https://[fd00::1]", "https://[fd00::1]", "[fd00::1]:8080", 3001),
            "https://[fd00::1]:3001/admin",
        )

    def test_engine_status_dto(self):
        payload = {
            "program": {"running": True, "pid": 4242, "error": "boom at /secret/path",
                        "info": {"version": "1.2.3", "uptimeMs": 3661000, "memory": 99}},
            "engines": {
                "usenet": {"state": "running", "error": "x", "route": {"via": "wireguard", "host": "proxy.internal", "live": {"bind": {"address": "10.0.0.5"}}}},
                "torrent": {"state": "off", "route": {"via": "direct"}},
            },
            "library": {"usenet": {"total": 12, "importing": 1}, "torrent": {"total": 3, "importing": 0}},
            "disk": {"usenet": {"cache": 100, "nzbs": 5, "rebuilt": 2}, "torrent": None},
        }
        dto = portal._engine_status_dto(payload)
        self.assertEqual(dto, {
            "available": True,
            "program": {"running": True, "version": "1.2.3", "uptimeMs": 3661000},
            "engines": {"usenet": {"state": "running", "via": "wireguard"}, "torrent": {"state": "off", "via": "direct"}},
            "library": {"usenet": {"total": 12, "importing": 1}, "torrent": {"total": 3, "importing": 0}},
            "disk": {"usenet": {"cache": 100, "nzbs": 5, "rebuilt": 2}, "torrent": None},
        })
        # Nothing sensitive leaks into the browser-facing DTO.
        dumped = json.dumps(dto)
        self.assertNotIn("proxy.internal", dumped)
        self.assertNotIn("/secret/path", dumped)
        self.assertNotIn("4242", dumped)
        self.assertNotIn("10.0.0.5", dumped)
        # Garbage in -> safe defaults, never an exception.
        empty = portal._engine_status_dto({"program": None, "engines": [], "disk": {"usenet": "x"}})
        self.assertTrue(empty["available"])
        self.assertEqual(empty["program"], {"running": False, "version": None, "uptimeMs": None})
        self.assertEqual(empty["engines"]["usenet"], {"state": "off", "via": None})
        self.assertIsNone(empty["disk"]["usenet"])

    def test_manifest_info_includes_aiometadata_subdomain_and_manifest(self):
        portal.save_env_updates({"BASE_URL": "https://aio.example.com", "AIOMETADATA_PROFILE_UUID": "test-uuid-123", "AIOMETADATA_APPLIED_TEMPLATE": "", "JELLYFIN_ENABLED": "true"})
        status, body, _ = self.request("/api/manifest-info", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("aiometadataHost"), "https://aiometa.example.com")
        self.assertEqual(data.get("aiometadataManifest"), "https://aiometa.example.com/stremio/test-uuid-123/manifest.json")
        self.assertEqual(data.get("aiometadataAppliedTemplate"), "")
        self.assertEqual(data["aiometadataConfigure"], "https://aiometa.example.com/stremio/test-uuid-123/configure")
        self.assertEqual(data["aiostreamsDashboard"], "https://aio.example.com/admin")
        self.assertIsNone(data["jellyfinUser"])
        self.assertEqual(data["jellyfinServer"], "https://aio.example.com/jellyfin")
        self.assertEqual(data["jellyfinWebPlayer"], "https://aio.example.com/jellyfin/web")
        self.assertEqual(data["jellyfinQuickConnect"], "https://aio.example.com/jellyfin/quickconnect")
        self.assertEqual(data["officialWebPlayer"], "https://web.aiostreams.org")
        self.assertEqual(data["watchUrl"], "/watch/")
        self.assertTrue(data["jellyfinEnabled"])
        self.assertNotIn("addonPassword", data)

        portal.save_env_updates({"JELLYFIN_ENABLED": "false"})
        status, body, _ = self.request("/api/manifest-info", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertFalse(data["jellyfinEnabled"])

        # Auto-login URL when UUID and encrypted password are configured
        portal.save_env_updates({
            "JELLYFIN_ENABLED": "true",
            "DEFAULT_AIO_UUID": "test-user-uuid",
            "DEFAULT_AIO_ENCRYPTED_PASSWORD": "enc-pass-123"
        })
        status, body, headers = self.request("/api/manifest-info", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["jellyfinUser"], "test-user-uuid")
        self.assertNotIn("addonPassword", data)
        self.assertNotIn("jellyfinPassword", data)
        self.assertEqual(data["jellyfinServer"], "https://aio.example.com/jellyfin/test-user-uuid/enc-pass-123")
        self.assertEqual(data["jellyfinWebPlayer"], "https://aio.example.com/jellyfin/test-user-uuid/enc-pass-123/web/")

        # Special characters in mount tokens are URL-encoded.
        portal.save_env_updates({
            "DEFAULT_AIO_UUID": "user/one",
            "DEFAULT_AIO_ENCRYPTED_PASSWORD": "enc+pass?two#3"
        })
        status, body, _ = self.request("/api/manifest-info", auth=True)
        self.assertEqual(status, 200)
        encoded_data = json.loads(body)
        self.assertEqual(encoded_data["directManifest"], "https://aio.example.com/stremio/user%2Fone/enc%2Bpass%3Ftwo%233/manifest.json")
        self.assertEqual(encoded_data["jellyfinWebPlayer"], "https://aio.example.com/jellyfin/user%2Fone/enc%2Bpass%3Ftwo%233/web/")
        self.assertEqual(encoded_data["jellyfinWebPlayerProxy"], "/jellyfin/user%2Fone/enc%2Bpass%3Ftwo%233/web/")
        ui_url = portal.service_ui_url("aiostreams", "localhost", {}, install_info={"uuid": "install/u", "encrypted_password": "tok+1"})
        self.assertTrue(ui_url.endswith("/stremio/install%2Fu/tok%2B1/configure"))
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self';", csp)
        self.assertIn("frame-src 'self' http: https: about:;", csp)
        self.assertNotIn("'unsafe-eval'", csp)
        self.assertNotIn("default-src 'self' 'unsafe-inline'", csp)

    def test_admin_password_saved_as_write_only_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text("ADDON_PASSWORD=test-password\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_path)), patch.dict(os.environ, {}):
                status, _, _ = self.request("/api/save-env", "POST", {"ADDON_PASSWORD": "bad,password"}, auth=True)
                self.assertEqual(status, 400)
                status, _, _ = self.request("/api/save-env", "POST", {"ADDON_PASSWORD": "fixture-new-password"}, auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(portal.read_saved_env()["AIO_PASSWORD_PREVIOUS"], "test-password")
                auth = "Basic " + base64.b64encode(b"admin:fixture-new-password").decode()
                status, body, _ = self.request("/api/manifest-info", headers={"Authorization": auth})
                self.assertEqual(status, 200)
                self.assertNotIn(b"fixture-new-password", body)
                self.assertNotIn(b"test-password", body)

    def test_rotation_back_restamps_true_previous_password(self):
        # Rotate-back: the sticky stamp from the forward rotation equals
        # the password now being saved. The stamp must become the
        # password being replaced, not the stale stamp itself.
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text("ADDON_PASSWORD=test-password\nAIO_PASSWORD_PREVIOUS=fixture-new-password\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_path)), patch.dict(os.environ, {}):
                status, _, _ = self.request("/api/save-env", "POST", {"ADDON_PASSWORD": "fixture-new-password"}, auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(portal.read_saved_env()["AIO_PASSWORD_PREVIOUS"], "test-password")

    def test_dashboard_links_on_fresh_lan_install(self):
        with tempfile.TemporaryDirectory() as temp:
            env_path = Path(temp) / ".env"
            env_path.write_text("BASE_URL=https://aio.yourdomain.com\nPORT_AIOSTREAMS=13001\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_path)):
                status, body, _ = self.request("/api/manifest-info", auth=True, headers={"Host": "192.168.1.20:8088"})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["aiostreamsConfigure"], "http://192.168.1.20:13001/configure")
        self.assertEqual(data["aiometadataConfigure"], "http://192.168.1.20:4005/configure")
        self.assertIsNone(data["aiometadataManifest"])

    def test_service_ui_links_respect_port_and_proxy_overrides(self):
        env = {"PORT_BTTRSUBS": "17000", "UI_PROWLARR_URL": "https://prowlarr.example.net"}
        self.assertEqual(portal.service_ui_url("bttrsubs", "nas.lan:8088", env), "http://nas.lan:17000/configure")
        self.assertEqual(portal.service_ui_url("prowlarr", "nas.lan:8088", env), "https://prowlarr.example.net")
        self.assertIsNone(portal.service_ui_url("zilean", "nas.lan:8088", env))

    def test_failed_replace_preserves_original(self):
        before = (self.root / ".env").read_bytes()
        with patch.object(portal.os, "replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                portal.save_env_updates({"DISK_TEST": "value"})
        self.assertEqual((self.root / ".env").read_bytes(), before)
        self.assertEqual(list(self.root.glob(".env-*")), [])

    def test_backup_endpoint_requires_auth_and_serves_archive(self):
        self.assertEqual(self.request("/api/backup", "POST", auth=False)[0], 401)
        self.assertEqual(self.request("/api/backup", "GET", auth=True)[0], 405)
        backup_dir = self.root / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        fake_archive = backup_dir / "aio-backup-20261101-000000.tar.gz"
        fake_archive.write_bytes(b"\x1f\x8b\x08mock_gzip_data")
        with patch("tools.backup.create_backup", return_value=fake_archive) as create:
            status, body, headers = self.request("/api/backup", "POST", auth=True)
        create.assert_called_once()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/gzip")
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(body, b"\x1f\x8b\x08mock_gzip_data")

    def test_export_aiometadata_serves_json(self):
        status, body, headers = self.request("/api/export-aiometadata", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertIn("aio-local-aiometadata-profile.json", headers["Content-Disposition"])
        data = json.loads(body)
        self.assertTrue(isinstance(data, dict))

    def test_aiometadata_template_saved_and_returned_in_env(self):
        portal.save_env_updates({"AIOMETADATA_APPLIED_TEMPLATE": ""})
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {"AIOMETADATA_TEMPLATE": "tamtaro-aiometadata-without-anime.json"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("AIOMETADATA_TEMPLATE"), "tamtaro-aiometadata-without-anime.json")
        self.assertEqual(data.get("AIOMETADATA_APPLIED_TEMPLATE"), "")
        status, _, _ = self.request(
            "/api/save-env", "POST",
            {"AIOMETADATA_APPLIED_TEMPLATE": "unconfirmed.json"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)

    def test_aiometadata_service_ui_url_resolves_profile(self):
        env_with_uuid = {"PORT_AIOMETADATA": "4005", "AIOMETADATA_PROFILE_UUID": "test-prof-uuid-456"}
        self.assertEqual(
            portal.service_ui_url("aiometadata", "localhost:8088", env_with_uuid),
            "http://localhost:4005/stremio/test-prof-uuid-456/configure"
        )
        env_no_uuid = {"PORT_AIOMETADATA": "4005"}
        self.assertEqual(
            portal.service_ui_url("aiometadata", "localhost:8088", env_no_uuid),
            "http://localhost:4005/configure"
        )

    def test_aiometadata_apply_template_endpoint(self):
        # 1. Invalid template filename rejected
        status, _, _ = self.request(
            "/api/aiometadata/apply-template", "POST",
            {"template": "../../malicious.json"}, auth=True
        )
        self.assertEqual(status, 400)

        # 2. Valid template application with mocked AIOMetadata response
        mock_aiom_resp = io.BytesIO(json.dumps({"success": True, "userUUID": "applied-uuid-789"}).encode("utf-8"))
        mock_aiom_resp.status = 200
        prev_uuid = os.environ.get("AIOMETADATA_PROFILE_UUID")
        try:
            with patch("urllib.request.urlopen", return_value=mock_aiom_resp):
                status, body, _ = self.request(
                    "/api/aiometadata/apply-template", "POST",
                    {"template": "grabberhawk-aiometadata-config.json"}, auth=True
                )
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertTrue(data.get("success"))
                self.assertEqual(data.get("uuid"), "applied-uuid-789")
                self.assertEqual(portal.read_saved_env().get("AIOMETADATA_APPLIED_TEMPLATE"), "grabberhawk-aiometadata-config.json")
                self.assertIn("/stremio/applied-uuid-789/configure", data.get("configureUrl"))
        finally:
            if prev_uuid:
                portal.save_env_updates({"AIOMETADATA_PROFILE_UUID": prev_uuid})
            else:
                os.environ.pop("AIOMETADATA_PROFILE_UUID", None)

    def test_metadata_update_preserves_identity_and_accounts(self):
        saved = {"AIOMETADATA_PROFILE_UUID": "existing-profile", "TMDB_API_KEY": "fixture"}
        loaded = {"success": True, "config": {"configVersion": 42,
                  "apiKeys": {"traktTokenId": "saved-link"}, "jellyfinUsers": [{"id": "mine"}]}}
        with patch.object(portal, "read_saved_env", return_value=saved), \
             patch.object(portal, "request_metadata", side_effect=[loaded, {"success": True, "userUUID": "existing-profile"}]) as upstream, \
             patch.object(portal, "save_env_updates") as persist:
            status, body, _ = self.request("/api/aiometadata/apply-template", "POST",
                {"template": "tamtaro-aiometadata-with-anime.json"}, auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(upstream.call_count, 2)
        update = upstream.call_args
        self.assertTrue(update.args[0].endswith("/update/existing-profile"))
        self.assertEqual(update.args[2], "PUT")
        self.assertEqual(update.args[1]["baseVersion"], 42)
        self.assertEqual(update.args[1]["config"]["apiKeys"]["traktTokenId"], "saved-link")
        self.assertEqual(update.args[1]["config"]["jellyfinUsers"], [{"id": "mine"}])
        persist.assert_called_once()
        self.assertEqual(persist.call_args.args[0]["AIOMETADATA_APPLIED_TEMPLATE"], "tamtaro-aiometadata-with-anime.json")

    def test_metadata_failed_update_never_creates_replacement_profile(self):
        from tools.metadata_config import MetadataRequestError
        for failure in (400, 401, 409, 504):
            with self.subTest(failure=failure), \
                 patch.object(portal, "read_saved_env", return_value={"AIOMETADATA_PROFILE_UUID": "existing-profile"}), \
                 patch.object(portal, "request_metadata", side_effect=[
                     {"success": True, "config": {}}, MetadataRequestError(failure)]) as upstream, \
                 patch.object(portal, "save_env_updates") as persist:
                status, body, _ = self.request("/api/aiometadata/apply-template", "POST",
                    {"template": "tamtaro-aiometadata-with-anime.json"}, auth=True)
                self.assertEqual(status, 422 if failure == 401 else failure)
                self.assertEqual(json.loads(body)["upstreamStatus"], failure)
                self.assertEqual(upstream.call_count, 2)
                persist.assert_not_called()

    def test_metadata_failed_load_never_overwrites_profile(self):
        from tools.metadata_config import MetadataRequestError
        with patch.object(portal, "read_saved_env", return_value={"AIOMETADATA_PROFILE_UUID": "existing-profile"}), \
             patch.object(portal, "request_metadata", side_effect=MetadataRequestError(401)) as upstream, \
             patch.object(portal, "save_env_updates") as persist:
            status, body, _ = self.request("/api/aiometadata/apply-template", "POST", {}, auth=True)
        self.assertEqual(status, 422)
        self.assertEqual(upstream.call_count, 1)
        persist.assert_not_called()

    def test_aniskip_endpoint_cors_and_skip_times(self):
        status, _, headers = self.request("/api/aniskip?id=tt9335498&season=1&episode=1", method="OPTIONS")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

        with patch.object(portal, "resolve_mal_id", return_value=38000), \
             patch.object(portal, "get_aniskip_times", return_value={
                 "found": True,
                 "results": [{"skipType": "op", "interval": {"startTime": 5, "endTime": 95}}]
             }):
            status, body, headers = self.request("/api/aniskip?id=tt9335498:1:1", method="GET")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
            data = json.loads(body)
            self.assertTrue(data.get("found"))
            self.assertEqual(data.get("malId"), 38000)
            self.assertEqual(len(data.get("results")), 1)

    def test_webhook_test_endpoint(self):
        with patch.object(portal, "dispatch_webhook_notification", return_value=(True, "Delivered")):
            status, body, _ = self.request("/api/webhook-test", "POST", {"url": "https://discord.com/api/webhooks/mock"}, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))

    def test_health_stats_endpoint(self):
        self.assertEqual(self.request("/api/health-stats", auth=False)[0], 401)
        with patch("tools.resources.get_stack_resources", return_value={"success": True, "container_count": 22, "containers": []}), \
             patch("tools.backup.get_backup_telemetry", return_value={"count": 2, "total_size_mb": 15.4}), \
             patch("tools.watchdog.get_watchdog_telemetry", return_value={"status": "active", "healthy_count": 14, "total_services": 14, "last_probe": "2026-11-09T00:00:00Z", "zilean_stats": {"healthy": True}, "indexer_health": {"healthy_indexers": 4}}), \
             patch("tools.watchdog.get_zilean_stats", return_value={"healthy": True, "engine": "DMM Hash Search (Active)", "latency_ms": 12.0}), \
             patch("tools.watchdog.check_prowlarr_indexers", return_value={"total_indexers": 4, "healthy_indexers": 4, "degraded_indexers": []}):
            status, body, _ = self.request("/api/health-stats", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))
            self.assertEqual(data["resources"]["container_count"], 22)
            self.assertEqual(data["backup"]["count"], 2)
            self.assertEqual(data["watchdog"]["healthy_count"], 14)

    def test_watchdog_endpoint(self):
        self.assertEqual(self.request("/api/watchdog", auth=False)[0], 401)
        with patch("tools.watchdog.get_watchdog_telemetry", return_value={"status": "active", "overall": "healthy"}):
            status, body, _ = self.request("/api/watchdog", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("overall"), "healthy")

        with patch("tools.watchdog.probe_all_services", return_value={"overall_status": "healthy", "healthy_count": 14, "total_services": 14}):
            status, body, _ = self.request("/api/watchdog", "POST", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("healthy_count"), 14)

    def test_backups_list_and_prune_endpoints(self):
        self.assertEqual(self.request("/api/backups", auth=False)[0], 401)
        with patch("tools.backup.get_backup_telemetry", return_value={"count": 3, "total_size_mb": 25.0}):
            status, body, _ = self.request("/api/backups", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("count"), 3)

        with patch("tools.backup.prune_backups", return_value={"retained": ["a", "b"], "pruned": ["c"], "keep_last": 2}):
            status, body, _ = self.request("/api/backups/prune", "POST", {"keep_last": 2}, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(len(data.get("pruned")), 1)

    def test_zilean_stats_endpoint(self):
        self.assertEqual(self.request("/api/zilean-stats", auth=False)[0], 401)
        with patch("tools.watchdog.get_zilean_stats", return_value={"healthy": True, "engine": "DMM Hash Search (Active)", "latency_ms": 12.0}):
            status, body, _ = self.request("/api/zilean-stats", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))
            self.assertTrue(data["stats"]["healthy"])

    def test_lumiere_stats_endpoint(self):
        self.assertEqual(self.request("/api/lumiere/stats", auth=False)[0], 401)
        with patch("urllib.request.urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({
                "phase": "idle",
                "index": {"ready": True, "generationId": "gen-test-123"}
            }).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            status, body, _ = self.request("/api/lumiere/stats", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))
            self.assertTrue(data.get("ready"))
            self.assertEqual(data.get("phase"), "idle")

    def test_lumiere_cached_manifest_does_not_claim_service_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "data/lumiere-db/search/generation/manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"docs": 0, "indexVersion": "cached-generation"}))
            with patch.object(portal, "WEB_ROOT", directory), \
                 patch("urllib.request.urlopen", side_effect=OSError("offline")):
                status, body, _ = self.request("/api/lumiere/stats", auth=True)
            self.assertEqual(status, 200)
            result = json.loads(body)
            self.assertFalse(result["online"])
            self.assertFalse(result["ready"])
            self.assertEqual(result["docs"], 0)
            self.assertIsNone(result["episodes"])
            self.assertEqual(result["generationId"], "cached-generation")

    def test_lumiere_unknown_stats_are_not_zero_or_ready(self):
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        for payload in ({"index": None}, {"index": {"ready": "false"}}):
            response.read.return_value = json.dumps(payload).encode()
            with patch("urllib.request.urlopen", return_value=response):
                status, body, _ = self.request("/api/lumiere/stats", auth=True)
            self.assertEqual(status, 200)
            result = json.loads(body)
            self.assertTrue(result["online"])
            self.assertFalse(result["ready"])
            self.assertIsNone(result["docs"])

    def test_missing_profile_defaults_to_core(self):
        with patch.object(portal, "read_saved_env", return_value={}), \
             patch("socket.create_connection") as connect:
            result = portal.probe_integration(("Yomi", "yomi", 8080, "anime"))
            self.assertFalse(result["enabled"])
            connect.assert_not_called()

    def test_lumiere_rebuild_targets_own_project_container(self):
        # The controller resolves the project and runs the fixed rebuild
        # command; the portal only relays the result.
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", return_value=(200, {"success": True})) as request:
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["success"])
            request.assert_called_once_with("POST", "/rebuild-lumiere")
            self.assertIn("not been verified", json.loads(body)["output"])

    def test_lumiere_rebuild_rejects_missing_or_ambiguous_service(self):
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", return_value=(503, {
                 "success": False,
                 "error": "Could not find one running Lumiere service in this stack. Check service status before rebuilding."})):
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 503)
            self.assertFalse(json.loads(body)["success"])

    def test_lumiere_rebuild_failure_does_not_expose_command_output(self):
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", return_value=(502, {
                 "success": False,
                 "error": "Lumiere rejected the rebuild request. Check its service logs."})):
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 502)
            self.assertNotIn(b"stdout", body)
            self.assertIn(b"Lumiere rejected", body)

    def test_lumiere_rebuild_requires_the_controller(self):
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": ""}), \
             patch.object(portal.subprocess, "run") as run:
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 503)
            self.assertFalse(json.loads(body)["success"])
            run.assert_not_called()

    def test_lumiere_rebuild_reports_unreachable_controller(self):
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", side_effect=OSError("socket unreachable")):
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 503)
            self.assertIn(b"unreachable", body)

    def test_lumiere_search_endpoint(self):
        self.assertEqual(self.request("/api/lumiere/search?q=Inception", auth=False)[0], 401)
        with patch("urllib.request.urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({
                "items": [{"tconst": "tt1375666", "primaryTitle": "Inception", "startYear": 2010, "titleType": "movie"}]
            }).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            status, body, _ = self.request("/api/lumiere/search?q=Inception", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("query"), "Inception")
            self.assertEqual(len(data.get("items")), 1)
            self.assertEqual(data["items"][0]["imdbId"], "tt1375666")

    def test_public_database_options_can_be_saved_and_returned(self):
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {
                "ENABLE_TORRENTIO": "false",
                "TORRENTIO_URL": "https://torrentio.strem.fun",
                "ENABLE_DMM": "false",
                "ENABLE_REMUXDB": "false",
            },
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("ENABLE_TORRENTIO"), "false")
        # The Torrentio URL embeds the debrid key: only a SAVED flag is
        # returned, never the address itself.
        self.assertEqual(data.get("TORRENTIO_URL_SAVED"), True)
        self.assertNotIn("TORRENTIO_URL", data)
        self.assertEqual(data.get("ENABLE_DMM"), "false")
        self.assertEqual(data.get("ENABLE_REMUXDB"), "false")

        # Test validation of invalid boolean toggle
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {"ENABLE_TORRENTIO": "invalid_val"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)

        # Test validation of invalid torrentio URL
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {"TORRENTIO_URL": "ftp://bad-url"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)

    def test_streaming_mode_option_can_be_saved_and_returned(self):
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {
                "STREAMING_MODE": "usenet",
                "USENET_ENABLED": "true",
                "USENET_HOST": "news.usenetserver.com",
                "USENET_PORT": "563",
                "USENET_USER": "testuser",
                "USENET_PASS": "testpass",
                "AIOMETADATA_TEMPLATE": "tamtaro-aiometadata-with-anime.json"
            },
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("STREAMING_MODE"), "usenet")
        self.assertEqual(data.get("USENET_ENABLED"), "true")
        self.assertEqual(data.get("USENET_HOST"), "news.usenetserver.com")
        self.assertEqual(data.get("AIOMETADATA_TEMPLATE"), "tamtaro-aiometadata-with-anime.json")

        # Test validation of invalid streaming mode
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {"STREAMING_MODE": "invalid_mode"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)

    def test_streaming_mode_inferred_hybrid_or_usenet_when_unset(self):
        before_env = (self.root / ".env").read_bytes()
        try:
            with open(portal.ENV_PATH, "w", encoding="utf-8") as handle:
                handle.write("PORTAL_AUTH_REQUIRED=false\nSTREAMING_MODE=\nPREMIUMIZE_API_KEY=pm-key-123\nUSENET_ENABLED=true\nUSENET_HOST=news.example.com\nUSENET_USER_B64=dXNlcjE=\n")
            portal._ENV_CACHE.update({"source": None, "mtime": None, "data": {}})
            status, body, _ = self.request("/api/env", auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body).get("STREAMING_MODE"), "hybrid")

            with open(portal.ENV_PATH, "w", encoding="utf-8") as handle:
                handle.write("PORTAL_AUTH_REQUIRED=false\nSTREAMING_MODE=\nUSENET_ENABLED=true\nUSENET_HOST=news.example.com\nUSENET_USER_B64=dXNlcjE=\n")
            portal._ENV_CACHE.update({"source": None, "mtime": None, "data": {}})
            status, body, _ = self.request("/api/env", auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body).get("STREAMING_MODE"), "usenet")
        finally:
            (self.root / ".env").write_bytes(before_env)
            portal._ENV_CACHE.update({"source": None, "mtime": None, "data": {}})


    def test_custom_ports_in_status_and_env(self):
        self.enterContext(patch.dict(os.environ))
        env_path = self.root / ".env"
        self.addCleanup(env_path.write_bytes, env_path.read_bytes())
        status, body, _ = self.request(
            "/api/save-env", "POST",
            {"PORT_AIOSTREAMS": "18082", "PORT_AIOMETADATA": "18085"},
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)

        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        env_data = json.loads(body)
        self.assertEqual(env_data.get("PORT_AIOSTREAMS"), "18082")
        self.assertEqual(env_data.get("PORT_AIOMETADATA"), "18085")
        self.assertEqual(env_data.get("ports", {}).get("aiostreams"), 18082)
        self.assertEqual(env_data.get("ports", {}).get("aiometadata"), 18085)

        with patch.object(portal.subprocess, "run", side_effect=OSError()), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
            status, body, _ = self.request("/api/status", auth=True)
        self.assertEqual(status, 200)
        status_data = json.loads(body)
        self.assertEqual(status_data.get("ports", {}).get("aiostreams"), 18082)
        self.assertEqual(status_data.get("ports", {}).get("aiometadata"), 18085)

    def test_validate_provider_with_saved_key(self):
        portal.save_env_updates({"REALDEBRID_API_KEY": "saved-rd-key"})
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.read.return_value = b'{"id": 1234, "username": "testuser"}'
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            status, body, _ = self.request(
                "/api/validate-provider", "POST",
                {"provider": "realdebrid", "key": "saved"},
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")

        # Test saved Usenet NNTP validation
        portal.save_env_updates({
            "USENET_HOST": "news.customserver.com",
            "USENET_PORT": "563",
            "USENET_USER": "nntpuser",
            "USENET_PASS": "nntppass",
            "USENET_SSL": "true"
        })
        with patch.object(portal, "test_nntp_login", return_value=(True, "Authentication accepted")):
            status, body, _ = self.request(
                "/api/validate-provider", "POST",
                {"provider": "usenet"},
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            self.assertIn("news.customserver.com", data.get("detail", ""))

        # Test /api/test-provider endpoint with NZB provider
        portal.save_env_updates({
            "NZB_INDEXER_URL": "https://api.althub.co.za",
            "NZB_INDEXER_API_KEY": "dummy_nzb_key"
        })
        with patch("tools.indexer_validation.OPENER.open") as mock_url:
            def _fake_open(req, **kwargs):
                mock_resp = unittest.mock.MagicMock()
                mock_resp.read.return_value = b'<rss version="2.0"><channel></channel></rss>' if 't=search' in req.full_url else b"<caps><searching></searching></caps>"
                mock_resp.status = 200
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            mock_url.side_effect = _fake_open

            status, body, _ = self.request(
                "/api/test-provider", "POST",
                {"provider": "nzb"},
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            self.assertIn("api.althub.co.za", data.get("detail", ""))

        # Test usenet playback failure troubleshooting string
        with patch.object(portal, "read_saved_env", return_value={"USENET_ENABLED": "true", "USENET_HOST": "news.test", "USENET_USER": "u", "USENET_PASS": "p"}), \
             patch.object(portal, "test_nntp_login", return_value=(True, "Authentication accepted")), \
             patch.object(portal, "validate_provider", return_value={"status": "valid", "detail": ""}), \
             patch.object(portal.os.path, "isfile", return_value=True), \
             patch.object(portal.Path, "read_text", return_value='{"uuid":"fixture","encrypted_password":"fixture"}'), \
             patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.read.return_value = b'{"streams": []}'
            mock_resp.headers = {"Content-Type": "application/json"}
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp
            pb_result = portal.run_playback_test(mode="usenet")
            self.assertFalse(pb_result["success"])
            self.assertEqual(
                pb_result["troubleshoot"],
                "Check your NZB indexer URL and API key configuration in Portal settings / AIOStreams direct Newznab presets."
            )

    def test_diagnostics_export_endpoint(self):
        with patch.object(portal, "probe_integration", return_value={
            "name": "Prowlarr", "group": "Indexers", "reachable": True,
        }):
            status, body, headers = self.request("/api/diagnostics/export", "GET", auth=True)
            self.assertEqual(status, 200)
            self.assertIn("AIO LOCAL · SANITIZED DIAGNOSTIC REPORT", body.decode("utf-8"))
            self.assertIn("READINESS CHECKS", body.decode("utf-8"))
            hdr_map = {k.lower(): v for k, v in headers.items()}
            self.assertIn("attachment", hdr_map.get("content-disposition", "").lower())

    def test_playback_is_blocked_on_server_before_provider_calls(self):
        for state in ("running", "failed"):
            with self.subTest(state=state), patch.object(portal, "setup_snapshot", return_value={"status": state}), patch.object(portal, "run_playback_test") as run:
                status, body, _ = self.request("/api/test-playback", "POST", {}, auth=True)
                self.assertEqual(status, 409)
                self.assertFalse(json.loads(body)["readiness"]["ready"])
                run.assert_not_called()

    def test_playback_rejects_html_from_stream_origin(self):
        streams = MagicMock(status=200)
        streams.__enter__.return_value = streams
        streams.read.return_value = b'{"streams":[{"url":"https://media.example/video"}]}'
        origin = MagicMock(status=200)
        origin.__enter__.return_value = origin
        origin.headers = Message()
        origin.headers["Content-Type"] = "text/html; charset=utf-8"
        origin.read.return_value = b"<html>Please sign in</html>"
        with patch.object(portal, "read_saved_env", return_value={"PREMIUMIZE_API_KEY": "fixture"}), \
             patch.object(portal, "validate_provider", return_value={"status": "valid", "detail": ""}), \
             patch.object(portal.os.path, "isfile", return_value=True), \
             patch.object(portal.Path, "read_text", return_value='{"uuid":"fixture","encrypted_password":"fixture"}'), \
             patch.object(portal._PROXY_OPENER, "open", side_effect=[streams, origin]):
            result = portal.run_playback_test()
        self.assertFalse(result["success"])
        self.assertEqual(result["steps_dict"]["media_read"]["status"], "fail")
        self.assertIsNone(result["stream_url"])

    def test_readiness_requires_stream_manifest_and_enabled_services(self):
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value = response
        with patch.object(portal, "setup_snapshot", return_value={"status": "complete"}), patch.object(portal, "read_saved_env", return_value={"AIO_ANIME_REPLICAS": "0"}), patch.object(portal, "probe_integration", return_value={"name": "Prowlarr", "reachable": True, "enabled": True}) as probe, patch.object(portal.urllib.request, "urlopen", return_value=response):
            response.read.return_value = b'{"id":"fixture","resources":["stream"]}'
            self.assertTrue(portal.playback_readiness()["ready"])
            probe.return_value = {"name": "Optional", "reachable": False, "enabled": False}
            self.assertTrue(portal.playback_readiness()["ready"])
            probe.return_value = {"name": "Prowlarr", "reachable": False, "enabled": True}
            self.assertFalse(portal.playback_readiness()["ready"])
            probe.return_value = {"name": "BttrSubs", "reachable": False, "enabled": True}
            self.assertTrue(portal.playback_readiness()["ready"])
            probe.return_value = {"name": "Prowlarr", "reachable": True, "enabled": True}
            response.read.return_value = b'{"id":"fixture","resources":["catalog"]}'
            self.assertFalse(portal.playback_readiness()["ready"])
            response.read.return_value = b'not json'
            self.assertFalse(portal.playback_readiness()["ready"])

    def test_readiness_blocks_controller_loss_and_setup_restart(self):
        with patch.object(portal, "setup_snapshot", side_effect=OSError("private error")):
            result = portal.playback_readiness()
            self.assertFalse(result["ready"])
            self.assertNotIn("private error", json.dumps(result))
        with patch.object(portal, "setup_snapshot", side_effect=[{"status": "complete"}, {"status": "running"}]), patch.object(portal, "probe_integration", return_value={"name": "AIOStreams", "reachable": True}), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
            self.assertFalse(portal.playback_readiness()["ready"])

    def test_core_services_always_on_and_anime_gated_by_replicas(self):
        with patch.object(portal, "read_saved_env", return_value={"AIO_ANIME_REPLICAS": "0"}), patch("socket.create_connection") as connect:
            for service, port, group in [
                ("anime-meta", 8080, "Metadata"),
                ("yomi", 8080, "Metadata"),
            ]:
                result = portal.probe_integration((service.title(), service, port, group))
                self.assertFalse(result["enabled"])
            connect.assert_not_called()

        with patch.object(portal, "read_saved_env", return_value={"AIO_ANIME_REPLICAS": "1"}), patch("socket.create_connection"):
            result = portal.probe_integration(("Yomi Anime Meta", "anime-meta", 8080, "Metadata"))
            self.assertTrue(result["enabled"])
            result = portal.probe_integration(("Yomi", "yomi", 8080, "Metadata"))
            self.assertTrue(result["enabled"])
            result = portal.probe_integration(("Zilean", "zilean", 8181, "Indexers"))
            self.assertTrue(result["enabled"])

    def test_legacy_profiles_probe_and_migration(self):
        # 1. Legacy 'scrapers' enables core; both Yomi endpoints stay off
        with patch.object(portal, "read_saved_env", return_value={"COMPOSE_PROFILES": "scrapers"}), patch("socket.create_connection"):
            res_prowlarr = portal.probe_integration(("Prowlarr", "prowlarr", 9696, "Indexers"))
            self.assertTrue(res_prowlarr["enabled"])
            res_kitsu = portal.probe_integration(("Yomi Anime Meta", "anime-meta", 8080, "Metadata"))
            self.assertFalse(res_kitsu["enabled"])
            res_jikan = portal.probe_integration(("Yomi", "yomi", 8080, "Metadata"))
            self.assertFalse(res_jikan["enabled"])

        # 2. Legacy 'anime-db' enables both Yomi endpoints and core services
        with patch.object(portal, "read_saved_env", return_value={"COMPOSE_PROFILES": "anime-db"}), patch("socket.create_connection"):
            res_kitsu = portal.probe_integration(("Yomi Anime Meta", "anime-meta", 8080, "Metadata"))
            self.assertTrue(res_kitsu["enabled"])
            res_jikan = portal.probe_integration(("Yomi", "yomi", 8080, "Metadata"))
            self.assertTrue(res_jikan["enabled"])
            res_prowlarr = portal.probe_integration(("Prowlarr", "prowlarr", 9696, "Indexers"))
            self.assertTrue(res_prowlarr["enabled"])

        # 3. Empty env enables core, leaving optional anime disabled.
        with patch.object(portal, "read_saved_env", return_value={}), patch("socket.create_connection"):
            res_prowlarr = portal.probe_integration(("Prowlarr", "prowlarr", 9696, "Indexers"))
            self.assertTrue(res_prowlarr["enabled"])
            res_kitsu = portal.probe_integration(("Yomi Anime Meta", "anime-meta", 8080, "Metadata"))
            self.assertFalse(res_kitsu["enabled"])

        # 4. /api/save-env migrates legacy COMPOSE_PROFILES into replica flags and removes COMPOSE_PROFILES
        with patch.object(portal, "save_env_updates") as mock_save:
            status, _, _ = self.request("/api/save-env", "POST", {"COMPOSE_PROFILES": "scrapers,anime-db"}, auth=True)
            self.assertEqual(status, 200)
            mock_save.assert_called_once()
            saved_dict = mock_save.call_args[0][0]
            self.assertNotIn("COMPOSE_PROFILES", saved_dict)
            self.assertEqual(saved_dict["AIO_ANIME_REPLICAS"], "1")
            self.assertEqual(saved_dict["ENABLE_ANIME_SOURCES"], "true")

        # 5. /api/save-env rejects unsupported profiles and derives AIO_TUNNEL_REPLICAS from token
        status, _, _ = self.request("/api/save-env", "POST", {"COMPOSE_PROFILES": "invalid-profile"}, auth=True)
        self.assertEqual(status, 400)
        with patch.object(portal, "save_env_updates") as mock_save:
            status, _, _ = self.request("/api/save-env", "POST", {"CLOUDFLARE_TUNNEL_TOKEN": "eyJhIjoidG9rIn0="}, auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(mock_save.call_args[0][0]["AIO_TUNNEL_REPLICAS"], "1")
        with patch.object(portal, "save_env_updates") as mock_save:
            status, _, _ = self.request("/api/save-env", "POST", {"CLOUDFLARE_TUNNEL_TOKEN": ""}, auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(mock_save.call_args[0][0]["AIO_TUNNEL_REPLICAS"], "0")

        # 6. /api/config-import migrates legacy profiles to replica flags on save
        with patch.object(portal, "save_env_updates") as mock_save:
            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {"COMPOSE_PROFILES": "scrapers"}},
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            mock_save.assert_called_once()
            imported = mock_save.call_args[0][0]
            self.assertNotIn("COMPOSE_PROFILES", imported)
            self.assertEqual(imported["AIO_ANIME_REPLICAS"], "0")

        # 7. Saving an unrelated setting while legacy COMPOSE_PROFILES is still in saved .env migrates before stripping
        with patch.object(portal, "read_saved_env", return_value={"COMPOSE_PROFILES": "anime,tunnel"}), \
             patch.object(portal, "save_env_updates") as mock_save:
            status, _, _ = self.request("/api/save-env", "POST", {"TZ": "UTC"}, auth=True)
            self.assertEqual(status, 200)
            saved_dict = mock_save.call_args[0][0]
            self.assertNotIn("COMPOSE_PROFILES", saved_dict)
            self.assertEqual(saved_dict["AIO_ANIME_REPLICAS"], "1")
            self.assertEqual(saved_dict["AIO_TUNNEL_REPLICAS"], "1")
            self.assertEqual(saved_dict["ENABLE_ANIME_SOURCES"], "true")

        # 8. /api/env does not fall back to stale process env when CLOUDFLARE_TUNNEL_TOKEN is cleared in .env
        before_env = (self.root / ".env").read_bytes()
        try:
            (self.root / ".env").write_text("CLOUDFLARE_TUNNEL_TOKEN=\nAIO_ANIME_REPLICAS=0\nAIO_TUNNEL_REPLICAS=0\n")
            with patch.dict(portal.os.environ, {"CLOUDFLARE_TUNNEL_TOKEN": "stale-token"}):
                status, body, _ = self.request("/api/env", auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["AIO_TUNNEL_REPLICAS"], "0")
        finally:
            (self.root / ".env").write_bytes(before_env)

    def test_scrapers_profile_enables_all_core_services_in_probe_integration(self):
        core_services = [
            ("aiometadata", 4005, "Metadata"),
            ("pictorium", 8080, "Metadata"),
            ("bttrsubs", 7000, "Subtitles"),
            ("lumiere-db", 8000, "Metadata"),
            ("prowlarr", 9696, "Indexers"),
            ("flaresolverr", 8191, "Tools"),
            ("zilean", 8181, "Indexers"),
        ]
        with patch.object(portal, "read_saved_env", return_value={"COMPOSE_PROFILES": "scrapers"}), patch("socket.create_connection"):
            for service, port, group in core_services:
                result = portal.probe_integration((service.title(), service, port, group))
                self.assertTrue(result["enabled"], f"{service} should remain enabled after core profile removal")

    @patch.object(portal, "playback_readiness", return_value={"ready": True})
    def test_test_playback_endpoint(self, _readiness):
        # 1. When NNTP login fails
        usenet_env = {"USENET_HOST": "news.example.invalid", "USENET_USER": "fixture-user",
                      "USENET_PASS": "fixture-pass", "USENET_PORT": "563"}
        with patch.object(portal, "read_saved_env", return_value=usenet_env):
            with patch.object(portal, "test_nntp_login", return_value=(False, "502 Authentication failed")):
                status, body, _ = self.request(
                    "/api/test-playback", "POST",
                    {"mode": "usenet"},
                    auth=True, headers={"Content-Type": "application/json"}
                )
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertEqual(data.get("mode"), "usenet")
                self.assertFalse(data.get("overall_success"))
                self.assertIsNotNone(data.get("troubleshoot"))
                self.assertEqual(len(data.get("steps", [])), 3)
                self.assertEqual(data["steps"][0]["name"], "Provider Authentication")
                self.assertEqual(data["steps"][0]["status"], "fail")

        # 2. When credentials are valid and streams resolve
        with patch.object(portal, "read_saved_env", return_value=usenet_env):
            with patch.object(portal, "test_nntp_login", return_value=(True, "Authentication accepted")):
                with patch.object(portal._PROXY_OPENER, "open", side_effect=OSError("offline")):
                    status, body, _ = self.request(
                        "/api/test-playback", "POST",
                        {"mode": "usenet"},
                        auth=True, headers={"Content-Type": "application/json"}
                    )
                    self.assertEqual(status, 200)
                    data = json.loads(body)
                    self.assertEqual(data["steps"][0]["status"], "pass")
                    self.assertIn("steps_dict", data)
                    self.assertIn("auth", data["steps_dict"])
                    self.assertIn("stream_resolution", data["steps_dict"])
                    self.assertIn("media_read", data["steps_dict"])

    def test_post_endpoints_reject_non_dict_json_gracefully(self):
        endpoints = [
            "/api/validate-provider",
            "/api/smoke-test",
            "/api/test-playback",
            "/api/webhook-test",
            "/api/backups/prune"
        ]
        for ep in endpoints:
            status, body, _ = self.request(ep, "POST", [1, 2, 3], auth=True, headers={"Content-Type": "application/json"})
            self.assertEqual(status, 400, f"Endpoint {ep} should return 400 for list JSON payload")
            data = json.loads(body)
            self.assertTrue("error" in data or "detail" in data, f"Endpoint {ep} missing error/detail in {data}")

    def test_aniskip_handles_malformed_query_parameters(self):
        # non-integer season, episode, duration should not throw unhandled 500
        status, body, _ = self.request("/api/aniskip?id=tt9335498&season=notanint&episode=bad&duration=invalid")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIn("found", data)

    def test_status_endpoint_resilient_to_corrupt_port_values(self):
        self.enterContext(patch.dict(os.environ))
        env_path = self.root / ".env"
        self.addCleanup(env_path.write_bytes, env_path.read_bytes())
        portal.save_env_updates({"PORT_AIOSTREAMS": "not-a-port", "PORT_AIOMETADATA": "9999999"})
        with patch.object(portal.subprocess, "run", side_effect=OSError()), patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
            status, body, _ = self.request("/api/status", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["ports"]["aiostreams"], 3001)
        self.assertEqual(data["ports"]["aiometadata"], 4005)

    def test_validate_provider_headers_and_urls(self):
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.read.return_value = b'{"success": true}'
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            # Real-Debrid requires Bearer token in headers
            portal.validate_provider("realdebrid", "rd-secret-token")
            req = mock_url.call_args[0][0]
            self.assertEqual(req.headers.get("Authorization"), "Bearer rd-secret-token")

            # TorBox requires token query param
            portal.validate_provider("torbox", "tb-secret-token")
            req2 = mock_url.call_args[0][0]
            self.assertIn("token=tb-secret-token", req2.full_url)

    def test_validate_provider_nzb_drunkenslug_explicit_url_and_key(self):
        with patch("tools.indexer_validation.OPENER.open") as mock_url:
            def _fake_open(req, **kwargs):
                mock_resp = unittest.mock.MagicMock()
                mock_resp.read.return_value = b'<rss version="2.0"><channel></channel></rss>' if 't=search' in req.full_url else b"<caps><searching></searching></caps>"
                mock_resp.status = 200
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            mock_url.side_effect = _fake_open

            status, body, _ = self.request(
                "/api/test-provider", "POST",
                {
                    "provider": "nzb",
                    "url": "https://drunkenslug.com",
                    "key": "slug-custom-api-key"
                },
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            self.assertIn("drunkenslug.com", data.get("detail", ""))

            req = mock_url.call_args_list[0][0][0]
            self.assertEqual(req.full_url, "https://drunkenslug.com/api?t=caps&apikey=slug-custom-api-key")

            # Also verify if URL already ends in /api/
            status, body, _ = self.request(
                "/api/validate-provider", "POST",
                {
                    "provider": "nzb",
                    "url": "https://drunkenslug.com/api/",
                    "key": "slug-custom-api-key"
                },
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            req2 = mock_url.call_args_list[2][0][0]
            self.assertEqual(req2.full_url, "https://drunkenslug.com/api?t=caps&apikey=slug-custom-api-key")

    def test_validate_provider_nzb_drunkenslug_saved_key_via_extra_indexers(self):
        slug_indexer = [
            {"id": "ds-slug-1", "url": "https://drunkenslug.com", "apiKey": "saved-slug-token"}
        ]
        portal.save_env_updates({
            "USENET_EXTRA_INDEXERS_B64": base64.b64encode(json.dumps(slug_indexer).encode()).decode()
        })
        with patch("tools.indexer_validation.OPENER.open") as mock_url:
            def _fake_open(req, **kwargs):
                mock_resp = unittest.mock.MagicMock()
                mock_resp.read.return_value = b'<rss version="2.0"><channel></channel></rss>' if 't=search' in req.full_url else b"<caps><server version=\"1.0\"/></caps>"
                mock_resp.status = 200
                mock_resp.__enter__.return_value = mock_resp
                return mock_resp
            mock_url.side_effect = _fake_open

            # 1. Lookup by id with key="saved"
            status, body, _ = self.request(
                "/api/test-provider", "POST",
                {
                    "provider": "nzb",
                    "url": "https://drunkenslug.com",
                    "key": "saved",
                    "id": "ds-slug-1"
                },
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            self.assertIn("drunkenslug.com", data.get("detail", ""))
            req = mock_url.call_args_list[0][0][0]
            self.assertEqual(req.full_url, "https://drunkenslug.com/api?t=caps&apikey=saved-slug-token")

            # 2. Lookup by domain without key (key=None or empty) and without id
            status, body, _ = self.request(
                "/api/validate-provider", "POST",
                {
                    "provider": "nzb",
                    "url": "https://drunkenslug.com/api"
                },
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            req2 = mock_url.call_args_list[2][0][0]
            self.assertEqual(req2.full_url, "https://drunkenslug.com/api?t=caps&apikey=saved-slug-token")

            # 3. Lookup via USENET_EXTRA_INDEXERS directly in env
            portal.save_env_updates({
                "USENET_EXTRA_INDEXERS_B64": "",
                "USENET_EXTRA_INDEXERS": json.dumps([
                    {"id": "ds-slug-direct", "url": "https://drunkenslug.com", "apiKey": "direct-saved-slug-token"}
                ])
            })
            status, body, _ = self.request(
                "/api/test-provider", "POST",
                {
                    "provider": "nzb",
                    "url": "https://drunkenslug.com",
                    "key": "saved",
                    "indexer_id": "ds-slug-direct"
                },
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("status"), "valid")
            req3 = mock_url.call_args_list[4][0][0]
            self.assertEqual(req3.full_url, "https://drunkenslug.com/api?t=caps&apikey=direct-saved-slug-token")

    def test_flaresolverr_status_endpoint(self):
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.read.return_value = b'{"status": "ok", "version": "v3.3.21"}'
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            status, body, _ = self.request("/api/flaresolverr", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data["status"], "online")
            self.assertIn("v3.3.21", data["version"])

        with patch.object(portal.urllib.request, "urlopen", side_effect=OSError("Connection refused")):
            status, body, _ = self.request("/api/flaresolverr", auth=True)
            self.assertEqual(status, 503)
            data = json.loads(body)
            self.assertEqual(data["status"], "offline")

    def test_benchmark_endpoint(self):
        with patch.object(portal.urllib.request, "urlopen") as mock_url:
            mock_resp = unittest.mock.MagicMock()
            mock_resp.read.return_value = b'{"success": true}'
            mock_resp.__enter__.return_value = mock_resp
            mock_url.return_value = mock_resp

            status, body, _ = self.request("/api/benchmark", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data.get("success"))
            self.assertIn("internal_latencies", data)

    def test_container_logs_endpoint(self):
        # The controller returns raw project-scoped logs; the portal still
        # redacts credential-bearing URLs before responding.
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", return_value=(200, {
                 "container": "bttrsubs",
                 "logs": "BttrSubs log output https://example.invalid/?api_key=fixture-secret"})) as request:
            status, body, _ = self.request("/api/logs?container=bttrsubs", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data["container"], "bttrsubs")
            self.assertIn("BttrSubs log output", data["logs"])
            self.assertNotIn("fixture-secret", data["logs"])
            request.assert_called_once_with("GET", "/logs?container=bttrsubs&tail=60")

    def test_container_logs_setup_endpoint(self):
        status, body, _ = self.request("/api/logs?container=setup", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["container"], "setup")
        self.assertIn("logs", data)

    def test_container_logs_tail_clamping(self):
        # The portal clamps the requested tail before asking the controller.
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}):
            for requested, clamped in (("-10", "1"), ("9999", "500"), ("invalid", "60")):
                with patch.object(portal, "control_request", return_value=(200, {"container": "aiostreams", "logs": "log output"})) as request:
                    status, _, _ = self.request(f"/api/logs?container=aiostreams&tail={requested}", auth=True)
                    self.assertEqual(status, 200)
                    self.assertEqual(request.call_args.args[1], f"/logs?container=aiostreams&tail={clamped}")

    def test_save_env_port_validation(self):
        # Valid ports
        status, body, _ = self.request("/api/save-env", "POST", {
            "PORT_PORTAL": "8088",
            "PORT_AIOSTREAMS": "3001",
            "PORT_AIOMETADATA": "4005",
        }, auth=True)
        self.assertEqual(status, 200)

        # Invalid port: out of range high
        status, body, _ = self.request("/api/save-env", "POST", {
            "PORT_PORTAL": "70000"
        }, auth=True)
        self.assertEqual(status, 400)
        self.assertIn(b"must be a valid port number", body)

        # Invalid port: zero
        status, body, _ = self.request("/api/save-env", "POST", {
            "PORT_AIOSTREAMS": "0"
        }, auth=True)
        self.assertEqual(status, 400)
        self.assertIn(b"must be a valid port number", body)

        # Invalid port: non-numeric string
        status, body, _ = self.request("/api/save-env", "POST", {
            "PORT_AIOMETADATA": "notaport"
        }, auth=True)
        self.assertEqual(status, 400)
        self.assertIn(b"must be a valid port number", body)

    def test_save_env_jellyfin_enabled_validation(self):
        # Valid values
        for val in ("true", "false", "1", "0", "TRUE", "False"):
            status, _, _ = self.request("/api/save-env", "POST", {"JELLYFIN_ENABLED": val}, auth=True)
            self.assertEqual(status, 200)

        # Invalid value
        status, body, _ = self.request("/api/save-env", "POST", {"JELLYFIN_ENABLED": "notabool"}, auth=True)
        self.assertEqual(status, 400)
        self.assertIn(b"JELLYFIN_ENABLED must be true or false", body)

    def test_aniskip_edge_cases(self):
        # Test duration=nan or inf does not crash
        with patch.object(portal, "resolve_mal_id", return_value="21"):
            with patch.object(portal, "get_aniskip_times", return_value={"found": False}):
                status, body, _ = self.request("/api/aniskip?id=kitsu:12&duration=nan", auth=True)
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertFalse(data.get("found"))

                status, body, _ = self.request("/api/aniskip?id=kitsu:12&duration=inf", auth=True)
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertFalse(data.get("found"))

                status, body, _ = self.request("/api/aniskip?id=kitsu:12&duration=-50", auth=True)
                self.assertEqual(status, 200)
                data = json.loads(body)
                self.assertFalse(data.get("found"))

    def test_manifest_redirect_endpoint(self):
        # 1. With local default (maps to port 3001)
        with patch.object(portal, "read_saved_env", return_value={"BASE_URL": "http://localhost:3000"}):
            status, _, headers = self.request("/manifest.json", headers={"Host": "192.168.1.100:8088"})
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://192.168.1.100:3001/stremio/u/local/manifest.json")

        # 2. With custom public BASE_URL
        with patch.object(portal, "read_saved_env", return_value={"BASE_URL": "https://aio.mydomain.com"}):
            status, _, headers = self.request("/manifest.json", headers={"Host": "192.168.1.100:8088"})
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "https://aio.mydomain.com/stremio/u/local/manifest.json")

    def test_reverse_proxy_origin_normalization(self):
        # 1. Matching host with explicit standard port :443
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "https://portal.example.com", "X-Forwarded-Host": "portal.example.com:443"}
        )
        self.assertEqual(status, 200)

        # 2. Chained proxy X-Forwarded-Host
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "https://portal.example.com", "X-Forwarded-Host": "portal.example.com, internal-lb:8088"}
        )
        self.assertEqual(status, 200)

        # 3. Malicious / untrusted origin rejected
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "https://attacker.example.org", "X-Forwarded-Host": "portal.example.com"}
        )
        self.assertEqual(status, 403)

    def test_security_headers_on_all_responses(self):
        endpoints = [
            ("/healthz", "GET", None, False, 200),
            ("/dashboard", "GET", None, True, 200),
            ("/admin", "GET", None, True, 200),
            ("/nonexistent_path_404", "GET", None, False, 404),
            ("/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, False, 401),
            ("/api/status", "GET", None, True, 200),
        ]
        for path, method, data, auth, expected_status in endpoints:
            status, _, headers = self.request(path, method=method, data=data, auth=auth)
            self.assertEqual(status, expected_status, f"Expected {expected_status} for {method} {path}")
            self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff", f"Missing nosniff on {path}")
            self.assertEqual(headers.get("X-Frame-Options"), "DENY", f"Missing X-Frame-Options on {path}")
            self.assertEqual(headers.get("Referrer-Policy"), "same-origin", f"Missing Referrer-Policy on {path}")
            csp = headers.get("Content-Security-Policy", "")
            self.assertIn("frame-ancestors 'none'", csp, f"Missing frame-ancestors in CSP on {path}")
            self.assertIn("object-src 'none'", csp, f"Missing object-src in CSP on {path}")
            self.assertEqual(headers.get("Server"), "AIO-Portal", f"Server header must not leak Python details on {path}")

    def test_safe_error_masking_on_500_and_503(self):
        leak_indicator = "C:\\sensitive\\system\\path\\to\\aio\\secret_token.txt"

        # 1. /api/save-env with unexpected OSError leaking sensitive path
        with patch.object(portal, "save_env_updates", side_effect=OSError(f"Disk error at {leak_indicator}")):
            status, body, _ = self.request("/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))
            self.assertEqual(data.get("error"), "Internal server error occurred while saving configuration.")

        # 2. /api/restart (controller transport failure)
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", side_effect=RuntimeError(f"Subprocess crash: {leak_indicator}")):
            status, body, _ = self.request("/api/restart", "POST", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))
            self.assertEqual(data.get("error"), "Internal server error occurred while restarting stack.")

        # 3. /api/health-stats
        with patch("tools.resources.get_stack_resources", side_effect=Exception(f"Resource query failed: {leak_indicator}")):
            status, body, _ = self.request("/api/health-stats", "GET", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

        # 4. /api/watchdog
        with patch("tools.watchdog.get_watchdog_telemetry", side_effect=Exception(f"Watchdog failed: {leak_indicator}")):
            status, body, _ = self.request("/api/watchdog", "GET", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

        # 5. /api/backups/prune
        with patch("tools.backup.prune_backups", side_effect=Exception(f"Backup prune error: {leak_indicator}")):
            status, body, _ = self.request("/api/backups/prune", "POST", {"keep_last": 3}, auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

        # 6. /api/export-aiometadata 503 error
        with patch("builtins.open", side_effect=OSError(f"Failed opening template: {leak_indicator}")):
            status, body, _ = self.request("/api/export-aiometadata", "GET", auth=True)
            self.assertEqual(status, 503)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertEqual(data.get("error"), "AIOMetadata configuration export failed.")

        # 7. /api/backup error
        with patch("tools.backup.create_backup", side_effect=Exception(f"Backup crash: {leak_indicator}")):
            status, body, _ = self.request("/api/backup", "POST", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)

    def test_path_traversal_and_boundary_validation(self):
        traversal_attempts = [
            "/assets/..%2f.env",
            "/assets/%2e%2e/.env",
            "/templates/..%2f..%2f.env",
            "/templates/aiometadata-configs/../../../.env",
            "/assets/%00.js",
            "/assets/bad<name>.js",
            "/assets/../package.json",
        ]
        for bad_path in traversal_attempts:
            status, _, _ = self.request(bad_path, "GET")
            self.assertEqual(status, 404, f"Path traversal attempt {bad_path} did not return 404")

        # Container parameter boundary validation
        status, body, _ = self.request("/api/logs?container=../../../etc/passwd", "GET", auth=True)
        self.assertEqual(status, 400)
        data = json.loads(body)
        self.assertIn("error", data)

        status, body, _ = self.request("/api/logs?container=unsupported_custom_service", "GET", auth=True)
        self.assertEqual(status, 400)

        # AIOMetadata template traversal rejection
        status, _, _ = self.request("/api/save-env", "POST", {"AIOMETADATA_TEMPLATE": "../malicious.json"}, auth=True)
        self.assertEqual(status, 400)
        status, _, _ = self.request("/api/save-env", "POST", {"AIOMETADATA_TEMPLATE": ".hidden.json"}, auth=True)
        self.assertEqual(status, 400)

        # Aniskip parameter boundary validation
        status, body, _ = self.request("/api/aniskip?id=invalid;cmd|injection&season=99999999&episode=-5", "GET")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertFalse(data.get("found"))

    def test_safe_json_decoding_on_malformed_and_empty_payloads(self):
        endpoints = [
            "/api/save-env",
            "/api/webhook-test",
            "/api/validate-provider",
            "/api/smoke-test",
            "/api/test-playback",
            "/api/config-import",
            "/api/backups/prune",
        ]
        # Malformed JSON syntax must return 400, never 500
        for ep in endpoints:
            status, body, _ = self.request(
                ep, "POST", b"{\"broken_json", auth=True,
                headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 400, f"Endpoint {ep} should return 400 for malformed JSON")
            data = json.loads(body)
            self.assertTrue("error" in data or "detail" in data, f"Endpoint {ep} missing error/detail in response")

        # Empty body with Content-Length: 0
        for ep in ["/api/save-env", "/api/validate-provider", "/api/smoke-test"]:
            status, body, _ = self.request(
                ep, "POST", b"", auth=True,
                headers={"Content-Type": "application/json", "Content-Length": "0"}
            )
            # Empty JSON payload is either a 400 (validation error) or 200 (default/noop), but NEVER 500!
            self.assertIn(status, (200, 400), f"Endpoint {ep} crashed on empty payload with status {status}")

        # Non-numeric Content-Length header handled gracefully
        status, body, _ = self.request(
            "/api/save-env", "POST", b"{}", auth=True,
            headers={"Content-Type": "application/json", "Content-Length": "invalid_length"}
        )
        self.assertEqual(status, 400)

        # Negative Content-Length handled gracefully
        status, body, _ = self.request(
            "/api/save-env", "POST", b"{}", auth=True,
            headers={"Content-Type": "application/json", "Content-Length": "-10"}
        )
        self.assertEqual(status, 400)

        # Oversized body rejected
        oversized = b"a" * 70000
        status, body, _ = self.request(
            "/api/save-env", "POST", oversized, auth=True,
            headers={"Content-Type": "application/json", "Content-Length": str(len(oversized))}
        )
        self.assertEqual(status, 400)

    def test_endpoint_fuzzing_and_non_dict_payloads(self):
        endpoints = [
            "/api/save-env",
            "/api/webhook-test",
            "/api/validate-provider",
            "/api/smoke-test",
            "/api/test-playback",
            "/api/config-import",
            "/api/backups/prune",
        ]
        non_dict_payloads = [
            b"[1, 2, 3]",
            b'"just a string"',
            b"12345",
            b"true",
            b"null",
        ]
        for ep in endpoints:
            for payload in non_dict_payloads:
                status, body, _ = self.request(
                    ep, "POST", payload, auth=True,
                    headers={"Content-Type": "application/json"}
                )
                self.assertEqual(status, 400, f"Expected 400 for {ep} with non-dict payload {payload}, got {status}: {body}")
                data = json.loads(body)
                self.assertTrue("error" in data or "detail" in data)

        # Invalid non-UTF8 encodings
        bad_bytes = b"\xff\xfe\xfd\x80\x81"
        for ep in endpoints:
            status, body, _ = self.request(
                ep, "POST", bad_bytes, auth=True,
                headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 400, f"Expected 400 for {ep} with invalid UTF-8 bytes, got {status}: {body}")

    def test_endpoint_extreme_parameters(self):
        # 1. Aniskip extreme parameters
        aniskip_cases = [
            ("id=kitsu:&season=1&episode=1", 200),
            ("id=::::&season=-1&episode=-1", 200),
            ("id=malicious%00path&season=1&episode=1", 200),
            ("id=tt9335498&duration=1e999", 200),
            ("id=tt9335498&duration=-1e999", 200),
            ("id=tt9335498&season=999999999999999999999&episode=999999999999999999999", 200),
            ("id=tt9335498&season=-999999&episode=-999999", 200),
        ]
        for qs, expected in aniskip_cases:
            status, body, _ = self.request(f"/api/aniskip?{qs}")
            self.assertEqual(status, expected)
            data = json.loads(body)
            self.assertIn("found", data)

        # 2. Proxy-config parameters
        status, body, _ = self.request("/api/proxy-config?format=invalid_proxy&base_url=http://example.com", auth=True)
        self.assertEqual(status, 400)
        status, body, _ = self.request("/api/proxy-config?format=caddy&base_url=ftp://example.com", auth=True)
        self.assertEqual(status, 400)
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={"available": True, "local_tunnel": None, "external_connectors": [], "has_external": False}):
            for fmt in ("caddy", "nginx", "traefik", "cloudflare"):
                status, body, _ = self.request(f"/api/proxy-config?format={fmt}", auth=True)
                self.assertEqual(status, 200)

        # 3. Backups prune parameters
        with patch("tools.backup.prune_backups", return_value={"pruned": 0, "kept": 1}):
            # Negative or zero clamped safely
            status, body, _ = self.request("/api/backups/prune", "POST", {"keep_last": -5}, auth=True)
            self.assertEqual(status, 200)
            status, body, _ = self.request("/api/backups/prune", "POST", {"keep_last": 0}, auth=True)
            self.assertEqual(status, 200)
            # Non-integer rejected with 400
            status, body, _ = self.request("/api/backups/prune", "POST", {"keep_last": "abc"}, auth=True)
            self.assertEqual(status, 400)

    def test_proxy_routes_require_auth_even_with_service_cookie_or_referer(self):
        routes = [('/service-proxy/prowlarr/api/v1/indexer', {}),
                  ('/api/v1/indexer', {'Cookie': 'active_service_proxy=prowlarr'}),
                  ('/api/v1/indexer', {'Referer': 'http://localhost/service-proxy/prowlarr/'})]
        with patch.object(portal._PROXY_OPENER, 'open') as upstream:
            for method in ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'):
                for path, headers in routes:
                    with self.subTest(method=method, path=path, headers=headers):
                        portal.AUTH_FAILURES.clear()
                        status, _, _ = self.request(path, method, auth=False, headers=headers)
                        self.assertEqual(status, 401)
            upstream.assert_not_called()
        portal.AUTH_FAILURES.clear()

    def test_proxy_mutations_reject_foreign_origin_even_on_fallback(self):
        with patch.object(portal._PROXY_OPENER, 'open') as upstream:
            for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
                for path in ('/service-proxy/prowlarr/api/v1/indexer', '/api/v1/indexer'):
                    with self.subTest(method=method, path=path):
                        status, _, _ = self.request(path, method, auth=True, headers={
                            'Cookie': 'active_service_proxy=prowlarr', 'Origin': 'https://untrusted.example'})
                        self.assertEqual(status, 403)
            upstream.assert_not_called()

    def test_service_proxy_routing(self):
        # 1. Unknown service returns 404
        status, _, _ = self.request("/service-proxy/nonexistent_service/", auth=True)
        self.assertEqual(status, 404)

        # 2. Path without trailing slash redirects with 302
        status, _, headers = self.request("/service-proxy/prowlarr", auth=True)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "/service-proxy/prowlarr/")

        # 3. /service-proxy alone returns 404
        status, _, _ = self.request("/service-proxy", auth=True)
        self.assertEqual(status, 404)

        # 4. Mock upstream response with HTML, redirect, and CSP/XFO modifications
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.headers = {
            "Content-Type": "text/html; charset=utf-8",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "frame-ancestors 'none'; default-src 'self'",
        }
        mock_resp.read.return_value = (
            b'<html><head><title>Prowlarr</title><link href="/ui/app.css" rel="stylesheet"></head>'
            b'<body><script src="/ui/app.js"></script><a href="/service-proxy/prowlarr/known">k</a>'
            b'<a href="https://example.com/x">e</a><img src="//cdn.example.com/x.png"></body></html>')
        mock_resp.__enter__.return_value = mock_resp

        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_resp):
            status, body, headers = self.request("/service-proxy/prowlarr/", auth=True)
            self.assertEqual(status, 200)
            self.assertIn(b'<base href="/service-proxy/prowlarr/">', body)
            self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN")
            self.assertIn("frame-ancestors 'self';", headers.get("Content-Security-Policy", ""))
            # Root-absolute service assets are rewritten under the proxy prefix.
            self.assertIn(b'href="/service-proxy/prowlarr/ui/app.css"', body)
            self.assertIn(b'src="/service-proxy/prowlarr/ui/app.js"', body)
            # Already-proxied, external, and protocol-relative URLs stay untouched.
            self.assertIn(b'href="/service-proxy/prowlarr/known"', body)
            self.assertNotIn(b'/service-proxy/prowlarr/service-proxy', body)
            self.assertIn(b'href="https://example.com/x"', body)
            self.assertIn(b'src="//cdn.example.com/x.png"', body)

        # Root-absolute URLs inside proxied CSS (fonts, images) are rewritten too.
        mock_css = MagicMock()
        mock_css.status = 200
        mock_css.headers = {"Content-Type": "text/css; charset=utf-8"}
        mock_css.read.return_value = b'body{background:url(/ui/bg.png)} @import "/ui/base.css";'
        mock_css.__enter__.return_value = mock_css
        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_css):
            status, body, _ = self.request("/service-proxy/bttrsubs/ui/app.css", auth=True)
            self.assertEqual(status, 200)
            self.assertIn(b"url(/service-proxy/bttrsubs/ui/bg.png)", body)
            self.assertIn(b'@import "/service-proxy/bttrsubs/ui/base.css"', body)

        # 5. Direct alias /jellyfin routes to aiostreams
        mock_jelly = MagicMock()
        mock_jelly.status = 200
        mock_jelly.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_jelly.read.return_value = b"<html><head></head><body>Jellyfin</body></html>"
        mock_jelly.__enter__.return_value = mock_jelly
        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_jelly):
            status, body, _ = self.request("/jellyfin/web/index.html", auth=True)
            self.assertEqual(status, 200)
            self.assertIn(b'<base href="/jellyfin/web/">', body)

            status, body, _ = self.request("/jellyfin/user-1/enc-1/web/index.html", auth=True)
            self.assertEqual(status, 200)
            self.assertIn(b'<base href="/jellyfin/user-1/enc-1/web/">', body)

        # 6. Referer fallback for unhandled subresources
        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_resp):
            status, _, _ = self.request("/Content/prowlarr.css", auth=True, headers={"Referer": "http://localhost:8088/service-proxy/prowlarr/"})
            self.assertEqual(status, 200)

        # 7. Unreachable service returns 502 Bad Gateway
        with patch.object(portal._PROXY_OPENER, "open", side_effect=OSError("Connection refused")):
            status, body, _ = self.request("/service-proxy/prowlarr/", auth=True, headers={"Accept": "application/json"})
            self.assertEqual(status, 502)
            data = json.loads(body)
            self.assertEqual(data.get("error"), "Bad Gateway")

            # HTML response for browser requests without Accept: application/json
            status_html, body_html, _ = self.request("/service-proxy/prowlarr/", auth=True)
            self.assertEqual(status_html, 502)
            self.assertIn(b"Connecting to prowlarr", body_html)

    def test_comet_check_endpoints_removed(self):
        status, _, _ = self.request("/api/comet-check", auth=True)
        self.assertEqual(status, 404)
        status, _, _ = self.request("/api/comet-check", "POST", {"id": "tt0137523"}, auth=True)
        self.assertEqual(status, 404)

    def test_service_proxy_pictorium_forwards_without_access_key(self):
        # Pictorium runs single-user in this stack: its TMDB key comes from
        # the instance environment, so the proxy forwards plainly — no
        # access-key redirect, cookie, or query injection.
        with patch.object(portal._PROXY_OPENER, "open") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.headers = {"Content-Type": "text/html"}
            mock_resp.read.return_value = b"<html>pictorium</html>"
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp
            status, body, headers = self.request(
                "/service-proxy/pictorium/", auth=True)
            self.assertEqual(status, 200)
            target = mock_open.call_args.args[0].full_url
            self.assertNotIn("access_key", target)
            self.assertIn(b"pictorium", body)
            self.assertNotIn("pp_access_key", headers.get("Set-Cookie", ""))

    def test_service_proxy_infinidysk_is_not_routed(self):
        status, body, headers = self.request("/service-proxy/infinidysk/overview", auth=True)
        self.assertEqual(status, 404)
        self.assertFalse(hasattr(portal, "get_infinidysk_session_cookie"))

    def test_service_proxy_prowlarr_rewrites_urlbase_and_injects_apikey(self):
        # 1. HTML rewrite
        mock_html_resp = MagicMock()
        mock_html_resp.status = 200
        mock_html_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_html_resp.read.return_value = b'<!doctype html><html><head><script>window.Prowlarr = {\n  urlBase: ""\n};</script><link href="/Content/styles.css" rel="stylesheet"><script src="/index-123.js"></script></head><body></body></html>'
        mock_html_resp.__enter__.return_value = mock_html_resp

        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_html_resp):
            status, body, _ = self.request("/service-proxy/prowlarr/", auth=True)
            self.assertEqual(status, 200)
            body_str = body.decode("utf-8")
            self.assertIn('urlBase: "/service-proxy/prowlarr"', body_str)
            self.assertIn('/service-proxy/prowlarr/Content/styles.css', body_str)
            self.assertIn('/service-proxy/prowlarr/index-123.js', body_str)

        # 2. initialize.json rewrite
        mock_init_resp = MagicMock()
        mock_init_resp.status = 200
        mock_init_resp.headers = {"Content-Type": "application/json"}
        mock_init_resp.read.return_value = b'{"apiRoot": "/api/v1", "urlBase": "", "apiKey": "test-key"}'
        mock_init_resp.__enter__.return_value = mock_init_resp

        with patch.object(portal._PROXY_OPENER, "open", return_value=mock_init_resp):
            status, body, _ = self.request("/service-proxy/prowlarr/initialize.json", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data["urlBase"], "/service-proxy/prowlarr")
            self.assertEqual(data["apiRoot"], "/service-proxy/prowlarr/api/v1")

        # 3. API Key injection
        captured = []
        mock_api_resp = MagicMock()
        mock_api_resp.status = 200
        mock_api_resp.headers = {"Content-Type": "application/json"}
        mock_api_resp.read.return_value = b'{"indexers": []}'
        mock_api_resp.__enter__.return_value = mock_api_resp

        def capture_open(req, *args, **kwargs):
            captured.append(req)
            return mock_api_resp

        with patch.object(portal._PROXY_OPENER, "open", side_effect=capture_open), \
             patch.dict(os.environ, {"PROWLARR_API_KEY": "prowlarr-secret-key"}), \
             patch.object(portal, "read_saved_env", return_value={"PROWLARR_API_KEY": "prowlarr-secret-key"}):
            status, body, _ = self.request("/service-proxy/prowlarr/api/v1/indexerstats", auth=True)
            self.assertEqual(status, 200)
            self.assertTrue(len(captured) > 0)
            self.assertEqual(captured[0].headers.get("X-api-key"), "prowlarr-secret-key")
            self.assertEqual(captured[0].selector, "/api/v1/indexerstats")

        # 4. Referer fallback for /api/v1/... routes without /service-proxy/ prefix
        captured.clear()
        with patch.object(portal._PROXY_OPENER, "open", side_effect=capture_open):
            status, body, _ = self.request("/api/v1/indexerstats", auth=True, headers={"Referer": "http://localhost:8088/service-proxy/prowlarr/"})
            self.assertEqual(status, 200)
            self.assertTrue(len(captured) > 0)
            self.assertEqual(captured[0].selector, "/api/v1/indexerstats")

        # 5. Cookie fallback for SPA routes when Referer is absent or lost
        captured.clear()
        with patch.object(portal._PROXY_OPENER, "open", side_effect=capture_open):
            status, body, _ = self.request("/activity/queue", auth=True, headers={"Cookie": "active_service_proxy=prowlarr"})
            self.assertEqual(status, 200)
            self.assertTrue(len(captured) > 0)
            self.assertEqual(captured[0].selector, "/activity/queue")

    def test_app_webmanifest(self):
        status, body, headers = self.request("/app.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", headers.get("Content-Type", ""))
        manifest = json.loads(body.decode("utf-8"))
        self.assertEqual(manifest.get("short_name"), "AIOStreams")
        self.assertEqual(manifest.get("display"), "standalone")

    def test_player_preferences_lifecycle(self):
        # 1. GET initial preferences
        status, body, _ = self.request("/api/player-preferences", auth=True)
        self.assertEqual(status, 200)
        prefs = json.loads(body.decode("utf-8"))
        self.assertIn("audioLanguage", prefs)

        # 2. POST update preferences (isolated from any AIOStreams UUID left in shared .env)
        new_prefs = {
            "audioLanguage": "jpn",
            "audioFallback": "eng",
            "subtitleMode": "sdh",
            "subtitleLanguage": "eng",
            "fontScale": 120
        }
        with patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=(None, None)):
            status, body, _ = self.request("/api/player-preferences", "POST", new_prefs, auth=True, headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        res = json.loads(body.decode("utf-8"))
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("preferences", {}).get("audioLanguage"), "jpn")

        # 3. GET verify updated preferences
        status, body, _ = self.request("/api/player-preferences", auth=True)
        self.assertEqual(status, 200)
        updated = json.loads(body.decode("utf-8"))
        self.assertEqual(updated.get("audioLanguage"), "jpn")
        self.assertEqual(updated.get("fontScale"), 120)

    def test_cookie_secure_only_over_https(self):
        # Plain loopback http: no Secure (browsers would drop the cookie).
        _, _, headers = self.request("/", auth=True)
        self.assertNotIn("Secure", headers.get("Set-Cookie", ""))
        # Trusted (loopback) proxy asserting https: Secure on the clearing cookie.
        _, _, headers = self.request(
            "/", auth=True, headers={"X-Forwarded-Proto": "https"})
        self.assertIn("Secure", headers.get("Set-Cookie", ""))

    def test_static_asset_cookie_isolation(self):
        # 1. Root page and dashboard clear the active_service_proxy cookie
        status, _, headers = self.request("/", auth=True)
        self.assertEqual(status, 200)
        set_cookie = headers.get("Set-Cookie", "")
        self.assertIn("active_service_proxy=;", set_cookie)
        self.assertIn("Max-Age=0", set_cookie)

        status, _, headers = self.request("/dashboard", auth=True)
        self.assertEqual(status, 200)
        self.assertIn("active_service_proxy=;", headers.get("Set-Cookie", ""))

        # 2. Static assets are never forwarded to backend proxy even if proxy cookie/referer are sent
        (self.root / "assets" / "app.js").write_text("console.log('portal');")
        (self.root / "templates").mkdir(exist_ok=True)
        (self.root / "templates" / "test.json").write_text("{}")

        with patch.object(portal._PROXY_OPENER, "open") as mock_open:
            status, body, headers = self.request(
                "/assets/app.js",
                headers={
                    "Cookie": "active_service_proxy=prowlarr",
                    "Referer": "http://localhost:8088/service-proxy/prowlarr/",
                },
            )
            mock_open.assert_not_called()
            self.assertEqual(status, 200)

            # Templates and webmanifest are also isolated from proxying
            # (template files sit behind the portal login).
            status, body, _ = self.request(
                "/templates/test.json",
                auth=True,
                headers={"Cookie": "active_service_proxy=prowlarr"},
            )
            mock_open.assert_not_called()
            self.assertEqual(status, 200)

            status, body, _ = self.request(
                "/app.webmanifest",
                headers={"Cookie": "active_service_proxy=prowlarr"},
            )
            mock_open.assert_not_called()
            self.assertEqual(status, 200)

    def test_watch_route_web_player_redirect(self):
        # 0. Unauthenticated requests to /watch and /watch/* must be rejected
        for unauth_path in ("/watch", "/watch/", "/watch/web/index.html"):
            self.assertEqual(self.request(unauth_path, auth=False)[0], 401)

        # 1. /watch without trailing slash redirects to /watch/
        status, _, headers = self.request("/watch", auth=True)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "/watch/")

        # 2. /watch?source=card preserves query string in redirect
        status, _, headers = self.request("/watch?source=card", auth=True)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "/watch/?source=card")

        # 3. When Jellyfin is disabled, /watch/ returns 503
        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "false"}), \
             patch.object(portal, "read_saved_env", return_value={"JELLYFIN_ENABLED": "false"}):
            status, body, _ = self.request("/watch/", auth=True)
            self.assertEqual(status, 503)
            self.assertIn(b"Media Player Disabled", body)

        # 4. When Jellyfin credentials are not configured, /watch/ returns 503
        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "true"}), \
             patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=(None, None)):
            status, body, _ = self.request("/watch/", auth=True)
            self.assertEqual(status, 503)
            self.assertIn(b"Media Player Setup Required", body)

        # 5. When credentials exist, /watch/ redirects with 302 to AIOStreams Jellyfin web player
        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "true", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "http://localhost:3001", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=("test-uuid", "test-enc-pass")):
            status, _, headers = self.request("/watch/", auth=True)
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://localhost:3001/jellyfin/test-uuid/test-enc-pass/web/")

            # Deep link subpath preservation
            status, _, headers = self.request("/watch/web/index.html?serverId=123", auth=True)
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://localhost:3001/jellyfin/test-uuid/test-enc-pass/web/index.html?serverId=123")

            # External domain preservation
            with patch.object(portal, "read_saved_env", return_value={"BASE_URL": "https://stream.example.com"}):
                status, _, headers = self.request("/watch/", auth=True)
                self.assertEqual(status, 302)
                self.assertEqual(headers.get("Location"), "https://stream.example.com/jellyfin/test-uuid/test-enc-pass/web/")

    def test_cloudflare_status_does_not_expose_run_token(self):
        token = base64.b64encode(json.dumps({"a": "fixture-account", "t": "fixture-tunnel", "s": "fixture-secret"}).encode()).decode()
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={}), \
             patch.object(portal, "read_saved_env", return_value={"CLOUDFLARE_TUNNEL_TOKEN": token}):
            for path in ("/api/cloudflare/status", "/api/env"):
                status, body, _ = self.request(path, "GET", auth=True)
                self.assertEqual(status, 200)
                self.assertNotIn(token.encode(), body)
                self.assertNotIn(b"fixture-secret", body)

    def test_cloudflare_start_passes_saved_or_entered_token(self):
        for payload, expected in (({"action": "start"}, "saved-fixture"),
                                  ({"action": "restart", "token": "new-fixture"}, "new-fixture")):
            with patch.object(portal, "read_saved_env", return_value={"CLOUDFLARE_TUNNEL_TOKEN": "saved-fixture"}), \
                 patch.object(portal, "save_env_updates"), \
                 patch("tools.cloudflare_helper.manage_local_tunnel", return_value={"success": True}) as manage:
                status, _, _ = self.request("/api/cloudflare/tunnel", "POST", payload, auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(manage.call_args.kwargs["token"], expected)

    def test_cloudflare_dns_reuses_api_key_but_not_another_tunnels_token(self):
        token = base64.b64encode(json.dumps({"a": "fixture-account", "t": "old-tunnel", "s": "fixture-secret"}).encode()).decode()
        saved = {"CLOUDFLARE_API_TOKEN": "saved-api-fixture", "CLOUDFLARE_TUNNEL_TOKEN": token}
        with patch.object(portal, "read_saved_env", return_value=saved), \
             patch.object(portal, "save_env_updates"), \
             patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={"available": True, "local_tunnel": None, "external_connectors": [], "has_external": False}), \
             patch("tools.cloudflare_helper.push_cloudflare_dns", return_value={"success": True, "message": "DNS updated", "account_id": "fixture-account", "tunnel_id": "new-tunnel"}) as push, \
             patch("tools.cloudflare_helper.fetch_cloudflare_tunnel_token", return_value={"success": False}), \
             patch("tools.cloudflare_helper.manage_local_tunnel") as manage:
            status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {"hostname": "watch.example.com", "cname_target": "new-tunnel.cfargotunnel.com"}, auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(push.call_args.kwargs["api_token"], "saved-api-fixture")
            self.assertFalse(json.loads(body)["tunnel_started"])
            manage.assert_not_called()

    def test_cloudflare_status_endpoint(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "status": "running", "is_local": True},
            "external_connectors": [{"id": "abc12345", "name": "docktun-cloudflared", "status": "Created", "is_local": False}],
            "has_external": True
        }
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "https://watch.example.com"}):
            status, body, _ = self.request("/api/cloudflare/status", "GET", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["success"])
            self.assertTrue(data["has_external"])
            self.assertEqual(len(data["external_connectors"]), 1)
            self.assertEqual(data["external_connectors"][0]["name"], "docktun-cloudflared")
            self.assertEqual(data["current_host"], "watch.example.com")

    def test_cloudflare_push_dns_endpoint(self):
        # 1. Missing api_token -> 400
        with patch.dict(os.environ, {"CLOUDFLARE_API_TOKEN": ""}), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "https://watch.example.com"}):
            status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {"api_token": ""}, auth=True)
            self.assertEqual(status, 400)
            data = json.loads(body.decode("utf-8"))
            self.assertIn("API Token is required", data.get("error", ""))

        # 2. Successful push
        mock_push = {
            "success": True,
            "action": "created",
            "hostname": "watch.example.com",
            "cname_target": "tun123.cfargotunnel.com",
            "zone_name": "example.com",
            "record_id": "rec-123",
            "message": "✓ Successfully created Cloudflare CNAME record"
        }
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={"available": True, "local_tunnel": None, "external_connectors": [], "has_external": False}), \
             patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=mock_push):
            status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                "api_token": "valid_token",
                "hostname": "watch.example.com",
                "cname_target": "tun123.cfargotunnel.com"
            }, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["success"])
            self.assertEqual(data["record_id"], "rec-123")

    def test_cloudflare_tunnel_action_endpoint(self):
        with patch("tools.cloudflare_helper.manage_local_tunnel", return_value={"success": True, "action": "start"}):
            status, body, _ = self.request("/api/cloudflare/tunnel", "POST", {"action": "start"}, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["success"])
            self.assertEqual(data["action"], "start")

    def test_cloudflare_push_dns_fallback_to_saved_env(self):
        mock_push = {
            "success": True,
            "action": "created",
            "hostname": "watch.example.com",
            "cname_target": "c7b74447-4951-4d37-882f-2d4e73b22cf1.cfargotunnel.com",
            "zone_name": "example.com",
            "record_id": "rec-saved-123",
            "message": "✓ Successfully created Cloudflare CNAME record"
        }
        with patch.object(portal, "read_saved_env", return_value={"CLOUDFLARE_TUNNEL_TOKEN": "c7b74447-4951-4d37-882f-2d4e73b22cf1", "CLOUDFLARE_ZONE_ID": "zone-xyz"}):
            with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={"available": True, "local_tunnel": None, "external_connectors": [], "has_external": False}), \
                 patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=mock_push) as mock_fn:
                status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                    "api_token": "valid_token",
                    "hostname": "watch.example.com",
                    "tunnel_token": ""
                }, auth=True)
                self.assertEqual(status, 200)
                mock_fn.assert_called_once()
                call_kwargs = mock_fn.call_args[1]
                self.assertEqual(call_kwargs["cname_target"], "c7b74447-4951-4d37-882f-2d4e73b22cf1.cfargotunnel.com")
                self.assertEqual(call_kwargs["tunnel_id"], "c7b74447-4951-4d37-882f-2d4e73b22cf1")
                self.assertEqual(call_kwargs["zone_id"], "zone-xyz")

    def test_cloudflare_env_persistence_and_exposure(self):
        before = (self.root / ".env").read_bytes()
        try:
            save_payload = {
                "CLOUDFLARE_TUNNEL_TOKEN": "cloudflared tunnel run --token c7b74447-4951-4d37-882f-2d4e73b22cf1",
                "CLOUDFLARE_ZONE_ID": "my_zone_123",
                "CLOUDFLARE_API_TOKEN": "secret_api_token"
            }
            status, body, _ = self.request("/api/save-env", "POST", save_payload, auth=True)
            self.assertEqual(status, 200)

            status, body, _ = self.request("/api/env", "GET", auth=True)
            self.assertEqual(status, 200)
            env_data = json.loads(body.decode("utf-8"))
            self.assertTrue(env_data.get("CLOUDFLARE_TUNNEL_TOKEN_SAVED"))
            self.assertEqual(env_data.get("CLOUDFLARE_ZONE_ID"), "my_zone_123")
            self.assertTrue(env_data.get("CLOUDFLARE_API_TOKEN_SAVED"))
            self.assertNotIn("CLOUDFLARE_API_TOKEN", env_data)
            self.assertTrue(env_data.get("CLOUDFLARE_TUNNEL_METADATA", {}).get("valid"))
            self.assertEqual(env_data.get("CLOUDFLARE_TUNNEL_METADATA", {}).get("tunnel_id"), "c7b74447-4951-4d37-882f-2d4e73b22cf1")
        finally:
            (self.root / ".env").write_bytes(before)


    def test_unmapped_api_get_returns_json_404(self):
        status, body, headers = self.request("/api/nonexistent_test_route", auth=True)
        self.assertEqual(status, 404)
        self.assertEqual(headers.get("Content-Type"), "application/json")
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data.get("error"), "Endpoint not found")

    def test_defensive_route_error_handling(self):
        leak_indicator = "C:\\sensitive\\system\\path\\to\\aio\\secret_token.txt"

        # 1. /api/playback-readiness error masking
        with patch.object(portal, "playback_readiness", side_effect=Exception(f"Readiness error: {leak_indicator}")):
            status, body, _ = self.request("/api/playback-readiness", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 2. /api/integrations error masking
        with patch.object(portal, "probe_integration", side_effect=Exception(f"Probe crash: {leak_indicator}")):
            status, body, _ = self.request("/api/integrations", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 3. /api/maintenance error masking
        with patch.object(portal, "maintenance_snapshot", side_effect=Exception(f"Snapshot crash: {leak_indicator}")):
            status, body, _ = self.request("/api/maintenance", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 4. /api/diagnostics error masking
        with patch.object(portal, "diagnostics_snapshot", side_effect=Exception(f"Diagnostics crash: {leak_indicator}")):
            status, body, _ = self.request("/api/diagnostics", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 5. /api/config-export error masking
        with patch.object(portal, "config_export", side_effect=Exception(f"Export crash: {leak_indicator}")):
            status, body, _ = self.request("/api/config-export", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 6. /api/player-preferences POST ValueError vs Exception
        with patch.object(portal, "save_player_preferences", side_effect=ValueError("Invalid speed parameter")):
            status, body, _ = self.request("/api/player-preferences", "POST", {"speed": 99}, auth=True)
            self.assertEqual(status, 400)
            data = json.loads(body)
            self.assertEqual(data.get("error"), "Invalid speed parameter")

        with patch.object(portal, "save_player_preferences", side_effect=Exception(f"DB crash: {leak_indicator}")):
            status, body, _ = self.request("/api/player-preferences", "POST", {"speed": 1}, auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertIn("Internal server error", data.get("error", ""))

        # 7. /api/cloudflare/push-dns error masking
        with patch("tools.cloudflare_helper.push_cloudflare_dns", side_effect=Exception(f"CF API crash: {leak_indicator}")):
            status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                "api_token": "token",
                "hostname": "watch.example.com",
                "cname_target": "target.cfargotunnel.com"
            }, auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

        # 8. /api/cloudflare/tunnel error masking
        with patch("tools.cloudflare_helper.manage_local_tunnel", side_effect=Exception(f"Tunnel crash: {leak_indicator}")):
            status, body, _ = self.request("/api/cloudflare/tunnel", "POST", {"action": "start"}, auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

        # 9. /api/lumiere/rebuild error masking (controller transport failure)
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", side_effect=Exception(f"Lumiere exec crash: {leak_indicator}")):
            status, body, _ = self.request("/api/lumiere/rebuild", "POST", auth=True)
            self.assertEqual(status, 503)
            self.assertNotIn(leak_indicator.encode(), body)
            data = json.loads(body)
            self.assertFalse(data.get("success"))

    def test_backups_restore_endpoint_validation_and_execution(self):
        self.assertEqual(self.request("/api/backups/restore", "POST", {"filename": "a.tar.gz"}, auth=False)[0], 401)
        self.assertEqual(self.request("/api/backups/restore", "POST", {"filename": "a.tar.gz"}, auth=True, headers={"Origin": "https://untrusted.example"})[0], 403)

        for bad in ("", "../escape.tar.gz", "sub/a.tar.gz", "not-an-archive.zip", ".hidden.tar.gz"):
            status, body, _ = self.request("/api/backups/restore", "POST", {"filename": bad}, auth=True)
            self.assertEqual(status, 400, f"Expected 400 for filename={bad!r}")
            self.assertFalse(json.loads(body)["success"])

        backup_dir = self.root / "backups"
        backup_dir.mkdir(exist_ok=True)
        status, _, _ = self.request("/api/backups/restore", "POST", {"filename": "missing-backup.tar.gz"}, auth=True)
        self.assertEqual(status, 404)

        archive = backup_dir / "aio-backup-20261125-000000-abcdef123456.tar.gz"
        archive.write_bytes(b"fixture-tar")
        with patch.object(portal, "setup_snapshot", return_value={"updating": True}), \
             patch("tools.backup.restore_backup") as mock_restore:
            self.assertEqual(self.request("/api/backups/restore", "POST", {"filename": archive.name}, auth=True)[0], 409)
            mock_restore.assert_not_called()
        with patch("tools.backup.preflight_restore", return_value={"ok": True}, create=True), \
             patch("tools.backup.restore_backup", return_value=True) as mock_restore:
            status, body, _ = self.request("/api/backups/restore", "POST", {"filename": archive.name}, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data["success"])
            self.assertEqual(data["filename"], archive.name)
            mock_restore.assert_called_once()

        with patch("tools.backup.preflight_restore", return_value={"ok": True}, create=True), \
             patch("tools.backup.restore_backup", return_value=False):
            status, body, _ = self.request("/api/backups/restore", "POST", {"filename": archive.name}, auth=True)
            self.assertEqual(status, 500)
            self.assertFalse(json.loads(body)["success"])

        with tempfile.TemporaryDirectory() as outside:
            ext = Path(outside) / "outside.tar.gz"
            ext.write_bytes(b"outside")
            link_path = backup_dir / "symlink-backup.tar.gz"
            try:
                link_path.symlink_to(ext)
            except OSError:
                return
            with patch("tools.backup.restore_backup") as mock_restore:
                status, _, _ = self.request("/api/backups/restore", "POST", {"filename": link_path.name}, auth=True)
                self.assertEqual(status, 400)
                mock_restore.assert_not_called()

    def test_clean_cache_endpoint_options_and_defaults(self):
        with patch("tools.clean_cache.clean_stack_cache", return_value={"success": True, "dry_run": False, "total_bytes": 0, "freed_mb": 0.0, "freed_gb": 0.0, "total_files": 0, "details": [], "errors": []}) as clean:
            status, body, _ = self.request("/api/clean-cache", "POST", b"", auth=True, headers={"Content-Length": "0"})
            self.assertEqual(status, 200)
            clean.assert_called_once_with(Path(portal.WEB_ROOT), include_poster_cache=False, dry_run=False)

        with patch("tools.clean_cache.clean_stack_cache", return_value={"success": True, "dry_run": True, "total_bytes": 1024, "freed_mb": 0.0, "freed_gb": 0.0, "total_files": 1, "details": [], "errors": []}) as clean:
            status, body, _ = self.request("/api/clean-cache", "POST", {"dry_run": True, "include_poster_cache": True}, auth=True)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["dry_run"])
            clean.assert_called_once_with(Path(portal.WEB_ROOT), include_poster_cache=True, dry_run=True)

        status, _, _ = self.request("/api/clean-cache", "POST", {"dry_run": "yes"}, auth=True)
        self.assertEqual(status, 400)

    def test_setup_env_keys_masked_preserved_and_exposed(self):
        status, _, _ = self.request("/api/save-env", "POST", {
            "AIO_ANIME_REPLICAS": "1",
            "ENABLE_ANIME_SOURCES": "true",
            "CLOUDFLARE_TUNNEL_TOKEN": "",
            "OPENSUBTITLES_API_KEY": "os-secret-value",
            "EASYNEWS_USER": "easyuser",
            "EASYNEWS_PASSWORD": "easypass-secret",
            "AIO_PRECACHE_NEXT_EPISODE": "true",
            "JELLYFIN_ENABLED": "false",
        }, auth=True)
        self.assertEqual(status, 200)

        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        self.assertNotIn(b"os-secret-value", body)
        self.assertNotIn(b"easypass-secret", body)
        data = json.loads(body)
        self.assertEqual(data["AIO_ANIME_REPLICAS"], "1")
        self.assertEqual(data["AIO_TUNNEL_REPLICAS"], "0")
        self.assertEqual(data["EASYNEWS_USER"], "easyuser")
        self.assertTrue(data["EASYNEWS_PASSWORD_SAVED"])
        self.assertTrue(data["OPENSUBTITLES_API_KEY_SAVED"])
        self.assertIn("OPENSUBTITLES_API_KEY", data["configuredKeys"])
        self.assertIn("EASYNEWS_PASSWORD", data["configuredKeys"])
        self.assertEqual(data["AIO_PRECACHE_NEXT_EPISODE"], "true")
        self.assertEqual(data["JELLYFIN_ENABLED"], "false")

        # Omitting masked secrets on subsequent save preserves them
        status, _, _ = self.request("/api/save", "POST", {"EASYNEWS_USER": "easyuser2"}, auth=True)
        self.assertEqual(status, 200)
        saved = portal.read_saved_env()
        self.assertEqual(saved.get("OPENSUBTITLES_API_KEY"), "os-secret-value")
        self.assertEqual(saved.get("EASYNEWS_PASSWORD"), "easypass-secret")
        self.assertEqual(saved.get("EASYNEWS_USER"), "easyuser2")

        status, _, _ = self.request("/api/save-env", "POST", {"AIO_PRECACHE_NEXT_EPISODE": "invalid"}, auth=True)
        self.assertEqual(status, 400)

    def test_feature_batch4_env_keys_validated_and_exposed(self):
        status, _, _ = self.request("/api/save-env", "POST", {
            "AIO_LIVE_TV_ENABLED": "true",
            "AIO_LIVE_TV_M3U_URL": "https://iptv-org.github.io/iptv/countries/us.m3u",
            "AIO_LIVE_TV_XMLTV_URL": "https://example.com/guide.xml",
            "AIO_LIVE_TV_XTREAM_SERVER": "http://provider.example.test:8080",
            "AIO_LIVE_TV_XTREAM_USERNAME": "xtream-user",
            "AIO_LIVE_TV_XTREAM_PASSWORD": "xtream-secret",
            "USENET_PAR2_REBUILD": "true",
            "AIO_PRECACHE_FAILOVER": "true",
        }, auth=True)
        self.assertEqual(status, 200)

        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        self.assertNotIn(b"xtream-secret", body)
        data = json.loads(body)
        self.assertEqual(data["AIO_LIVE_TV_ENABLED"], "true")
        # Secret-bearing sources expose SAVED flags, never their values.
        self.assertTrue(data["AIO_LIVE_TV_M3U_URL_SAVED"])
        self.assertTrue(data["AIO_LIVE_TV_XMLTV_URL_SAVED"])
        self.assertEqual(data["AIO_LIVE_TV_XTREAM_SERVER"], "http://provider.example.test:8080")
        self.assertTrue(data["AIO_LIVE_TV_XTREAM_USERNAME_SAVED"])
        self.assertNotIn("AIO_LIVE_TV_M3U_URL", data)
        self.assertNotIn("AIO_LIVE_TV_XTREAM_USERNAME", data)
        self.assertNotIn(b"countries/us.m3u", body)
        self.assertTrue(data["AIO_LIVE_TV_XTREAM_PASSWORD_SAVED"])
        self.assertIn("AIO_LIVE_TV_XTREAM_PASSWORD", data["configuredKeys"])
        self.assertEqual(data["USENET_PAR2_REBUILD"], "true")
        self.assertEqual(data["AIO_PRECACHE_FAILOVER"], "true")

        # Invalid booleans and URLs are rejected by save-env.
        for values in (
                {"AIO_LIVE_TV_ENABLED": "yes"},
                {"USENET_PAR2_REBUILD": "yes"},
                {"AIO_PRECACHE_FAILOVER": "yes"},
                {"AIO_LIVE_TV_M3U_URL": "ftp://example.com/list.m3u"},
                {"AIO_LIVE_TV_XMLTV_URL": "not-a-url"},
                {"AIO_LIVE_TV_XTREAM_SERVER": "https://user:pass@example.com"}):
            with self.subTest(values=values):
                status, _, _ = self.request("/api/save-env", "POST", values, auth=True)
                self.assertEqual(status, 400)

        # Config import accepts the new keys and rejects bad values the same way.
        status, _, _ = self.request(
            "/api/config-import", "POST",
            {"format": "aio-local-config-v1", "values": {
                "AIO_LIVE_TV_ENABLED": "true",
                "AIO_LIVE_TV_M3U_URL": "https://iptv-org.github.io/iptv/index.m3u",
                "USENET_PAR2_REBUILD": "false",
                "AIO_PRECACHE_FAILOVER": "false",
            }},
            auth=True, headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        for values in (
                {"AIO_LIVE_TV_ENABLED": "yes"},
                {"AIO_LIVE_TV_M3U_URL": "ftp://example.com/x.m3u"}):
            with self.subTest(values=values):
                status, _, _ = self.request(
                    "/api/config-import", "POST",
                    {"format": "aio-local-config-v1", "values": values},
                    auth=True, headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 400)

    def test_smoke_test_and_playback_support_anime_and_safe_logs(self):
        response = type("Response", (), {
            "__enter__": lambda self: self,
            "__exit__": lambda self, *args: None,
            "read": lambda self: json.dumps({"streams": [{"url": "https://cdn.example.test/anime.mp4"}]}).encode(),
        })()
        with patch("urllib.request.urlopen", return_value=response) as mock_open:
            status, body, _ = self.request(
                "/api/smoke-test", "POST", {"kind": "anime", "id": "kitsu:12:1"}, auth=True,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["kind"], "anime")
            self.assertIn("/stream/anime/kitsu:12:1.json", mock_open.call_args[0][0])

        status, body, _ = self.request("/api/smoke-test", "POST", {"kind": "anime", "id": "bad id/.."}, auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "invalid")

        with patch.object(portal, "playback_readiness", return_value={"ready": True}), \
             patch.object(portal, "validate_provider", return_value={"status": "valid", "detail": "ok"}), \
             patch.object(portal, "read_saved_env", return_value={"REALDEBRID_API_KEY": "rd-key"}):
            pb = portal.run_playback_test(mode="debrid", content_id="kitsu:12:1", kind="anime")
            self.assertEqual(pb["kind"], "anime")
            self.assertEqual(pb["content_id"], "kitsu:12:1")

        for svc in ("shared-postgres", "shared-redis", "yomi"):
            with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
                 patch.object(portal, "control_request", return_value=(200, {"container": svc, "logs": f"{svc} log line\n"})):
                status, body, _ = self.request(f"/api/logs?container={svc}", auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["container"], svc)

    def test_cloudflare_helper_resolve_compose_project_fallback(self):
        from tools import cloudflare_helper
        with patch.dict(os.environ, {"AIO_PROJECT_NAME": "", "COMPOSE_PROJECT_NAME": "", "HOSTNAME": "portal-cid"}), \
             patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=(
                    "portal-cid\taiometadata-portal\tghcr.io/example/portal:latest\tUp\trunning\tpython portal.py\tcom.docker.compose.project=mgr-proj,com.docker.compose.service=portal\n"
                    "cid1\tmgr-cloudflared\tcloudflare/cloudflared:latest\tUp\trunning\ttunnel run\tcom.docker.compose.project=mgr-proj,com.docker.compose.service=cloudflared\n"
                    "cid2\tother-cloudflared\tcloudflare/cloudflared:latest\tUp\trunning\ttunnel run\tcom.docker.compose.project=other-proj,com.docker.compose.service=cloudflared\n"
                ),
                stderr="",
            )
            res = cloudflare_helper.check_cloudflare_containers()
            mock_run.assert_called_once()
            self.assertEqual(res["local_tunnel"]["name"], "mgr-cloudflared")
            self.assertEqual(len(res["external_connectors"]), 1)
            self.assertEqual(res["external_connectors"][0]["name"], "other-cloudflared")

        with patch.dict(os.environ, {"AIO_PROJECT_NAME": "mgr-proj", "COMPOSE_PROJECT_NAME": "", "HOSTNAME": "portal-cid"}), \
             patch("subprocess.run", side_effect=[MagicMock(returncode=0, stdout="", stderr="")]) as mock_run:
            status_res = cloudflare_helper.manage_local_tunnel("status")
            self.assertTrue(status_res["success"])
            self.assertEqual(status_res["status"], "not_created")
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args[0][0][:4], ["docker", "compose", "-p", "mgr-proj"])

        with patch.dict(os.environ, {"AIO_PROJECT_NAME": "", "COMPOSE_PROJECT_NAME": "", "HOSTNAME": "portal-cid"}), \
             patch("subprocess.run", side_effect=[MagicMock(returncode=0, stdout="", stderr="")]) as mock_run:
            status_res = cloudflare_helper.manage_local_tunnel("status")
            self.assertTrue(status_res["success"])
            self.assertEqual(status_res["status"], "not_created")
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args[0][0][:4], ["docker", "compose", "ps", "cloudflared"])

    def test_cloudflare_status_includes_topology_and_recommended_origin(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "status": "Not created", "state": "none", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [{"id": "abc12345", "name": "docktun-cf", "status": "Up 2 hours", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "active_external_connectors": [{"id": "abc12345", "name": "docktun-cf", "status": "Up 2 hours", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "has_external": True,
        }
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "https://watch.example.com", "PORT_AIOSTREAMS": "3001"}):
            status, body, _ = self.request("/api/cloudflare/status", "GET", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["connector_mode"], "external_bridge")
        self.assertEqual(data["recommended_origin"], "http://host.docker.internal:3001")
        self.assertEqual(data["aiostreams_port"], 3001)
        self.assertEqual(data["aiometadata_port"], 4005)
        self.assertEqual(data["aiometadata_origin"], "http://host.docker.internal:4005")
        self.assertIn("aiostreams:3000", data["origin_warning"])
        self.assertTrue(any(c["url"] == "http://127.0.0.1:3001" for c in data["origin_candidates"]))

    def test_cloudflare_push_dns_forwards_service_url_and_skips_duplicate_local_tunnel_for_external(self):
        before = (self.root / ".env").read_bytes()
        try:
            mock_containers = {
                "available": True,
                "local_tunnel": {"name": "aio-tunnel", "status": "Not created", "state": "none", "is_local": True},
                "external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
                "active_external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
                "has_external": True,
            }
            mock_push = {
                "success": True,
                "action": "updated",
                "hostname": "watch.example.com",
                "cname_target": "c7b74447-4951-4d37-882f-2d4e73b22cf1.cfargotunnel.com",
                "zone_name": "example.com",
                "record_id": "rec-1",
                "service_url": "http://127.0.0.1:3001",
                "ingress_configured": True,
                "ingress_action": "repaired",
                "repaired": True,
                "previous_service_url": "http://aiostreams:3000",
                "message": "Repaired ingress",
            }
            with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
                 patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=mock_push) as push_mock, \
                 patch("tools.cloudflare_helper.manage_local_tunnel") as manage_mock:
                status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                    "api_token": "valid_token",
                    "hostname": "watch.example.com",
                    "cname_target": "c7b74447-4951-4d37-882f-2d4e73b22cf1.cfargotunnel.com",
                    "service_url": "http://127.0.0.1:3001",
                }, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["repaired"])
            self.assertEqual(data["service_url"], "http://127.0.0.1:3001")
            self.assertTrue(data["external_connector_active"])
            self.assertFalse(data["tunnel_started"])
            self.assertEqual(push_mock.call_args[1]["service_url"], "http://127.0.0.1:3001")
            manage_mock.assert_not_called()

            # Invalid service_url -> 400
            status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                "api_token": "valid_token",
                "hostname": "watch.example.com",
                "cname_target": "tun123.cfargotunnel.com",
                "service_url": "http://127.0.0.1:3001/bad-path",
            }, auth=True)
            self.assertEqual(status, 400)

            # SSRF / metadata service_url -> 400
            status, _, _ = self.request("/api/cloudflare/push-dns", "POST", {
                "api_token": "valid_token",
                "hostname": "watch.example.com",
                "cname_target": "tun123.cfargotunnel.com",
                "service_url": "http://169.254.169.254",
            }, auth=True)
            self.assertEqual(status, 400)

            # Non-string / non-bool payload fields -> 400 (never 500)
            for bad_payload in (
                {"api_token": "valid_token", "hostname": ["watch.example.com"], "cname_target": "tun123.cfargotunnel.com"},
                {"api_token": "valid_token", "hostname": "watch.example.com", "cname_target": "tun123.cfargotunnel.com", "sync_base_url": "true"},
            ):
                status, _, _ = self.request("/api/cloudflare/push-dns", "POST", bad_payload, auth=True)
                self.assertEqual(status, 400)
        finally:
            (self.root / ".env").write_bytes(before)

    def test_cloudflare_push_dns_detects_and_syncs_base_url_mismatch(self):
        before = (self.root / ".env").read_bytes()
        before_env = dict(os.environ)
        try:
            portal.save_env_updates({"BASE_URL": "http://localhost:3001", "AIOMETADATA_HOST": "http://localhost:4005"})
            mock_containers = {
                "available": True,
                "local_tunnel": {"name": "aio-tunnel", "status": "Not created", "state": "none", "is_local": True},
                "external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
                "active_external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
                "has_external": True,
            }
            mock_push = {
                "success": True,
                "action": "created",
                "hostname": "watch.example.com",
                "cname_target": "tun123.cfargotunnel.com",
                "zone_name": "example.com",
                "record_id": "rec-1",
                "service_url": "http://127.0.0.1:3001",
                "ingress_configured": True,
                "ingress_action": "created",
                "repaired": False,
                "message": "Created DNS record.",
            }
            with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
                 patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=dict(mock_push)):
                status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                    "api_token": "valid_token",
                    "hostname": "watch.example.com",
                    "cname_target": "tun123.cfargotunnel.com",
                    "service_url": "http://127.0.0.1:3001",
                }, auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body.decode("utf-8"))
            self.assertTrue(data["base_url_mismatch"])
            self.assertFalse(data["base_url_synced"])
            self.assertEqual(data["current_base_url"], "http://localhost:3001")
            self.assertEqual(data["recommended_base_url"], "https://watch.example.com")

            # Now push with sync_base_url=True -> persists BASE_URL & clears mismatch
            with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
                 patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=dict(mock_push)):
                status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                    "api_token": "valid_token",
                    "hostname": "watch.example.com",
                    "cname_target": "tun123.cfargotunnel.com",
                    "service_url": "http://127.0.0.1:3001",
                    "sync_base_url": True,
                }, auth=True)
            self.assertEqual(status, 200)
            synced = json.loads(body.decode("utf-8"))
            self.assertTrue(synced["base_url_synced"])
            self.assertFalse(synced["base_url_mismatch"])
            self.assertEqual(synced["current_base_url"], "https://watch.example.com")
            self.assertEqual(synced["recommended_base_url"], "https://watch.example.com")
            self.assertEqual(synced["BASE_URL"], "https://watch.example.com")
            saved_env = portal.read_saved_env()
            self.assertEqual(saved_env["BASE_URL"], "https://watch.example.com")
            self.assertEqual(saved_env["AIOMETADATA_HOST"], "https://aiometa.watch.example.com")

            # Subsequent push with matching BASE_URL -> base_url_mismatch=False
            with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value=mock_containers), \
                 patch("tools.cloudflare_helper.push_cloudflare_dns", return_value=dict(mock_push)):
                status, body, _ = self.request("/api/cloudflare/push-dns", "POST", {
                    "api_token": "valid_token",
                    "hostname": "watch.example.com",
                    "cname_target": "tun123.cfargotunnel.com",
                    "service_url": "http://127.0.0.1:3001",
                }, auth=True)
            self.assertEqual(status, 200)
            after = json.loads(body.decode("utf-8"))
            self.assertFalse(after["base_url_mismatch"])
            self.assertFalse(after["base_url_synced"])
        finally:
            (self.root / ".env").write_bytes(before)
            os.environ.clear()
            os.environ.update(before_env)
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")

    def test_env_scalar_validation_rejects_injection_and_bad_keys(self):
        for bad_updates in (
            {"BAD-KEY": "value"},
            {"BASE_URL": "https://ok.example\nEVIL=1"},
            {"BASE_URL": "https://ok.example\rEVIL=1"},
            {"BASE_URL": "https://ok.example\x00"},
            {"BASE_URL": ["not-scalar"]},
        ):
            with self.assertRaises(ValueError):
                portal.save_env_updates(bad_updates)

        for bad_base in ("https://ok.example$foo", "https://ok.example'bad", 'https://ok.example"bad'):
            status, _, _ = self.request("/api/save-env", "POST", {"BASE_URL": bad_base}, auth=True)
            self.assertEqual(status, 400)

    def test_proxy_config_cloudflare_respects_origin_url(self):
        with patch("tools.cloudflare_helper.check_cloudflare_containers", return_value={"available": True, "local_tunnel": None, "external_connectors": [], "has_external": False}):
            status, body, _ = self.request(
                "/api/proxy-config?format=cloudflare&base_url=https%3A%2F%2Fwatch.example.test&origin_url=http%3A%2F%2F127.0.0.1%3A3001",
                auth=True,
            )
            self.assertEqual(status, 200)
            text = body.decode("utf-8")
            self.assertIn("service: http://127.0.0.1:3001", text)
            self.assertIn("service: http://127.0.0.1:4005", text)

    def test_reachability_endpoint_auth_validation_and_execution(self):
        self.assertEqual(self.request("/api/reachability", "GET", auth=False)[0], 401)
        self.assertEqual(self.request("/api/reachability", "POST", {}, auth=False)[0], 401)
        self.assertEqual(
            self.request("/api/reachability", "POST", {}, auth=True, headers={"Origin": "https://untrusted.example"})[0],
            403,
        )

        mock_report = {
            "success": True,
            "ok": True,
            "status": "ok",
            "checked_at": "2026-11-27T06:35:00+00:00",
            "recommended_origin": "http://host.docker.internal:3001",
            "connector_mode": "external_bridge",
            "summary": {"total": 1, "passed": 1, "failed": 0, "warnings": 0, "skipped": 0},
            "checks": [{"id": "cloudflare:origin", "name": "Cloudflare Tunnel Origin Target", "category": "cloudflare", "target": "http://host.docker.internal:3001", "ok": True, "status": "ok", "required": True, "latency_ms": 2.1, "detail": "Reachable", "remediation": None}],
        }
        with patch("tools.reachability.run_reachability_checks", return_value=mock_report) as run_mock:
            status, body, _ = self.request("/api/reachability?origin_url=http%3A%2F%2F127.0.0.1%3A3001&include_remote=false", "GET", auth=True)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["ok"])
            self.assertEqual(run_mock.call_args[1]["origin_url"], "http://127.0.0.1:3001")
            self.assertFalse(run_mock.call_args[1]["include_remote"])

            status, body, _ = self.request("/api/reachability", "POST", {"service_url": "http://host.docker.internal:3001", "include_remote": True}, auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(run_mock.call_args[1]["origin_url"], "http://host.docker.internal:3001")
            self.assertTrue(run_mock.call_args[1]["include_remote"])

        for bad_origin_payload in (
            {"origin_url": "ftp://bad"},
            {"origin_url": "http://169.254.169.254"},
            {"origin_url": ["http://127.0.0.1:3001"]},
            {"include_streaming": "false"},
        ):
            status, _, _ = self.request("/api/reachability", "POST", bad_origin_payload, auth=True)
            self.assertEqual(status, 400)

        leak = "C:\\secret\\reachability_leak.txt"
        with patch("tools.reachability.run_reachability_checks", side_effect=RuntimeError(leak)):
            status, body, _ = self.request("/api/reachability", "GET", auth=True)
            self.assertEqual(status, 500)
            self.assertNotIn(leak.encode(), body)

    def test_zilean_scraping_decoupled_from_enable_dmm_in_compose_and_portal(self):
        import yaml
        repo_root = Path(__file__).resolve().parents[1]
        for compose_name in ("docker-compose.yml", "compose.manager.yml"):
            compose_data = yaml.safe_load((repo_root / compose_name).read_text(encoding="utf-8"))
            zilean_env = compose_data["services"]["zilean"]["environment"]
            self.assertIn("Zilean__Dmm__EnableScraping=${ZILEAN_ENABLE_SCRAPING:-${ENABLE_DMM:-true}}", zilean_env)
            self.assertNotIn("Zilean__Dmm__EnableScraping=${ENABLE_DMM:-${ZILEAN_ENABLE_SCRAPING:-true}}", zilean_env)
            self.assertIn("Zilean__Dmm__ScrapeSchedule=${ZILEAN_SCRAPE_SCHEDULE:-0 6 * * *}", zilean_env)
            self.assertIn("TZ=${TZ:-UTC}", zilean_env)
            self.assertIn("DOTNET_gcServer=${ZILEAN_GC_SERVER:-0}", zilean_env)
            self.assertIn("Zilean__Imdb__UseLucene=${ZILEAN_USE_LUCENE:-false}", zilean_env)
            self.assertIn("Zilean__Parsing__BatchSize=${ZILEAN_BATCH_SIZE:-5000}", zilean_env)

        status, _, _ = self.request(
            "/api/save-env", "POST",
            {
                "ENABLE_DMM": "true",
                "ZILEAN_ENABLE_SCRAPING": "false",
                "ZILEAN_SCRAPE_SCHEDULE": "0 6 * * *",
            },
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)

        status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("ENABLE_DMM"), "true")
        self.assertEqual(data.get("ZILEAN_ENABLE_SCRAPING"), "false")
        self.assertEqual(data.get("ZILEAN_SCRAPE_SCHEDULE"), "0 6 * * *")

        for bad_payload in (
            {"ZILEAN_ENABLE_SCRAPING": "invalid"},
            {"ZILEAN_SCRAPE_SCHEDULE": "not a cron"},
            {"ZILEAN_SCRAPE_SCHEDULE": "0 6 * * * ; echo hi"},
        ):
            status, _, _ = self.request(
                "/api/save-env", "POST", bad_payload,
                auth=True, headers={"Content-Type": "application/json"}
            )
            self.assertEqual(status, 400)

        status, _, _ = self.request(
            "/api/config-import", "POST",
            {
                "format": "aio-local-config-v1",
                "values": {
                    "ENABLE_DMM": "true",
                    "ZILEAN_ENABLE_SCRAPING": "false",
                    "ZILEAN_SCRAPE_SCHEDULE": "30 7 * * *",
                },
            },
            auth=True, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)


    def test_zilean_pause_saved_and_imported_independently(self):
        for path, value, expected in (('/api/save-env', '0', 'false'), ('/api/config-import', '1', 'true')):
            values = {'ENABLE_DMM': '1', 'ZILEAN_ENABLE_SCRAPING': value}
            payload = values if path == '/api/save-env' else {'format': 'aio-local-config-v1', 'values': values}
            status, _, _ = self.request(path, 'POST', payload, auth=True)
            self.assertEqual(status, 200)
            status, body, _ = self.request('/api/env', auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['ENABLE_DMM'], 'true')
            self.assertEqual(json.loads(body)['ZILEAN_ENABLE_SCRAPING'], expected)
            values['ZILEAN_ENABLE_SCRAPING'] = 'invalid'
            status, _, _ = self.request(path, 'POST', payload, auth=True)
            self.assertEqual(status, 400)
            values.update(ENABLE_DMM='0', ZILEAN_ENABLE_SCRAPING='1')
            self.assertEqual(self.request(path, 'POST', payload, auth=True)[0], 200)
            status, body, _ = self.request('/api/env', auth=True)
            self.assertEqual(json.loads(body)['ENABLE_DMM'], 'false')
            self.assertEqual(json.loads(body)['ZILEAN_ENABLE_SCRAPING'], 'true')

    def test_zilean_pause_legacy_fallback_and_explicit_override(self):
        for saved, expected in (({}, 'true'), ({'ENABLE_DMM': 'false'}, 'false'),
                                ({'ENABLE_DMM': 'false', 'ZILEAN_ENABLE_SCRAPING': ''}, 'false'),
                                ({'ENABLE_DMM': 'true', 'ZILEAN_ENABLE_SCRAPING': '0'}, 'false'),
                                ({'ENABLE_DMM': 'false', 'ZILEAN_ENABLE_SCRAPING': '1'}, 'true')):
            with self.subTest(saved=saved):
                Path(portal.ENV_PATH).write_text(''.join(f'{key}={value}\n' for key, value in saved.items()), encoding='utf-8')
                status, body, _ = self.request('/api/env', auth=True)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)['ZILEAN_ENABLE_SCRAPING'], expected)

    def test_save_env_validates_zilean_tuning_and_tz(self):
        status, _, _ = self.request(
            '/api/save-env', 'POST',
            {
                'ZILEAN_BATCH_SIZE': '1000',
                'ZILEAN_THREADS': '4',
                'ZILEAN_GC_SERVER': '0',
                'ZILEAN_SCRAPE_SCHEDULE': '30 6 * * *',
                'TZ': 'America/New_York',
            },
            auth=True, headers={'Content-Type': 'application/json'}
        )
        self.assertEqual(status, 200)
        status, body, _ = self.request('/api/env', auth=True)
        self.assertEqual(status, 200)
        saved = json.loads(body)
        self.assertEqual(saved['ZILEAN_BATCH_SIZE'], '1000')
        self.assertEqual(saved['ZILEAN_THREADS'], '4')
        self.assertEqual(saved['ZILEAN_GC_SERVER'], '0')
        self.assertEqual(saved['TZ'], 'America/New_York')

        for bad_payload in (
            {'ZILEAN_BATCH_SIZE': '50'},
            {'ZILEAN_BATCH_SIZE': 'not-a-number'},
            {'ZILEAN_THREADS': '0'},
            {'ZILEAN_THREADS': '32'},
            {'ZILEAN_GC_SERVER': '2'},
            {'TZ': 'Invalid Timezone!'},
        ):
            with self.subTest(bad_payload=bad_payload):
                status, _, _ = self.request(
                    '/api/save-env', 'POST', bad_payload,
                    auth=True, headers={'Content-Type': 'application/json'}
                )
                self.assertEqual(status, 400)

    def _reset_version_cache(self):
        # float("-inf") means "never probed": a 0.0 timestamp looks fresh
        # while time.monotonic() is still under max_age on a freshly
        # booted host (CI runners), so the cache would return "" without
        # probing — exactly the CI failure these tests cover.
        portal._AIOSTREAMS_VERSION_CACHE.update(version="", timestamp=float("-inf"))
        portal._AIOSTREAMS_LATEST_CACHE.update(version="", timestamp=float("-inf"))
        portal._STATUS_PROBE_CACHE.update(timestamp=float("-inf"))

    def _status_response(self, body):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = body
        mock_resp.__enter__.return_value = mock_resp
        return mock_resp

    def test_repush_config_runs_push_only_without_body(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = "[AIOStreams Setup] ✓ Configuration re-pushed to AIOStreams.\n"
        with patch.object(portal.subprocess, "run", return_value=result) as run, \
                patch.object(portal, "save_env_updates") as save:
            status, body, _ = self.request("/api/repush-config", "POST", {}, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["success"])
        save.assert_not_called()
        argv = run.call_args.args[0]
        self.assertIn("setup_stack.py", argv[-2])
        self.assertEqual(argv[-1], "--push-config-only")

    def test_repush_config_saves_profile_pair_before_pushing(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        payload = {"STREAMING_MODE": "usenet", "AIOMETADATA_TEMPLATE": "usenet-only.json"}
        with patch.object(portal.subprocess, "run", return_value=result) as run, \
                patch.object(portal, "save_env_updates") as save:
            status, body, _ = self.request("/api/repush-config", "POST", payload, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["success"])
        save.assert_called_once_with(payload)
        # The just-saved keys are passed to the child explicitly: setup_stack
        # only fills .env values missing from its environment.
        child_env = run.call_args.kwargs["env"]
        self.assertEqual(child_env["STREAMING_MODE"], "usenet")
        self.assertEqual(child_env["AIOMETADATA_TEMPLATE"], "usenet-only.json")

    def test_repush_config_saves_anime_flag(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        with patch.object(portal.subprocess, "run", return_value=result), \
                patch.object(portal, "save_env_updates") as save:
            status, body, _ = self.request(
                "/api/repush-config", "POST", {"ENABLE_ANIME_SOURCES": "true"}, auth=True,
                headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["success"])
        save.assert_called_once_with({"ENABLE_ANIME_SOURCES": "true"})

    def test_repush_config_rejects_invalid_values(self):
        for bad_payload in (
            {"STREAMING_MODE": "anime"},
            {"STREAMING_MODE": "all-local"},
            {"AIOMETADATA_TEMPLATE": "../secret.json"},
            {"AIOMETADATA_TEMPLATE": "sub/dir.json"},
            {"AIOMETADATA_TEMPLATE": ""},
            {"ENABLE_ANIME_SOURCES": "yes"},
        ):
            with self.subTest(bad_payload=bad_payload):
                with patch.object(portal.subprocess, "run") as run, \
                        patch.object(portal, "save_env_updates") as save:
                    status, body, _ = self.request(
                        "/api/repush-config", "POST", bad_payload, auth=True,
                        headers={"Content-Type": "application/json"})
                self.assertEqual(status, 400)
                self.assertFalse(json.loads(body)["success"])
                run.assert_not_called()
                save.assert_not_called()

    def test_repush_config_refuses_while_setup_is_running(self):
        job = {"status": "running", "step": "Connecting services",
               "logs": portal.SETUP_JOB["logs"], "exit_code": None}
        with patch.object(portal, "SETUP_JOB", job), \
                patch.object(portal.subprocess, "run") as run:
            status, body, _ = self.request("/api/repush-config", "POST", {}, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 409)
        self.assertFalse(json.loads(body)["success"])
        run.assert_not_called()

    def test_repush_config_reports_push_failure(self):
        result = MagicMock()
        result.returncode = 1
        result.stdout = "[Setup] ERROR: AIOStreams is unavailable.\n"
        with patch.object(portal.subprocess, "run", return_value=result):
            status, body, _ = self.request("/api/repush-config", "POST", {}, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 500)
        payload = json.loads(body)
        self.assertFalse(payload["success"])
        self.assertIn("exit 1", payload["error"])
        self.assertIn("AIOStreams is unavailable", payload["error"])

    def test_repush_config_reports_unwritable_env(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        with patch.object(portal.subprocess, "run", return_value=result) as run, \
                patch.object(portal, "save_env_updates", side_effect=OSError("disk full")) as save:
            status, body, _ = self.request("/api/repush-config", "POST",
                                           {"STREAMING_MODE": "debrid"}, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 500)
        payload = json.loads(body)
        self.assertFalse(payload["success"])
        self.assertIn("Could not save settings", payload["error"])
        save.assert_called_once_with({"STREAMING_MODE": "debrid"})
        run.assert_not_called()

    def test_repush_config_applies_saved_env_over_stale_portal_environ(self):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        saved = {
            "ENABLE_DMM": "false",
            "TMDB_API_KEY": "fresh-saved-tmdb",
            "STREAMING_MODE": "debrid",
        }
        with patch.dict(portal.os.environ, {"ENABLE_DMM": "true", "TMDB_API_KEY": "stale-startup-tmdb"}), \
                patch.object(portal, "read_saved_env", return_value=saved), \
                patch.object(portal, "save_env_updates"), \
                patch.object(portal.subprocess, "run", return_value=result) as run:
            status, body, _ = self.request(
                "/api/repush-config", "POST", {"STREAMING_MODE": "usenet"}, auth=True,
                headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["success"])
        child_env = run.call_args.kwargs["env"]
        self.assertEqual(child_env["ENABLE_DMM"], "false")
        self.assertEqual(child_env["TMDB_API_KEY"], "fresh-saved-tmdb")
        self.assertEqual(child_env["STREAMING_MODE"], "usenet")

    def test_repush_config_redacts_secrets_in_failure_output(self):
        result = MagicMock()
        result.returncode = 1
        result.stdout = (
            "Traceback (most recent call last):\n"
            "RuntimeError: failed with key super-secret-tmdb-999 at /stremio/u1/enc-secret-token/manifest.json\n"
        )
        with patch.object(portal, "read_saved_env", return_value={"TMDB_API_KEY": "super-secret-tmdb-999"}), \
                patch.object(portal.subprocess, "run", return_value=result):
            status, body, _ = self.request("/api/repush-config", "POST", {}, auth=True,
                                           headers={"Content-Type": "application/json"})
        self.assertEqual(status, 500)
        error = json.loads(body)["error"]
        self.assertNotIn("super-secret-tmdb-999", error)
        self.assertNotIn("enc-secret-token", error)
        self.assertIn("[REDACTED]", error)

    def test_diagnostics_surfaces_setup_warnings(self):
        setup = {"status": "complete", "step": "Done",
                 "logs": ["Warning: SubSense could not start. Setup can continue without SubSense.",
                          "ordinary log line"]}
        with patch.object(portal, "probe_integration", return_value={
            "name": "Prowlarr", "group": "Indexers", "reachable": True,
        }), patch.object(portal, "read_saved_env", return_value={
            "BASE_URL": "https://example.test",
            "TMDB_API_KEY": "tmdb-secret",
        }), patch.object(portal, "setup_snapshot", return_value=setup):
            status, body, _ = self.request("/api/diagnostics", auth=True)
            report = portal.generate_diagnostics_report()
        self.assertEqual(status, 200)
        payload = json.loads(body.decode())
        self.assertEqual(payload["warnings"], [setup["logs"][0]])
        self.assertIn("4. SETUP WARNINGS", report)
        self.assertIn("SubSense could not start", report)

    def test_save_env_replaces_commented_key_in_place(self):
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        try:
            env_path.write_text("#TMDB_API_KEY=old-key\nBASE_URL=http://example.test\n",
                                encoding="utf-8")
            status, _, _ = self.request("/api/save-env", "POST", {"TMDB_API_KEY": "new-key"},
                                        auth=True)
            self.assertEqual(status, 200)
            saved = env_path.read_text(encoding="utf-8")
            self.assertIn("TMDB_API_KEY=new-key", saved)
            self.assertNotIn("#TMDB_API_KEY", saved)
            self.assertIn("BASE_URL=http://example.test", saved)
        finally:
            env_path.write_text(original, encoding="utf-8")

    def test_status_strips_quotes_from_saved_values(self):
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        try:
            env_path.write_text('TZ="America/Chicago"\nBASE_URL=http://example.test\n',
                                encoding="utf-8")
            with patch.object(portal.subprocess, "run", side_effect=OSError()), \
                    patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
                status, body, _ = self.request("/api/status", auth=True)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["env"]["TZ"], "America/Chicago")
        finally:
            env_path.write_text(original, encoding="utf-8")

    def test_status_reports_aiostreams_version(self):
        # The /api/status <-> version wiring is tested with the version
        # function stubbed. Probing the real function here flaked in CI
        # (2 failures in 4 runs, '' instead of '2.39.0') while passing
        # locally every time: the probe runs through the server thread
        # against the module-level 60s cache behind a process-wide
        # urlopen mock. The probe itself is covered by the
        # test_aiostreams_version_* tests below, which call it directly.
        self._reset_version_cache()
        mock_resp = self._status_response(
            b'{"success": true, "data": {"version": "2.39.0", "channel": "stable", "tag": "latest"}}')
        with patch.object(portal.subprocess, "run", side_effect=OSError()), \
                patch.object(portal.urllib.request, "urlopen", return_value=mock_resp), \
                patch.object(portal, "get_aiostreams_version", return_value="2.39.0"), \
                patch.object(portal, "get_aiostreams_latest_version", return_value="2.40.0"):
            status, body, _ = self.request("/api/status", auth=True)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data.get("aiostreams_version"), "2.39.0")
            self.assertEqual(data.get("env", {}).get("AIOSTREAMS_VERSION"), "2.39.0")
            status, body, _ = self.request("/api/env", auth=True)
        self.assertEqual(status, 200)
        env_data = json.loads(body)
        self.assertEqual(env_data.get("AIOSTREAMS_VERSION"), "2.39.0")
        self.assertEqual(env_data.get("AIOSTREAMS_LATEST_VERSION"), "2.40.0")
        self.assertTrue(env_data.get("AIOSTREAMS_UPDATE_AVAILABLE"))

    def test_status_version_empty_when_aiostreams_is_unreachable(self):
        self._reset_version_cache()
        with patch.object(portal.subprocess, "run", side_effect=OSError()), \
                patch.object(portal, "get_aiostreams_version", return_value=""):
            status, body, _ = self.request("/api/status", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data.get("aiostreams_version"), "")
        self.assertEqual(data.get("env", {}).get("AIOSTREAMS_VERSION"), "")

    def test_status_version_empty_when_response_has_no_version(self):
        self._reset_version_cache()
        with patch.object(portal.subprocess, "run", side_effect=OSError()), \
                patch.object(portal, "get_aiostreams_version", return_value=""):
            status, body, _ = self.request("/api/status", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body).get("aiostreams_version"), "")

    def test_aiostreams_version_reads_data_version_and_caches(self):
        self._reset_version_cache()
        mock_resp = self._status_response(
            b'{"success": true, "data": {"version": "2.39.0", "channel": "stable", "tag": "latest"}}')
        with patch.object(portal.urllib.request, "urlopen", return_value=mock_resp) as open_mock:
            self.assertEqual(portal.get_aiostreams_version(), "2.39.0")
            # Cached: the probe runs once per max_age window.
            self.assertEqual(portal.get_aiostreams_version(), "2.39.0")
            self.assertEqual(open_mock.call_count, 1)

    def test_aiostreams_version_falls_back_to_top_level_version(self):
        self._reset_version_cache()
        mock_resp = self._status_response(b'{"success": true, "version": "2.38.1"}')
        with patch.object(portal.urllib.request, "urlopen", return_value=mock_resp):
            self.assertEqual(portal.get_aiostreams_version(), "2.38.1")

    def test_aiostreams_version_empty_when_unreachable(self):
        self._reset_version_cache()
        with patch.object(portal.urllib.request, "urlopen", side_effect=OSError()):
            self.assertEqual(portal.get_aiostreams_version(), "")

    def test_aiostreams_version_empty_when_response_has_no_version(self):
        self._reset_version_cache()
        mock_resp = self._status_response(b'{"success": true, "data": {}}')
        with patch.object(portal.urllib.request, "urlopen", return_value=mock_resp):
            self.assertEqual(portal.get_aiostreams_version(), "")

    def test_aiostreams_version_reprobes_after_cache_expiry(self):
        self._reset_version_cache()
        mock_resp = self._status_response(
            b'{"success": true, "data": {"version": "2.39.0"}}')
        with patch.object(portal.urllib.request, "urlopen", return_value=mock_resp) as open_mock:
            self.assertEqual(portal.get_aiostreams_version(), "2.39.0")
            portal._AIOSTREAMS_VERSION_CACHE.update(timestamp=float("-inf"))
            self.assertEqual(portal.get_aiostreams_version(), "2.39.0")
            self.assertEqual(open_mock.call_count, 2)

    def test_aiostreams_latest_version_parses_tag_and_caches(self):
        self._reset_version_cache()
        mock_resp = self._status_response(b'{"tag_name": "v2.40.0"}')
        with patch.object(portal.urllib.request, "urlopen", return_value=mock_resp) as open_mock:
            self.assertEqual(portal.get_aiostreams_latest_version(), "2.40.0")
            self.assertEqual(portal.get_aiostreams_latest_version(), "2.40.0")
            self.assertEqual(open_mock.call_count, 1)
        self.assertGreater(portal._version_tuple("2.40.0"), portal._version_tuple("v2.39.0"))
        self.assertEqual(portal._version_tuple("2.40.0"), portal._version_tuple("v2.40.0"))
        self.assertFalse(portal._version_tuple("2.40.0") > portal._version_tuple("2.40.0"))

    def test_watch_and_manifest_ignore_untrusted_forwarded_host_and_validate_host(self):
        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "true", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "http://localhost:3000", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=("u1", "enc1")):
            status, _, headers = self.request(
                "/watch/", auth=True,
                headers={"Host": "192.168.1.50:8088", "X-Forwarded-Host": "evil.attacker.example"},
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://192.168.1.50:3001/jellyfin/u1/enc1/web/")

            status, _, headers = self.request(
                "/watch/", auth=True,
                headers={"Host": "evil.example/redirect@bad"},
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://localhost:3001/jellyfin/u1/enc1/web/")

            status, _, headers = self.request(
                "/manifest.json",
                headers={"Host": "192.168.1.50:8088", "X-Forwarded-Host": "evil.attacker.example"},
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://192.168.1.50:3001/stremio/u/local/manifest.json")

    def test_html_routes_require_auth_across_non_canonical_paths(self):
        for bad_path in (
            "/index.html",
            "/dashboard.html",
            "/./index.html",
            "//index.html",
            "/assets/../dashboard.html",
            "/%2e/index.html",
            "/./",
            "/./watch/",
        ):
            with self.subTest(path=bad_path):
                self.assertEqual(self.request(bad_path, auth=False)[0], 401)
        self.assertEqual(self.request("/index.html", "HEAD", auth=False)[0], 401)
        for ok_path in ("/./index.html", "//index.html", "/assets/../dashboard.html"):
            with self.subTest(ok_path=ok_path):
                self.assertEqual(self.request(ok_path, auth=True)[0], 200)

    def test_save_env_allowlist_and_process_env_protection(self):
        for forbidden_key in (
            "PORTAL_AUTH_REQUIRED", "AIOSTREAMS_URL", "AIOMETADATA_URL",
            "PROWLARR_URL", "DOCKER_HOST", "PYTHONSTARTUP", "PYTHONPATH",
            "LD_PRELOAD", "COMPOSE_CONTROL_SOCKET", "ARBITRARY_KEY",
        ):
            with self.subTest(key=forbidden_key):
                status, _, _ = self.request("/api/save-env", "POST", {forbidden_key: "evil"}, auth=True)
                self.assertEqual(status, 400)

        before_env = dict(os.environ)
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        try:
            portal.save_env_updates({
                "PORTAL_AUTH_REQUIRED": "false",
                "AIOSTREAMS_URL": "http://evil:9999",
                "PYTHONPATH": "/tmp/evil",
                "LD_PRELOAD": "/tmp/evil.so",
                "DOCKER_HOST": "tcp://evil:2375",
                "COMPOSE_CONTROL_SOCKET": "/tmp/evil.sock",
            })
            self.assertEqual(os.environ.get("PORTAL_AUTH_REQUIRED"), before_env.get("PORTAL_AUTH_REQUIRED"))
            self.assertEqual(os.environ.get("AIOSTREAMS_URL"), before_env.get("AIOSTREAMS_URL"))
            self.assertEqual(os.environ.get("PYTHONPATH"), before_env.get("PYTHONPATH"))
            self.assertEqual(os.environ.get("LD_PRELOAD"), before_env.get("LD_PRELOAD"))
            self.assertEqual(os.environ.get("DOCKER_HOST"), before_env.get("DOCKER_HOST"))
            self.assertEqual(os.environ.get("COMPOSE_CONTROL_SOCKET"), before_env.get("COMPOSE_CONTROL_SOCKET"))

            # When an active key exists, comment lines mentioning it are preserved and active line is updated.
            env_path.write_text("#TMDB_API_KEY=comment-old\nTMDB_API_KEY=active-old\n", encoding="utf-8")
            portal.save_env_updates({"TMDB_API_KEY": "active-new"})
            saved = env_path.read_text(encoding="utf-8")
            self.assertIn("#TMDB_API_KEY=comment-old", saved)
            self.assertIn("TMDB_API_KEY=active-new", saved)
            self.assertNotIn("TMDB_API_KEY=active-old", saved)
        finally:
            env_path.write_text(original, encoding="utf-8")
            os.environ.clear()
            os.environ.update(before_env)
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")

    def test_config_import_hardening_quotes_templates_urls_and_usenet(self):
        bad_payloads = [
            {"AIOMETADATA_TEMPLATE": "../evil.json"},
            {"AIOMETADATA_TEMPLATE": ".hidden.json"},
            {"TORRENTIO_URL": "ftp://bad.example"},
            {"TORRENTIO_URL": "https://user:pass@torrentio.strem.fun"},
            {"DISCORD_WEBHOOK_URL": "https://evil.example/api/webhooks/1/abc"},
            {"AIOMETADATA_HOST": "ftp://bad.example"},
            {"TMDB_API_KEY": "bad'quote"},
            {"TMDB_API_KEY": 'bad"quote'},
            {"TMDB_API_KEY": "bad\x00null"},
            {"USENET_PORT": "99999"},
            {"NZB_INDEXER_URL": "http://169.254.169.254/api"},
        ]
        for bad in bad_payloads:
            with self.subTest(bad=bad):
                status, _, _ = self.request(
                    "/api/config-import", "POST",
                    {"format": "aio-local-config-v1", "values": bad},
                    auth=True,
                )
                self.assertEqual(status, 400)

        before_env = dict(os.environ)
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        try:
            # Enabling Usenet without a saved password must fail form_updates() validation
            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {
                    "USENET_ENABLED": "true",
                    "USENET_HOST": "news.example.com",
                    "USENET_USER": "usenet-user",
                }},
                auth=True,
            )
            self.assertEqual(status, 400)

            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {
                    "AIOMETADATA_TEMPLATE": "tamtaro-aiometadata-with-anime.json",
                    "TORRENTIO_URL": "https://torrentio.strem.fun",
                    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123456/abcdef_token",
                    "AIOMETADATA_HOST": "https://aiometa.example.com",
                    "USENET_ENABLED": "false",
                    "USENET_HOST": "news.example.com",
                    "USENET_PORT": "563",
                    "USENET_USER": "usenet-user",
                    "NZB_INDEXER_URL": "https://api.althub.co.za",
                    "NZB_INDEXER_API_KEY": "nzb-key-123",
                }},
                auth=True,
            )
            self.assertEqual(status, 200)
            saved = portal.read_saved_env()
            self.assertTrue(saved.get("USENET_USER_B64"))
        finally:
            env_path.write_text(original, encoding="utf-8")
            os.environ.clear()
            os.environ.update(before_env)
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")

    def test_origin_validation_ipv6_scheme_port_and_fallbacks(self):
        # Different IPv6 hosts on :80 must NOT match
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "http://[::1]:80", "Host": "[2001:db8::1]:80"},
        )
        self.assertEqual(status, 403)

        # Matching IPv6 host with standard port normalization
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "https://[::1]", "Host": "[::1]:443"},
        )
        self.assertEqual(status, 200)

        # Scheme/port mismatch rejected
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Origin": "http://portal.example.com", "Host": "portal.example.com:443"},
        )
        self.assertEqual(status, 403)

        # Missing Origin rejects cross-site / same-site Sec-Fetch-Site or foreign Referer
        for headers in (
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Referer": "https://attacker.example/form"},
        ):
            with self.subTest(headers=headers):
                status, _, _ = self.request("/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True, headers=headers)
                self.assertEqual(status, 403)

        # Same-origin Sec-Fetch-Site + matching Referer allowed
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={
                "Host": "127.0.0.1:8088",
                "Sec-Fetch-Site": "same-origin",
                "Referer": "http://127.0.0.1:8088/",
            },
        )
        self.assertEqual(status, 200)

    def test_proxy_strips_auth_scopes_cookies_and_rejects_negative_content_length(self):
        captured = []
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.headers = Message()
        mock_resp.headers["Content-Type"] = "text/plain"
        mock_resp.headers["Set-Cookie"] = "sid=abc123; Path=/; Domain=internal.local; HttpOnly"
        mock_resp.read.return_value = b"ok"
        mock_resp.__enter__.return_value = mock_resp

        def capture(req, *args, **kwargs):
            captured.append(req)
            return mock_resp

        with patch.object(portal._PROXY_OPENER, "open", side_effect=capture):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
            try:
                conn.request("GET", "/service-proxy/prowlarr/ping", headers={
                    "Authorization": "Basic " + base64.b64encode(b"admin:test-password").decode(),
                })
                resp = conn.getresponse()
                status = resp.status
                resp.read()
                set_cookies = resp.headers.get_all("Set-Cookie") or []
            finally:
                conn.close()
        self.assertEqual(status, 200)
        self.assertTrue(captured)
        forwarded_lower = {k.lower() for k in captured[0].headers}
        self.assertNotIn("authorization", forwarded_lower)
        upstream_cookie = next((c for c in set_cookies if c.startswith("sid=")), "")
        self.assertIn("Path=/service-proxy/prowlarr/", upstream_cookie)
        self.assertNotIn("Domain=internal.local", upstream_cookie)

        # Negative Content-Length rejected cleanly
        status, _, _ = self.request(
            "/service-proxy/prowlarr/api", "POST", b"", auth=True,
            headers={"Content-Length": "-5"},
        )
        self.assertEqual(status, 400)

    def test_setup_status_and_diagnostics_redact_snapshot_logs(self):
        fake_snap = {
            "status": "complete",
            "step": "Done",
            "logs": ["Warning: failed with secret-tmdb-value and /stremio/u1/enc-pw-999/manifest.json"],
            "exit_code": 0,
        }
        with patch.object(portal, "setup_snapshot", return_value=fake_snap), \
             patch.object(portal, "read_saved_env", return_value={"TMDB_API_KEY": "secret-tmdb-value"}), \
             patch.object(portal, "probe_integration", return_value={"name": "Prowlarr", "group": "Indexers", "reachable": True}):
            status, body, _ = self.request("/api/setup-status", auth=True)
            self.assertEqual(status, 200)
            self.assertNotIn(b"secret-tmdb-value", body)
            self.assertNotIn(b"enc-pw-999", body)
            self.assertIn(b"[REDACTED]", body)

            status, body, _ = self.request("/api/diagnostics", auth=True)
            self.assertEqual(status, 200)
            self.assertNotIn(b"secret-tmdb-value", body)
            self.assertNotIn(b"enc-pw-999", body)
            self.assertIn(b"[REDACTED]", body)

    def test_resolve_mal_id_closes_sqlite_and_bounds_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_dir = Path(tmp) / "data" / "postersplus"
            db_dir.mkdir(parents=True)
            db_file = db_dir / "anime_ids.db"
            db_file.write_bytes(b"")
            mock_conn = MagicMock()
            mock_cur = mock_conn.cursor.return_value
            mock_cur.fetchone.return_value = (12345,)
            portal.ANIME_ID_MAP_CACHE.clear()
            with patch.object(portal, "WEB_ROOT", tmp), \
                 patch.object(portal.sqlite3, "connect", return_value=mock_conn):
                self.assertEqual(portal.resolve_mal_id("kitsu:999", 1), 12345)
            mock_conn.close.assert_called_once()

        portal.ANISKIP_CACHE.clear()
        with patch.object(portal, "MAX_ANISKIP_CACHE_SIZE", 2):
            for idx in range(3):
                portal._cache_set(portal.ANISKIP_CACHE, ("m", idx), (1.0, {"found": False}))
            self.assertEqual(len(portal.ANISKIP_CACHE), 2)
            self.assertNotIn(("m", 0), portal.ANISKIP_CACHE)
        portal.ANISKIP_CACHE.clear()

    def test_logs_endpoint_allows_uppercase_and_dot_compose_projects(self):
        # Project-name validation lives in the controller; the portal
        # forwards the request and trusts its scoped response.
        with patch.dict(os.environ, {"COMPOSE_CONTROL_SOCKET": "/tmp/fixture-control.sock"}), \
             patch.object(portal, "control_request", return_value=(200, {"container": "bttrsubs", "logs": "healthy log output"})) as request:
            status, body, _ = self.request("/api/logs?container=bttrsubs", auth=True)
            request.assert_called_once_with("GET", "/logs?container=bttrsubs&tail=60")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["logs"], "healthy log output")

    def test_health_stream_emits_telemetry_event_without_wildcard_cors(self):
        sample = {
            "timestamp": "2026-12-08T00:00:00Z",
            "resources": {"container_count": 2},
            "watchdog": {"healthy_count": 2, "total_services": 2, "overall": "healthy"},
            "zilean": {"healthy": True},
        }
        with patch.object(portal, "get_cached_watchdog_telemetry", return_value=sample), \
             patch.object(portal.time, "sleep", side_effect=OSError("stop stream")):
            status, body, headers = self.request("/api/health-stream", auth=True)
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        text = body.decode("utf-8")
        self.assertIn("event: telemetry\n", text)
        self.assertIn("data: ", text)
        self.assertIn('"watchdog"', text)

    def test_reachability_rejects_dns_resolved_link_local(self):
        real_getaddrinfo = portal.socket.getaddrinfo

        def fake_getaddrinfo(host, *args, **kwargs):
            if host == "rebind.attacker.example":
                return [(portal.socket.AF_INET, portal.socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))]
            return real_getaddrinfo(host, *args, **kwargs)

        with patch.object(portal.socket, "getaddrinfo", side_effect=fake_getaddrinfo):
            status, _, _ = self.request("/api/reachability", "POST", {"origin_url": "http://rebind.attacker.example:3001"}, auth=True)
        self.assertEqual(status, 400)

    def test_setup_exit_code_2_sets_partial_status_and_allows_playback_readiness(self):
        proc = MagicMock()
        proc.poll.return_value = 2
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(portal, "WEB_ROOT", tmp), \
             patch.dict(portal.os.environ, {"COMPOSE_CONTROL_SOCKET": "", "AIO_STARTUP_ONLY": ""}), \
             patch.object(portal.subprocess, "Popen", return_value=proc):
            started = portal.launch_setup()
            self.assertTrue(started)
            deadline = portal.time.monotonic() + 5
            while portal.time.monotonic() < deadline:
                snap = portal.setup_snapshot()
                if snap["status"] != "running":
                    break
                portal.time.sleep(0.05)
        self.assertEqual(snap["status"], "partial")
        self.assertEqual(snap["exit_code"], 2)

        with patch.object(portal, "setup_snapshot", return_value={"status": "partial", "logs": []}), \
             patch.object(portal, "probe_integration", return_value={"name": "AIOStreams", "reachable": True, "enabled": True}), \
             patch("urllib.request.urlopen") as urlopen:
            resp = MagicMock()
            resp.read.return_value = json.dumps({"id": "aio", "resources": ["stream"]}).encode()
            resp.__enter__.return_value = resp
            urlopen.return_value = resp
            readiness = portal.playback_readiness()
        self.assertTrue(readiness["ready"])

    def test_trusted_proxy_requires_loopback_or_allowlist(self):
        class FakeHandler:
            _is_trusted_proxy = portal.AppliancePortalHandler._is_trusted_proxy

        h = FakeHandler()
        h.client_address = ("127.0.0.1", 12345)
        self.assertTrue(h._is_trusted_proxy())
        h.client_address = ("10.0.0.5", 12345)
        with patch.dict(os.environ, {"PORTAL_TRUSTED_PROXIES": ""}):
            self.assertFalse(h._is_trusted_proxy())
        with patch.dict(os.environ, {"PORTAL_TRUSTED_PROXIES": "10.0.0.0/24, 172.18.0.5"}):
            self.assertTrue(h._is_trusted_proxy())
            h.client_address = ("172.18.0.5", 12345)
            self.assertTrue(h._is_trusted_proxy())
            h.client_address = ("192.168.1.50", 12345)
            self.assertFalse(h._is_trusted_proxy())

    def test_validate_resolved_origin_ip_unwraps_ipv4_mapped(self):
        with self.assertRaises(ValueError):
            portal._validate_resolved_origin_ip("::ffff:169.254.169.254")
        with patch.object(portal.socket, "getaddrinfo", return_value=[(portal.socket.AF_INET6, portal.socket.SOCK_STREAM, 6, "", ("::ffff:169.254.169.254", 0, 0, 0))]):
            with self.assertRaises(ValueError):
                portal._validate_resolved_origin_ip("mapped-meta.example")

    def test_redact_log_text_masks_usenet_user_manifest_url_and_query_params(self):
        with patch.object(portal, "read_saved_env", return_value={
            "USENET_USER": "usenet-secret-user",
            "STREMIO_MANIFEST_URL": "https://aio.example/stremio/uuid123/pw456/manifest.json",
        }):
            redacted = portal.redact_log_text(
                "user=usenet-secret-user url=https://aio.example/stremio/uuid123/pw456/manifest.json "
                "https://indexer.example/api?apikey=abc123&secret=topsec&auth=tok99&key=k888"
            )
        self.assertNotIn("usenet-secret-user", redacted)
        self.assertNotIn("uuid123", redacted)
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("topsec", redacted)
        self.assertNotIn("tok99", redacted)
        self.assertNotIn("k888", redacted)

    def test_save_env_updates_rejects_shell_chars_and_allows_password_when_idle(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text("ADDON_PASSWORD=old-pass\nAIO_PASSWORD_PREVIOUS=initial-pass\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_path)), \
                 patch.dict(os.environ, {}), \
                 patch.dict(portal.SETUP_JOB, {"status": "idle"}):
                with self.assertRaises(ValueError):
                    portal.save_env_updates({"BASE_URL": "http://localhost:3001/$HOME"})
                portal.save_env_updates({"ADDON_PASSWORD": "new-pass-123"})
                self.assertEqual(portal.read_saved_env()["ADDON_PASSWORD"], "new-pass-123")
                with patch.dict(portal.SETUP_JOB, {"status": "running"}):
                    with self.assertRaises(ValueError):
                        portal.save_env_updates({"ADDON_PASSWORD": "another-pass-456"})

    def test_profile_recommendation_and_diagnostics_include_replicas(self):
        status, body, _ = self.request("/api/profile-recommendation", auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIn("recommendedAnimeReplicas", data)
        self.assertIn(data["recommendedAnimeReplicas"], ("0", "1"))
        with patch.object(portal, "diagnostics_snapshot", return_value={"checks": [], "configuredKeys": [], "integrations": [], "warnings": []}), \
             patch.object(portal, "read_saved_env", return_value={"AIO_ANIME_REPLICAS": "1", "AIO_TUNNEL_REPLICAS": "0"}):
            report = portal.generate_diagnostics_report()
        self.assertIn("AIO_ANIME_REPLICAS: 1", report)
        self.assertIn("AIO_TUNNEL_REPLICAS: 0", report)

    def test_malformed_people_short_route_returns_404(self):
        for bad_path in ("/u/", "/u/INVALID_UPPER", "/u/bad!alias"):
            status, _, _ = self.request(bad_path, auth=True)
            self.assertEqual(status, 404, f"Expected 404 for {bad_path}")

    def test_post_proxy_route_requires_authorization(self):
        for path in ("/service-proxy/prowlarr/", "/u/alice/web/", "/stremio/u/local/configure"):
            status, _, _ = self.request(path, "POST", {}, auth=False)
            self.assertEqual(status, 401, f"Expected 401 for unauthenticated POST {path}")

    def test_engine_session_cache_keyed_by_base_and_password(self):
        class _FakeResp:
            def __init__(self, cookie_val):
                self._cookie_val = cookie_val
                self.headers = self

            def get_all(self, name):
                return [f"aiostreams.session={self._cookie_val}; Path=/"] if name == "Set-Cookie" else []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        calls = []

        def fake_urlopen(req, timeout=5):
            body = json.loads(req.data.decode("utf-8"))
            calls.append((req.full_url, body["password"]))
            return _FakeResp(f"cookie-{body['password']}")

        with patch.dict(portal._ENGINE_SESSION_CACHE, {}, clear=True), \
             patch.object(portal.urllib.request, "urlopen", side_effect=fake_urlopen):
            c1 = portal._aiostreams_admin_cookie("http://aio:3000", "pass1")
            c1_cached = portal._aiostreams_admin_cookie("http://aio:3000", "pass1")
            c2 = portal._aiostreams_admin_cookie("http://aio:3000", "pass2")

        self.assertEqual(c1, "aiostreams.session=cookie-pass1")
        self.assertEqual(c1_cached, "aiostreams.session=cookie-pass1")
        self.assertEqual(c2, "aiostreams.session=cookie-pass2")
        self.assertEqual(len(calls), 2)
        self.assertNotIn(("http://aio:3000", "pass1"), portal._ENGINE_SESSION_CACHE)

    def test_player_preferences_aiostreams_config_merge_and_errors(self):
        put_payloads = []

        class _FakeHTTPResp:
            def __init__(self, payload):
                self._payload = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=10):
            if req.get_method() == "GET":
                return _FakeHTTPResp({
                    "success": True,
                    "data": {
                        "userData": {
                            "addonName": "CustomAIO",
                            "presets": [{"instanceId": "keep-me"}],
                            "preferredLanguages": ["English"],
                        }
                    },
                })
            put_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeHTTPResp({"success": True, "data": {}})

        with patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=("11111111-1111-1111-1111-111111111111", None)), \
             patch.object(portal, "read_saved_env", return_value={"ADDON_PASSWORD": "test-password"}):
            with patch.object(portal.urllib.request, "urlopen", side_effect=fake_urlopen):
                status, body, _ = self.request(
                    "/api/player-preferences",
                    "POST",
                    {
                        "audio_language": "jpn",
                        "subtitle_language": "fre",
                        "subtitle_mode": "sdh",
                        "font_scale": 120,
                    },
                    auth=True,
                    headers={"Content-Type": "application/json"},
                )
            self.assertEqual(status, 200)
            res = json.loads(body.decode("utf-8"))
            self.assertTrue(res.get("success"))
            self.assertTrue(res.get("synced"))
            self.assertEqual(len(put_payloads), 1)
            merged_cfg = put_payloads[0]["config"]
            self.assertEqual(merged_cfg["addonName"], "CustomAIO")
            self.assertEqual(merged_cfg["presets"], [{"instanceId": "keep-me"}])
            self.assertEqual(merged_cfg["preferredLanguages"], ["Japanese"])
            # AIOStreams has no subtitle-language field (stripped on PUT):
            # subtitle prefs stay portal-local and must not be sent.
            self.assertNotIn("preferredSubtitleLanguages", merged_cfg)
            self.assertEqual(merged_cfg["accessKey"], "test-password")
            self.assertEqual(res["sync_detail"]["audioLanguage"], "merged")
            self.assertEqual(res["sync_detail"]["subtitleLanguage"], "portal-local")

            # 401 from AIOStreams maps to 409 conflict without losing local prefs
            auth_err = portal.urllib.error.HTTPError(
                "http://aiostreams:3000/api/v1/user?raw=true", 401, "Unauthorized", {}, None
            )
            with patch.object(portal.urllib.request, "urlopen", side_effect=auth_err):
                status, body, _ = self.request(
                    "/api/player-preferences",
                    "POST",
                    {"audio_language": "ger", "subtitle_language": "spa", "subtitle_mode": "always", "font_scale": 100},
                    auth=True,
                    headers={"Content-Type": "application/json"},
                )
            self.assertEqual(status, 409)
            err_res = json.loads(body.decode("utf-8"))
            self.assertFalse(err_res.get("success"))
            self.assertEqual(err_res["preferences"]["audioLanguage"], "ger")

            # Unreachable AIOStreams maps to 503
            with patch.object(portal.urllib.request, "urlopen", side_effect=portal.urllib.error.URLError("down")):
                status, body, _ = self.request(
                    "/api/player-preferences",
                    "POST",
                    {"audio_language": "eng", "subtitle_language": "eng", "subtitle_mode": "forced", "font_scale": 100},
                    auth=True,
                    headers={"Content-Type": "application/json"},
                )
            self.assertEqual(status, 503)

    def test_nzb_round_trip_preserves_embedded_apikey_and_rejects_bad_urls(self):
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        try:
            stored = "https://indexer.example/api?t=caps&apikey=keep-me-secret"
            env_path.write_text(f"NZB_INDEXER_URL={stored}\n", encoding="utf-8")
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")
            status, body, _ = self.request("/api/env", auth=True)
            self.assertEqual(status, 200)
            env_payload = json.loads(body.decode("utf-8"))
            self.assertEqual(env_payload["NZB_INDEXER_URL"], "https://indexer.example/api?t=caps")
            self.assertTrue(env_payload["NZB_INDEXER_URL_SAVED"])

            # Saving the masked URL back must preserve the stored URL with embedded apikey
            with patch.object(portal, "_validate_resolved_origin_ip"):
                status, body, _ = self.request(
                    "/api/save-env", "POST",
                    {"NZB_INDEXER_URL": env_payload["NZB_INDEXER_URL"]},
                    auth=True,
                )
            self.assertEqual(status, 200, body)
            self.assertEqual(portal.read_saved_env()["NZB_INDEXER_URL"], stored)

            # require_http_nzb=True rejects non-HTTP(S) and credentialed URLs
            for bad_nzb in ("ftp://indexer.example/api", "https://user:pass@indexer.example/api"):
                status, _, _ = self.request("/api/save-env", "POST", {"NZB_INDEXER_URL": bad_nzb}, auth=True)
                self.assertEqual(status, 400)

            # JIKAN_API_BASE rejects username/password
            status, _, _ = self.request(
                "/api/save-env", "POST",
                {"JIKAN_API_BASE": "https://user:pass@api.tenrai.org/v4"},
                auth=True,
            )
            self.assertEqual(status, 400)
        finally:
            env_path.write_text(original, encoding="utf-8")
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")

    def test_config_import_accepts_tuning_keys_and_anilist_token(self):
        env_path = Path(portal.ENV_PATH)
        original = env_path.read_text(encoding="utf-8")
        before_env = dict(os.environ)
        try:
            values = {
                "JELLYFIN_PIN_SIGN_IN": "false",
                "MEDIA_INFO_PROBE": "true",
                "MEDIA_INFO_PROBE_ON": "stremio,library",
                "BTTRSUBS_PUBLIC_URL": "https://subs.example.com",
                "CACHE_WARMUP_ON_STARTUP": "true",
                "STREAM_CACHE_TTL": "3600",
                "PIPELINE_CACHE_TTL": "900",
                "PICTORIUM_QUALITY_SOURCE": "tmdb",
                "LUMIERE_SUGGEST_ENABLED": "true",
                "PROWLARR_EXTRA_INDEXERS": "yts,eztv",
                "FLARESOLVERR_LOG_LEVEL": "info",
                "JIKAN_API_BASE": "https://api.tenrai.org/v4",
                "ANILIST_TOKEN": "anilist-fixture-token",
            }
            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": values},
                auth=True,
            )
            self.assertEqual(status, 200)
            saved = portal.read_saved_env()
            for k, v in values.items():
                self.assertEqual(saved.get(k), v)
        finally:
            env_path.write_text(original, encoding="utf-8")
            os.environ.clear()
            os.environ.update(before_env)
            portal._ENV_CACHE.update(data={}, mtime=0.0, source="")

    def test_engine_status_dto_strips_sensitive_fields_and_coerces_types(self):
        raw = {
            "program": {
                "running": True,
                "pid": 4242,
                "info": {"version": " 1.4.2 ", "uptimeMs": 90000},
            },
            "engines": {
                "usenet": {
                    "state": "ready",
                    "route": {"via": "direct", "live": True, "host": "10.0.0.5", "bind": "0.0.0.0:1080"},
                    "error": "/var/lib/secret/path failed",
                },
                "torrent": {
                    "state": "   ",
                    "route": {"via": "gluetun", "host": "172.18.0.2"},
                },
            },
            "library": {
                "usenet": {"total": 12, "importing": True},
                "torrent": {"total": "bad", "importing": 0},
            },
            "disk": {
                "usenet": {"cache": 1024, "nzbs": 512, "rebuilt": False, "secretPath": "/tmp/x"},
                "torrent": "not-a-dict",
            },
        }
        dto = portal._engine_status_dto(raw)
        self.assertTrue(dto["available"])
        self.assertEqual(dto["program"], {"running": True, "version": " 1.4.2 ", "uptimeMs": 90000})
        self.assertNotIn("pid", dto["program"])
        self.assertEqual(dto["engines"]["usenet"], {"state": "ready", "via": "direct"})
        self.assertEqual(dto["engines"]["torrent"], {"state": "off", "via": "gluetun"})
        self.assertEqual(dto["library"]["usenet"], {"total": 12, "importing": None})
        self.assertEqual(dto["library"]["torrent"], {"total": None, "importing": 0})
        self.assertEqual(dto["disk"]["usenet"], {"cache": 1024, "nzbs": 512, "rebuilt": None})
        self.assertIsNone(dto["disk"]["torrent"])
        serialized = json.dumps(dto)
        for forbidden in ("4242", "10.0.0.5", "0.0.0.0", "172.18.0.2", "/var/lib/secret/path", "secretPath"):
            self.assertNotIn(forbidden, serialized)

    def test_api_engine_status_relogins_on_401_and_falls_back_to_unavailable(self):
        with patch.object(portal, "read_saved_env", return_value={"ADDON_PASSWORD": "test-password"}), \
             patch.object(portal, "_aiostreams_admin_cookie", side_effect=["stale-cookie", "fresh-cookie"]) as cookie_mock, \
             patch.object(portal, "_fetch_engine_status", side_effect=[
                 None,
                 {"data": {"program": {"running": True, "info": {"version": "2.0", "uptimeMs": 120000}}}},
             ]) as fetch_mock:
            status, body, _ = self.request("/api/engine-status", "GET", auth=True)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["available"])
        self.assertTrue(payload["program"]["running"])
        self.assertEqual(payload["program"]["version"], "2.0")
        self.assertEqual(fetch_mock.call_count, 2)
        self.assertTrue(cookie_mock.call_args_list[1].kwargs.get("force"))

        # When no cookie is available, endpoint returns available: False
        with patch.object(portal, "read_saved_env", return_value={"ADDON_PASSWORD": "test-password"}), \
             patch.object(portal, "_aiostreams_admin_cookie", return_value=None):
            status, body, _ = self.request("/api/engine-status", "GET", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"available": False})

    def test_auth_client_key_uses_rightmost_untrusted_xff_hop(self):
        handler = portal.AppliancePortalHandler.__new__(portal.AppliancePortalHandler)
        handler.client_address = ("127.0.0.1", 50000)
        handler.headers = {"X-Forwarded-For": "203.0.113.9, 198.51.100.7, 10.0.0.2"}
        with patch.dict(os.environ, {"PORTAL_TRUSTED_PROXIES": "10.0.0.0/8"}):
            self.assertEqual(handler._auth_client_key(), "127.0.0.1:198.51.100.7")

    def test_host_header_and_browser_mutation_csrf_guards(self):
        # Untrusted Host rejected even with matching Origin
        status, _, _ = self.request(
            "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
            headers={"Host": "attacker.example", "Origin": "http://attacker.example"},
        )
        self.assertEqual(status, 403)

        # Configured BASE_URL host is allowed when Origin matches
        with patch.object(portal, "read_saved_env", return_value={"ADDON_PASSWORD": "test-password", "BASE_URL": "https://portal.example.com"}):
            status, _, _ = self.request(
                "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True,
                headers={"Host": "portal.example.com:443", "Origin": "https://portal.example.com"},
            )
            self.assertEqual(status, 200)

        # Browser-like mutations missing Origin/Sec-Fetch-Site/Referer are rejected
        for headers in (
            {"Cookie": "session=abc"},
            {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            {"Sec-Fetch-Mode": "cors"},
        ):
            with self.subTest(headers=headers):
                status, _, _ = self.request(
                    "/api/save-env", "POST", {"STREAMING_MODE": "debrid"}, auth=True, headers=headers
                )
                self.assertEqual(status, 403)

    def test_redact_log_text_masks_live_tv_m3u_and_xmltv_urls(self):
        with patch.object(portal, "read_saved_env", return_value={
            "AIO_LIVE_TV_M3U_URL": "https://iptv.example/playlist.m3u?token=m3u-secret",
            "AIO_LIVE_TV_XMLTV_URL": "https://iptv.example/epg.xml?token=xml-secret",
        }):
            redacted = portal.redact_log_text(
                "Fetching https://iptv.example/playlist.m3u?token=m3u-secret and https://iptv.example/epg.xml?token=xml-secret"
            )
        self.assertNotIn("m3u-secret", redacted)
        self.assertNotIn("xml-secret", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_repush_config_sanitizes_oserror_and_nginx_has_security_headers(self):
        with patch.object(portal, "save_env_updates", side_effect=OSError("/secret/host/path/.env: Permission denied")):
            status, body, _ = self.request(
                "/api/repush-config", "POST", {"STREAMING_MODE": "debrid"}, auth=True
            )
        self.assertEqual(status, 500)
        self.assertNotIn(b"/secret/host/path", body)
        self.assertNotIn(b"Permission denied", body)

        nginx_cfg = portal.proxy_config("nginx", "https://watch.example.test")
        for header in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Strict-Transport-Security"):
            self.assertIn(header, nginx_cfg)

    def test_proxy_forwards_trusted_x_forwarded_proto(self):
        captured = []
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.headers = Message()
        mock_resp.headers["Content-Type"] = "text/plain"
        mock_resp.read.return_value = b"ok"
        mock_resp.__enter__.return_value = mock_resp

        def fake_open(req, timeout=10):
            captured.append(dict(req.header_items()))
            return mock_resp

        with patch.object(portal._PROXY_OPENER, "open", side_effect=fake_open):
            status, _, _ = self.request(
                "/service-proxy/prowlarr/", "GET", auth=True,
                headers={"X-Forwarded-Proto": "https"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(captured[0].get("X-forwarded-proto"), "https")

    def test_cloudflare_helper_sanitizes_exception_details(self):
        import tools.cloudflare_helper as cf
        with patch("urllib.request.urlopen", side_effect=RuntimeError("internal-secret-token-leak")):
            res = cf.fetch_cloudflare_tunnel_token("tok", "0" * 32, "1" * 32)
        self.assertFalse(res["success"])
        self.assertNotIn("internal-secret-token-leak", res["error"])

        with patch.object(cf, "_docker_run", side_effect=RuntimeError("/var/run/docker.sock secret")):
            res = cf.check_cloudflare_containers()
        self.assertFalse(res["available"])
        self.assertNotIn("/var/run/docker.sock", res["error"])

    def test_new_service_options_validation_and_env_exposure(self):
        valid = {
            "PORT_PICTORIUM": "8091",
            "SCRAPER_TIMEOUT_MS": "4500",
            "AIO_ROOT_REDIRECT_TO_PLAYER": "true",
            "LUMIERE_SEARCH_RESULT_LIMIT": "20",
            "LUMIERE_SEARCH_TIMEOUT_MS": "6000",
            "LUMIERE_SEARCH_TTL_SECONDS": "3600",
            "ETL_POLL_INTERVAL": "6h",
            "ETL_REBUILD_WINDOW": "02:00-04:00",
        }
        status, _, _ = self.request("/api/save-env", "POST", valid, auth=True)
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", "GET", auth=True)
        self.assertEqual(status, 200)
        env_data = json.loads(body)
        for k, v in valid.items():
            self.assertEqual(env_data.get(k), v)

        for bad in (
            {"LUMIERE_SEARCH_RESULT_LIMIT": "999"},
            {"ETL_POLL_INTERVAL": "12h; rm -rf /"},
            {"ETL_REBUILD_WINDOW": "25:00-26:00"},
            {"PORT_PICTORIUM": "70000"},
        ):
            with self.subTest(bad=bad):
                status, _, _ = self.request("/api/save-env", "POST", bad, auth=True)
                self.assertEqual(status, 400)

    def test_mem_limit_options_validation_and_env_exposure(self):
        valid = {
            "ZILEAN_MEM_LIMIT": "3072m",
            "FLARESOLVERR_MEM_LIMIT": "2G",
            "AIOMETADATA_MEM_LIMIT": "512M",
            "AIOSTREAMS_MEM_LIMIT": "1g",
            "POSTGRES_MEM_LIMIT": "1024m",
            "PICTORIUM_MEM_LIMIT": "",
        }
        status, _, _ = self.request("/api/save-env", "POST", valid, auth=True)
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", "GET", auth=True)
        self.assertEqual(status, 200)
        env_data = json.loads(body)
        for k, v in valid.items():
            self.assertEqual(env_data.get(k), v)

        for key in valid:
            for bad_val in ("512", "512mb", "-1g", "1.5g", "2g;id"):
                with self.subTest(key=key, bad_val=bad_val):
                    status, _, _ = self.request("/api/save-env", "POST", {key: bad_val}, auth=True)
                    self.assertEqual(status, 400)
                    with self.assertRaises(ValueError):
                        portal.validate_env_field_updates({key: bad_val})

    def test_service_tuning_options_validation_and_env_exposure(self):
        valid = {
            "PROWLARR_MEM_LIMIT": "384m",
            "BTTRSUBS_MEM_LIMIT": "256m",
            "YOMI_MEM_LIMIT": "256m",
            "LUMIERE_MEM_LIMIT": "512m",
            "REDIS_MEM_LIMIT": "256m",
            "ZILEAN_CPU_LIMIT": "1.5",
            "ZILEAN_CPU_SHARES": "512",
            "ZILEAN_USE_LUCENE": "true",
            "BUILTIN_DEFAULT_ZILEAN_TIMEOUT": "6000",
            "LUMIERE_SUGGEST_TIMEOUT_MS": "2000",
            "BACKUP_KEEP_LAST": "14",
            "WATCHDOG_INTERVAL": "90",
        }
        status, _, _ = self.request("/api/save-env", "POST", valid, auth=True)
        self.assertEqual(status, 200)
        status, body, _ = self.request("/api/env", "GET", auth=True)
        self.assertEqual(status, 200)
        env_data = json.loads(body)
        for k, v in valid.items():
            self.assertEqual(env_data.get(k), v)

        bad_cases = (
            {"ZILEAN_CPU_LIMIT": "0.1"},
            {"ZILEAN_CPU_LIMIT": "32"},
            {"ZILEAN_CPU_LIMIT": "nan"},
            {"ZILEAN_CPU_SHARES": "8"},
            {"ZILEAN_CPU_SHARES": "20000"},
            {"ZILEAN_USE_LUCENE": "maybe"},
            {"BUILTIN_DEFAULT_ZILEAN_TIMEOUT": "100"},
            {"LUMIERE_SUGGEST_TIMEOUT_MS": "50"},
            {"BACKUP_KEEP_LAST": "0"},
            {"BACKUP_KEEP_LAST": "101"},
            {"WATCHDOG_INTERVAL": "5"},
            {"WATCHDOG_INTERVAL": "3601"},
            {"PROWLARR_MEM_LIMIT": "384mb"},
        )
        for bad in bad_cases:
            with self.subTest(bad=bad):
                status, _, _ = self.request("/api/save-env", "POST", bad, auth=True)
                self.assertEqual(status, 400)

    def test_error_responses_redact_secrets_and_hide_raw_watchdog_exceptions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("ADDON_PASSWORD=test-password\nDISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/1/super-secret\n", encoding="utf-8")
            with patch.object(portal, "ENV_PATH", str(env_file)), \
                 patch.dict(os.environ, {"ADDON_PASSWORD": "test-password", "PORTAL_AUTH_REQUIRED": "true"}):
                redacted = portal.redact_log_text("bad value https://discord.com/api/webhooks/1/super-secret")
                self.assertNotIn("super-secret", redacted)
                self.assertIn("[REDACTED]", redacted)

        import tools.watchdog as stack_watchdog
        with patch.object(stack_watchdog, "probe_all_services", side_effect=RuntimeError("raw-secret-path /var/private")):
            portal._TELEMETRY_CACHE["data"] = None
            portal._TELEMETRY_CACHE["timestamp"] = 0
            telem = portal.get_cached_watchdog_telemetry(max_age=0)
            self.assertEqual(telem["watchdog"]["error"], "Watchdog telemetry unavailable")
            self.assertNotIn("raw-secret-path", telem["watchdog"]["error"])

    def test_bypassarr_probe_rejects_ssrf_targets_and_allows_public_urls(self):
        import socket
        bad_urls = (
            "http://172.17.0.1:8088/",
            "http://0.0.0.0:8088/",
            "http://[::ffff:127.0.0.1]/",
            "http://shared-postgres:5432/",
            "http://flaresolverr:8191/v1",
            "http://user:pass@example.com/",
            "ftp://example.com/file",
            "https://example.com\r\nX-Injected: 1",
            12345,
        )
        for bad in bad_urls:
            with self.subTest(bad=bad):
                status, body, _ = self.request("/api/bypassarr/probe", "POST", {"url": bad}, auth=True)
                self.assertEqual(status, 400)
                self.assertFalse(json.loads(body.decode("utf-8"))["success"])

        # DNS resolution to private/loopback IP must also be rejected
        real_getaddrinfo = socket.getaddrinfo
        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "rebind.example.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
            if host == "example.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
            return real_getaddrinfo(host, port, *args, **kwargs)

        with patch("socket.getaddrinfo", side_effect=fake_getaddrinfo):
            status, body, _ = self.request("/api/bypassarr/probe", "POST", {"url": "https://rebind.example.com/"}, auth=True)
            self.assertEqual(status, 400)
            self.assertFalse(json.loads(body.decode("utf-8"))["success"])

        # Public IP resolution succeeds through validation and reaches FlareSolverr
        fake_resp = MagicMock()
        fake_resp.read.return_value = json.dumps({"status": "ok", "message": "Challenge solved", "solution": {"status": 200}}).encode("utf-8")
        fake_resp.__enter__ = lambda s: s
        fake_resp.__exit__ = lambda s, *a: False
        with patch("socket.getaddrinfo", side_effect=fake_getaddrinfo), \
             patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
            status, body, _ = self.request("/api/bypassarr/probe", "POST", {"url": "https://example.com/challenge"}, auth=True)
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertEqual(data["httpStatus"], 200)
        mock_open.assert_called_once()

    def test_proxy_204_and_304_omit_content_length_and_body(self):
        for code in (204, 304):
            with self.subTest(code=code):
                mock_resp = MagicMock()
                mock_resp.status = code
                mock_resp.headers = Message()
                mock_resp.headers["Content-Length"] = "12"
                mock_resp.headers["ETag"] = '"abc"'
                mock_resp.read.return_value = b"should-skip!"
                mock_resp.__enter__.return_value = mock_resp
                with patch.object(portal._PROXY_OPENER, "open", return_value=mock_resp):
                    conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
                    try:
                        conn.request("GET", "/service-proxy/prowlarr/ping", headers={
                            "Authorization": "Basic " + base64.b64encode(b"admin:test-password").decode(),
                        })
                        resp = conn.getresponse()
                        body = resp.read()
                        self.assertEqual(resp.status, code)
                        self.assertIsNone(resp.headers.get("Content-Length"))
                        self.assertEqual(body, b"")
                    finally:
                        conn.close()
                mock_resp.read.assert_not_called()

    def test_proxy_skips_rewriting_encoded_html_and_handles_bad_custom_port(self):
        import gzip
        raw_html = b"<html><head></head><body><a href='/ui/app.js'>hi</a></body></html>"
        gz_bytes = gzip.compress(raw_html)
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.headers = Message()
        mock_resp.headers["Content-Type"] = "text/html; charset=utf-8"
        mock_resp.headers["Content-Encoding"] = "gzip"
        mock_resp.read.return_value = gz_bytes
        mock_resp.__enter__.return_value = mock_resp

        with patch.dict(os.environ, {"PORT_PROWLARR": "not-a-port"}), \
             patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal._PROXY_OPENER, "open", return_value=mock_resp):
            status, body, headers = self.request("/service-proxy/prowlarr/", "GET", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertEqual(body, gz_bytes)
        self.assertEqual(gzip.decompress(body), raw_html)

    def test_proxy_streams_oversized_response_without_rewriting(self):
        import io
        large_size = portal._MAX_PROXY_BUFFER_BYTES + 1024
        payload = b"x" * large_size
        stream_resp = io.BytesIO(payload)
        stream_resp.status = 200
        stream_resp.headers = Message()
        stream_resp.headers["Content-Type"] = "application/octet-stream"
        stream_resp.headers["Content-Length"] = str(large_size)
        with patch.object(portal._PROXY_OPENER, "open", return_value=stream_resp):
            status, body, headers = self.request("/service-proxy/prowlarr/big.bin", "GET", auth=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Length"), str(large_size))
        self.assertEqual(len(body), large_size)

    def test_service_proxy_without_trailing_slash_validates_target_and_controls(self):
        status, _, headers = self.request("/service-proxy/unknown-svc", "GET", auth=True)
        self.assertEqual(status, 404)
        self.assertIsNone(headers.get("Location"))

        status, _, headers = self.request("/service-proxy/prowlarr", "GET", auth=True)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "/service-proxy/prowlarr/")

        # Control chars in redirect target rejected with 400
        handler = portal.AppliancePortalHandler.__new__(portal.AppliancePortalHandler)
        handler.send_error = MagicMock()
        handler.send_response = MagicMock()
        handler.handle_proxy_route("/service-proxy/prowlarr", "a=1\r\nX-Injected: 1")
        handler.send_error.assert_called_once_with(400, "Invalid redirect target")
        handler.send_response.assert_not_called()

    def test_get_active_service_from_request_uses_parsed_referer_path(self):
        def check(referer, req_path="/some-subresource.js"):
            handler = portal.AppliancePortalHandler.__new__(portal.AppliancePortalHandler)
            handler.path = req_path
            handler.headers = {"Referer": referer}
            return handler.get_active_service_from_request()

        self.assertEqual(check("http://127.0.0.1:8088/?next=/jellyfin"), (None, False))
        self.assertEqual(check("http://127.0.0.1:8088/foo/u/bar"), (None, False))
        self.assertEqual(check("http://127.0.0.1:8088/dashboard?ref=/service-proxy/prowlarr/"), (None, False))
        self.assertEqual(check("http://127.0.0.1:8088/other/stremio/config"), (None, False))
        self.assertEqual(check("http://127.0.0.1:8088/jellyfin/web/"), ("aiostreams", True))
        self.assertEqual(check("http://127.0.0.1:8088/u/alice/web/"), ("aiostreams", True))
        self.assertEqual(check("http://127.0.0.1:8088/stremio/u/local/configure"), ("aiostreams", False))
        self.assertEqual(check("http://127.0.0.1:8088/service-proxy/prowlarr/settings"), ("prowlarr", False))

    def test_engine_status_skips_cookie_lookup_when_password_empty(self):
        handler = portal.AppliancePortalHandler.__new__(portal.AppliancePortalHandler)
        handler.json_response = MagicMock()
        with patch.object(portal, "read_saved_env", return_value={}), \
             patch.dict(os.environ, {"ADDON_PASSWORD": ""}), \
             patch.object(portal, "_aiostreams_admin_cookie") as cookie_mock:
            handler.handle_api_engine_status()
        handler.json_response.assert_called_once_with({"available": False})
        cookie_mock.assert_not_called()

    def test_lumiere_search_quotes_query_with_safe_empty(self):
        seen_urls = []
        fake_resp = MagicMock()
        fake_resp.status = 200
        fake_resp.read.return_value = json.dumps({"items": []}).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp

        def capture(req, timeout=3):
            seen_urls.append(req.full_url)
            return fake_resp

        with patch("urllib.request.urlopen", side_effect=capture):
            status, _, _ = self.request("/api/lumiere/search?q=a%2Fb%26c%3Dd", "GET", auth=True)
        self.assertEqual(status, 200)
        self.assertTrue(seen_urls)
        self.assertIn("query=a%2Fb%26c%3Dd", seen_urls[0])

    def test_forwarded_proto_list_and_default_internal_base_url_parsing(self):
        self.assertTrue(portal._is_default_internal_base_url("http://localhost:3000"))
        self.assertTrue(portal._is_default_internal_base_url("http://127.0.0.1:3000/"))
        self.assertTrue(portal._is_default_internal_base_url("http://aiostreams:3000"))
        self.assertFalse(portal._is_default_internal_base_url("http://localhost:30000"))
        self.assertFalse(portal._is_default_internal_base_url("https://watch.example.test/?ref=localhost:3000"))

        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "true", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "http://localhost:3000", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=("u1", "enc1")):
            status, _, headers = self.request(
                "/watch/", auth=True,
                headers={"Host": "192.168.1.50:8088", "X-Forwarded-Proto": "https, http"},
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "https://192.168.1.50:3001/jellyfin/u1/enc1/web/")

            status, _, headers = self.request(
                "/manifest.json",
                headers={"Host": "192.168.1.50:8088", "X-Forwarded-Proto": "https, http"},
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "https://192.168.1.50:3001/stremio/u/local/manifest.json")

        with patch.dict(os.environ, {"JELLYFIN_ENABLED": "true", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal, "read_saved_env", return_value={"BASE_URL": "http://localhost:30000", "PORT_AIOSTREAMS": "3001"}), \
             patch.object(portal.AppliancePortalHandler, "_get_jellyfin_credentials", return_value=("u1", "enc1")):
            status, _, headers = self.request("/watch/", auth=True, headers={"Host": "192.168.1.50:8088"})
            self.assertEqual(status, 302)
            self.assertEqual(headers.get("Location"), "http://localhost:30000/jellyfin/u1/enc1/web/")

    def test_save_player_preferences_keeps_cache_unchanged_on_disk_error(self):
        original_cache = portal._PLAYER_PREFS_MEMORY_CACHE
        sentinel = {"audioLanguage": "eng", "audio_language": "eng"}
        try:
            portal._PLAYER_PREFS_MEMORY_CACHE = dict(sentinel)
            with patch("builtins.open", side_effect=OSError("disk full")):
                portal.save_player_preferences({"audioLanguage": "jpn"})
            self.assertEqual(portal._PLAYER_PREFS_MEMORY_CACHE, sentinel)
        finally:
            portal._PLAYER_PREFS_MEMORY_CACHE = original_cache

    def test_config_bundle_raw_excludes_control_token_and_previous_password(self):
        with patch.object(portal, "read_saved_env", return_value={
            "BASE_URL": "https://watch.example.test",
            "AIO_CONTROL_TOKEN": "ctrl-secret",
            "AIO_PASSWORD_PREVIOUS": "old-pw-secret",
            "SECRET_KEY": "sk-secret",
        }):
            status, body, _ = self.request("/api/config-bundle-raw", "POST", {}, auth=True)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertNotIn("AIO_CONTROL_TOKEN", payload["env"])
        self.assertNotIn("AIO_PASSWORD_PREVIOUS", payload["env"])
        self.assertNotIn("SECRET_KEY", payload["env"])
        self.assertEqual(payload["env"]["BASE_URL"], "https://watch.example.test")

    def test_redact_log_text_isolates_credential_errors_env_secrets_and_headers(self):
        def fake_credential(source, key):
            if key == "USENET_USER":
                raise ValueError("bad b64")
            return source.get(key, "")

        with patch.dict(os.environ, {"TMDB_API_KEY": "old-rotated-env-key"}), \
             patch.object(portal, "read_saved_env", return_value={
                 "TMDB_API_KEY": "new-saved-key",
                 "USENET_PASS_B64": "!!!not-base64!!!",
                 "EXTRA_SECRET_B64": "c3VwZXItYjY0LXNlY3JldA==",
                 "AIO_LIVE_TV_M3U_URL": "https://iptv.example/list.m3u?token=m3u-tok",
             }), \
             patch.object(portal, "credential", side_effect=fake_credential):
            text = (
                "old=old-rotated-env-key new=new-saved-key raw=super-b64-secret "
                "url=https://iptv.example/list.m3u?token=m3u-tok "
                "stremio='https://aio.example/stremio/u1/p1?x=1' "
                "jf=(https://aio.example/jellyfin/u2/p2#frag) "
                "qs=https://h.example/a?access_token=at1&passwd=pw1&pwd=pw2&pass=pw3&sig=s1&signature=s2#end "
                "Authorization: Bearer bearer-tok-123\n"
                "Authorization: Basic dXNlcjpwYXNz\n"
                "X-Api-Key: xapi-secret-456\n"
                "Cookie: sid=abc123; theme=dark\n"
            )
            redacted = portal.redact_log_text(text)

        for secret in (
            "old-rotated-env-key", "new-saved-key", "super-b64-secret", "m3u-tok",
            "u1/p1", "u2/p2", "at1", "pw1", "pw2", "pw3", "s1", "s2",
            "bearer-tok-123", "dXNlcjpwYXNz", "xapi-secret-456", "sid=abc123",
        ):
            self.assertNotIn(secret, redacted)
        self.assertIn("?x=1", redacted)
        self.assertIn("#frag)", redacted)
        self.assertIn("#end", redacted)

    def test_portal_reserved_segments_include_health_and_version_paths(self):
        for seg in ("healthz", "ready", "version", "manifest-ready"):
            self.assertIn(seg, portal.PORTAL_RESERVED_SEGMENTS)

    def test_validate_env_field_updates_prowlarr_threshold_zero_and_url_ports(self):
        for bad in (
            {"AIO_PROWLARR_FALLBACK_THRESHOLD": 0},
            {"AIO_PROWLARR_FALLBACK_THRESHOLD": "0"},
            {"AIO_RESULT_LIMIT_GLOBAL": 0},
            {"YOMI_PUBLIC_URL": "ftp://yomi.example"},
            {"YOMI_PUBLIC_URL": "https://user:pass@yomi.example"},
            {"YOMI_PUBLIC_URL": "https://yomi.example:99999"},
            {"AIO_LIVE_TV_M3U_URL": "https://iptv.example:99999/list.m3u"},
            {"JIKAN_API_BASE": "https://jikan.example:99999/v4"},
            {"BTTRSUBS_PUBLIC_URL": "https://bttr.example:99999"},
            {"TORRENTIO_URL": "https://torrentio.example:99999"},
            {"NZB_INDEXER_URL": "https://nzb.example:99999"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                portal.validate_env_field_updates(dict(bad), require_http_nzb=True)

        portal.validate_env_field_updates({
            "AIO_PROWLARR_FALLBACK_THRESHOLD": "3",
            "YOMI_PUBLIC_URL": "https://yomi.example:8443",
        })

    def test_save_env_normalizes_json_booleans_to_lowercase(self):
        with patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal, "save_env_updates") as save:
            status, _, _ = self.request(
                "/api/save-env", "POST",
                {"JELLYFIN_ENABLED": True, "ENABLE_DMM": False},
                auth=True,
            )
        self.assertEqual(status, 200)
        saved = save.call_args.args[0]
        self.assertEqual(saved["JELLYFIN_ENABLED"], "true")
        self.assertEqual(saved["ENABLE_DMM"], "false")

    def test_config_import_normalizes_base_url_and_returns_500_on_oserror(self):
        with patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal, "save_env_updates") as save:
            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {"BASE_URL": "https://Watch.Example.Test/"}},
                auth=True,
            )
        self.assertEqual(status, 200)
        self.assertEqual(save.call_args.args[0]["BASE_URL"], "https://watch.example.test")

        with patch.object(portal, "read_saved_env", return_value={}), \
             patch.object(portal, "save_env_updates", side_effect=OSError("disk full")):
            status, _, _ = self.request(
                "/api/config-import", "POST",
                {"format": "aio-local-config-v1", "values": {"STREAMING_MODE": "debrid"}},
                auth=True,
            )
        self.assertEqual(status, 500)

    def test_auth_failures_cap_at_1024_keys(self):
        portal.AUTH_FAILURES.clear()
        try:
            now = portal.time.monotonic()
            for i in range(1024):
                portal.AUTH_FAILURES[f"10.0.0.{i}"] = [now - 30 + (i * 0.001)]
            with patch.dict(os.environ, {"PORTAL_AUTH_REQUIRED": "true", "ADDON_PASSWORD": "test-password"}), \
                 patch.object(portal.AppliancePortalHandler, "_auth_client_key", return_value="10.9.9.9"):
                status, _, _ = self.request("/api/env", auth=False, headers={"Authorization": "Basic d3Jvbmc="})
            self.assertEqual(status, 401)
            self.assertLessEqual(len(portal.AUTH_FAILURES), 1024)
            self.assertIn("10.9.9.9", portal.AUTH_FAILURES)
            self.assertNotIn("10.0.0.0", portal.AUTH_FAILURES)
        finally:
            portal.AUTH_FAILURES.clear()

    def test_proxied_service_referer_blocked_from_admin_post(self):
        with patch.object(portal, "save_env_updates") as save:
            status, _, _ = self.request(
                "/api/save-env", "POST", {"STREAMING_MODE": "debrid"},
                auth=True,
                headers={"Referer": "http://localhost:8088/service-proxy/prowlarr/"},
            )
        self.assertEqual(status, 403)
        save.assert_not_called()

    def test_proxy_only_listener_blocks_portal_ui_and_admin_api_and_serves_hud_bridge(self):
        proxy_srv = portal.ThreadingHTTPServer(("127.0.0.1", 0), portal.ProxyOnlyPortalHandler)
        t = threading.Thread(target=proxy_srv.serve_forever, daemon=True)
        t.start()
        try:
            def proxy_req(path, method="GET", headers=None):
                conn = http.client.HTTPConnection("127.0.0.1", proxy_srv.server_port, timeout=5)
                try:
                    conn.request(method, path, headers=headers or {})
                    resp = conn.getresponse()
                    return resp.status, resp.read(), dict(resp.getheaders())
                finally:
                    conn.close()

            status, body, _ = proxy_req("/healthz")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body).get("mode"), "proxy-only")

            status, body, headers = proxy_req("/__aio_hud.js")
            self.assertEqual(status, 200)
            self.assertIn(b"aio-hud-stats", body)
            self.assertIn("javascript", headers.get("Content-Type", ""))

            for blocked in ("/", "/index.html", "/assets/app.js", "/api/env", "/api/manifest-info"):
                with self.subTest(blocked=blocked):
                    self.assertEqual(proxy_req(blocked)[0], 404)
            self.assertEqual(proxy_req("/api/save-env", method="POST")[0], 404)

            # Proxied responses on the proxy-only listener omit X-Frame-Options: SAMEORIGIN
            # and explicitly restrict frame-ancestors to the portal origin.
            mock_upstream = MagicMock()
            mock_upstream.status = 200
            mock_upstream.headers = {"Content-Type": "text/html; charset=utf-8"}
            mock_upstream.read.return_value = b"<html><head></head><body>ok</body></html>"
            mock_upstream.__enter__.return_value = mock_upstream
            with patch.dict(os.environ, {"PORTAL_AUTH_REQUIRED": "false", "PORT_PORTAL": "18088"}), \
                 patch.object(portal._PROXY_OPENER, "open", return_value=mock_upstream):
                status, _, headers = proxy_req("/service-proxy/prowlarr/")
            self.assertEqual(status, 200)
            lower_hdrs = {k.lower(): v for k, v in headers.items()}
            self.assertNotIn("x-frame-options", lower_hdrs)
            self.assertIn("frame-ancestors 'self' http://127.0.0.1:18088", lower_hdrs.get("content-security-policy", ""))
        finally:
            proxy_srv.shutdown()
            proxy_srv.server_close()

    def test_manifest_info_includes_proxy_origin_when_configured(self):
        with patch.dict(os.environ, {"PORTAL_PROXY_PORT": "8089", "PORT_PORTAL_PROXY": "18089"}, clear=False):
            status, body, _ = self.request("/api/manifest-info", auth=True)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body).get("proxyOrigin", "").endswith(":18089"))


if __name__ == "__main__":
    unittest.main()
