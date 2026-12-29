"""Tests for stack/Cloudflare reachability checks and Compose port-mapping consistency."""

import os
from pathlib import Path
import re
import socket
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import yaml

from init.service_inventory import HEALTH_PROBES, INTEGRATIONS, SERVICE_CONTAINERS, SERVICE_PORT_MAP
from tests import check_stack
from tools import reachability


ROOT = Path(__file__).resolve().parents[1]

# _is_public_url() requires DNS resolution to a public IP; test hosts such as
# watch.example.com do not resolve, so stub getaddrinfo with a public answer.
_PUBLIC_DNS = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]


def _extract_host_container_ports(port_spec: str) -> tuple[int, int]:
    """Extract (default_host_port, container_port) from a Compose port mapping string."""
    clean = str(port_spec).strip().strip("\"'")
    # Remove optional ${INTERNAL_BIND_IP:-127.0.0.1}: prefix
    if clean.startswith("${INTERNAL_BIND_IP"):
        _, clean = clean.split(":", 1)
    elif clean.startswith("127.0.0.1:"):
        _, clean = clean.split(":", 1)

    host_part, container_part = clean.rsplit(":", 1)
    container_port = int(re.findall(r"(\d+)", container_part)[-1])
    host_nums = re.findall(r":-(\d+)", host_part) or re.findall(r"(\d+)", host_part)
    host_port = int(host_nums[-1])
    return host_port, container_port


class TestComposePortConsistency(unittest.TestCase):

    def setUp(self):
        self.compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        self.manager = yaml.safe_load((ROOT / "compose.manager.yml").read_text(encoding="utf-8"))
        self.aio = yaml.safe_load((ROOT / "docker-compose.aio.yml").read_text(encoding="utf-8"))

    def test_force_proxy_url_and_base_url_default_to_3001(self):
        for label, doc in (("docker-compose.yml", self.compose), ("compose.manager.yml", self.manager)):
            aio_env = doc["services"]["aiostreams"]["environment"]
            env_map = dict(item.split("=", 1) for item in aio_env if isinstance(item, str) and "=" in item)
            self.assertIn(":3001", env_map["BASE_URL"], f"{label} BASE_URL must default to 3001")
            self.assertIn(":3001", env_map["FORCE_PROXY_URL"], f"{label} FORCE_PROXY_URL must default to 3001")
            self.assertNotIn(":3000", env_map["FORCE_PROXY_URL"], f"{label} FORCE_PROXY_URL must not default to 3000")

    def test_compose_manager_and_aio_ports_match_service_inventory(self):
        services = self.compose["services"]
        mgr_services = self.manager["services"]

        for svc, (internal_port, default_host_port, _) in SERVICE_PORT_MAP.items():
            if svc in ("lumiere-db", "aiostreams"):
                continue  # internal-only: aiostreams is fronted on :3001 by transcoder
            # Logical hosts can alias a real service (anime-meta -> yomi,
            # published a second time on the alias's host port), so resolve
            # through SERVICE_CONTAINERS and match among all its ports.
            svc_name = SERVICE_CONTAINERS.get(svc, svc)
            self.assertIn(svc_name, services)
            self.assertIn(svc_name, mgr_services)
            self.assertIn((default_host_port, internal_port),
                          {_extract_host_container_ports(p) for p in services[svc_name]["ports"]},
                          f"Mismatch in docker-compose.yml for {svc}")
            self.assertIn((default_host_port, internal_port),
                          {_extract_host_container_ports(p) for p in mgr_services[svc_name]["ports"]},
                          f"Mismatch in compose.manager.yml for {svc}")

        # Portal host/container port
        self.assertEqual(_extract_host_container_ports(services["portal"]["ports"][0]), (8088, 8088))
        self.assertEqual(_extract_host_container_ports(mgr_services["portal"]["ports"][0]), (8088, 8088))

        # AIO DinD outer ports must publish 8088, 3001, 4005, etc.
        aio_ports = {_extract_host_container_ports(p) for p in self.aio["services"]["aio-stack"]["ports"]}
        self.assertIn((8088, 8088), aio_ports)
        self.assertIn((3001, 3001), aio_ports)
        self.assertIn((4005, 4005), aio_ports)
        for _, host_port, _ in (
            SERVICE_PORT_MAP["prowlarr"],
            SERVICE_PORT_MAP["zilean"],
            SERVICE_PORT_MAP["pictorium"],
            SERVICE_PORT_MAP["bttrsubs"],
            SERVICE_PORT_MAP["anime-meta"],
            SERVICE_PORT_MAP["yomi"],
        ):
            self.assertIn((host_port, host_port), aio_ports)

    def test_all_inventoried_services_have_reachability_specs(self):
        for _, host, _, _ in INTEGRATIONS:
            self.assertIn(host, reachability.SERVICE_REACHABILITY_SPECS)

    def test_reachability_specs_derive_from_health_probes(self):
        for host, spec in reachability.SERVICE_REACHABILITY_SPECS.items():
            self.assertIn(host, HEALTH_PROBES)
            self.assertEqual(spec["path"], HEALTH_PROBES[host]["path"])
            self.assertEqual(spec["critical"], HEALTH_PROBES[host]["critical"])

    def test_host_exposed_services_derive_from_health_probes(self):
        expected = {
            host for host, probe in HEALTH_PROBES.items() if probe["host_exposed"]
        }
        self.assertEqual(reachability.HOST_EXPOSED_SERVICES, expected)

    def test_compose_aiostreams_memory_and_keepalive_defaults(self):
        for label, doc in (("docker-compose.yml", self.compose), ("compose.manager.yml", self.manager)):
            aio = doc["services"]["aiostreams"]
            self.assertIn("1024m", str(aio.get("mem_limit")), f"{label} aiostreams mem_limit must be >= 1024m")
            env_map = dict(item.split("=", 1) for item in aio["environment"] if isinstance(item, str) and "=" in item)
            self.assertIn("--max-old-space-size=512", env_map["NODE_OPTIONS"], label)
            self.assertIn("120000", env_map["AIO_KEEPALIVE_TIMEOUT_MS"], label)
            self.assertIn("125000", env_map["AIO_HEADERS_TIMEOUT_MS"], label)
            self.assertIn(":-0", env_map["AIO_REQUEST_TIMEOUT_MS"], label)
            self.assertIn("loopback,linklocal,uniquelocal", env_map["TRUSTED_IPS"], label)


class TestReachabilityModule(unittest.TestCase):

    def test_active_reachability_services_by_replica_flags(self):
        core = reachability.active_reachability_services({"AIO_ANIME_REPLICAS": "0"})
        self.assertIn("aiostreams", core)
        self.assertIn("aiometadata", core)
        self.assertIn("lumiere-db", core)
        self.assertNotIn("anime-meta", core)
        self.assertNotIn("yomi", core)

        anime = reachability.active_reachability_services({"AIO_ANIME_REPLICAS": "1"})
        self.assertIn("anime-meta", anime)
        self.assertEqual(anime.count("yomi"), 1)
        for _, host, _, _ in INTEGRATIONS:
            self.assertIn(host, anime)

        legacy = reachability.active_reachability_services({"COMPOSE_PROFILES": "all"})
        self.assertIn("anime-meta", legacy)
        self.assertIn("yomi", legacy)

    def test_run_reachability_checks_full_pass_with_external_3001_origin(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
            "active_external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
            "has_external": True,
        }

        def fake_probe_http(url, timeout=2.5, follow_redirects=False):
            return True, 200, 1.5, "HTTP 200", None

        def fake_probe_details(url, headers=None, timeout=2.5):
            if url.endswith("/jellyfin/System/Info/Public"):
                proto = (headers or {}).get("X-Forwarded-Proto", "http")
                host = (headers or {}).get("Host", "watch.example.com")
                return True, 200, 1.2, {}, f'{{"LocalAddress":"{proto}://{host}/jellyfin"}}'.encode(), "HTTP 200"
            return True, 200, 1.2, {}, b"<html></html>", "HTTP 200"

        pub_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("104.16.0.1", 0))]
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability.socket.getaddrinfo", return_value=pub_info), \
             patch("tools.reachability._probe_http", side_effect=fake_probe_http), \
             patch("tools.reachability._probe_http_keepalive", return_value=(True, 2.0, "HTTP/1.1 keep-alive reused cleanly (200, 200)")), \
             patch("tools.reachability.socket.getaddrinfo", return_value=_PUBLIC_DNS), \
             patch("tools.reachability._probe_http_details", side_effect=fake_probe_details):
            report = reachability.run_reachability_checks(
                env_vars={
                    "AIO_ANIME_REPLICAS": "0",
                    "BASE_URL": "https://watch.example.com",
                    "AIOMETADATA_HOST": "https://aiometa.example.com",
                },
            )

        self.assertTrue(report["ok"])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["recommended_origin"], "http://127.0.0.1:3001")
        self.assertEqual(report["connector_mode"], "external_host")
        self.assertEqual(report["summary"]["failed"], 0)

        ids = {c["id"]: c for c in report["checks"]}
        self.assertTrue(ids["internal:aiostreams"]["ok"])
        self.assertTrue(ids["internal:aiometadata"]["ok"])
        self.assertTrue(ids["host:aiostreams"]["ok"])
        self.assertTrue(ids["host:aiometadata"]["ok"])
        self.assertTrue(ids["host:portal"]["ok"])
        self.assertTrue(ids["portal:/healthz"]["ok"])
        self.assertTrue(ids["portal:/ready"]["ok"])
        self.assertTrue(ids["portal:/watch/"]["ok"])
        self.assertTrue(ids["cloudflare:origin"]["ok"])
        self.assertEqual(ids["cloudflare:origin"]["target"], "http://127.0.0.1:3001")
        self.assertTrue(ids["remote:base_url"]["ok"])
        self.assertTrue(ids["remote:aiometadata"]["ok"])
        self.assertTrue(ids["stream:keepalive"]["ok"])
        self.assertTrue(ids["cloudflare:jellyfin_web"]["ok"])

    def test_detects_unreachable_aiostreams_3000_on_external_connector_and_wrong_host_port(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [{"id": "ext1", "name": "docktun-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "active_external_connectors": [{"id": "ext1", "name": "docktun-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "has_external": True,
        }

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._probe_http", return_value=(True, 200, 1.0, "HTTP 200", None)):
            # 1. Explicit/saved aiostreams:3000 with external connector -> MUST fail with :3001 remediation
            report = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                origin_url="http://aiostreams:3000",
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
            self.assertFalse(report["ok"])
            cf_check = report["checks"][0]
            self.assertEqual(cf_check["status"], "fail")
            self.assertIn("stremio-net", cf_check["detail"])
            self.assertIn("http://host.docker.internal:3001", cf_check["remediation"])

            # 2. Wrong host port 3000 on host.docker.internal -> MUST fail with :3001 remediation
            report_port = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                origin_url="http://host.docker.internal:3000",
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
            self.assertFalse(report_port["ok"])
            self.assertIn("port 3000", report_port["checks"][0]["detail"])
            self.assertIn("http://host.docker.internal:3001", report_port["checks"][0]["remediation"])

    def test_allows_aiostreams_3000_when_local_aio_tunnel_is_running(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "running", "status": "Up 5m", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [],
            "active_external_connectors": [],
            "has_external": False,
        }
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._probe_http", return_value=(True, 200, 1.2, "HTTP 200", None)):
            report = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertTrue(report["ok"])
        self.assertEqual(report["connector_mode"], "local_tunnel")
        self.assertEqual(report["checks"][0]["target"], "http://transcoder:3001")
        self.assertEqual(report["checks"][0]["status"], "ok")

    def test_remote_base_url_failure_and_internal_dns_outside_container(self):
        dns_err = URLError(socket.gaierror(-2, "Name or service not known"))

        def fake_probe(url, timeout=2.5, follow_redirects=False):
            if "watch.example.com" in url:
                return False, 502, 12.0, "HTTP 502", HTTPError(url, 502, "Bad Gateway", {}, None)
            if "aiostreams:3000" in url:
                return False, None, 1.0, "URLError", dns_err
            return True, 200, 1.0, "HTTP 200", None

        pub_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("104.16.0.1", 0))]
        with patch("tools.reachability.check_cloudflare_containers", return_value={"available": False, "external_connectors": [], "has_external": False}), \
             patch("tools.reachability._in_container", return_value=False), \
             patch("tools.reachability.socket.getaddrinfo", return_value=_PUBLIC_DNS), \
             patch("tools.reachability._probe_http", side_effect=fake_probe):
            report = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0", "BASE_URL": "https://watch.example.com"},
                include_host_ports=False,
                include_portal=False,
                include_cloudflare=False,
                include_streaming=False,
            )

        ids = {c["id"]: c for c in report["checks"]}
        self.assertEqual(ids["internal:aiostreams"]["status"], "skipped")
        self.assertEqual(ids["remote:base_url"]["status"], "fail")
        self.assertIn("3001", ids["remote:base_url"]["remediation"])

    def test_loopback_and_host_origin_fallback_inside_container_without_masking_failures(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
            "active_external_connectors": [{"id": "ext1", "name": "host-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "host"}],
            "has_external": True,
        }
        conn_refused = URLError(ConnectionRefusedError(111, "Connection refused"))
        dns_err = URLError(socket.gaierror(-2, "Name or service not known"))

        # 1. Inside container: 127.0.0.1:3001 refuses connection, host.docker.internal:3001 succeeds -> ok
        def probe_gw_ok(url, timeout=2.5, follow_redirects=False):
            if "127.0.0.1:3001" in url:
                return False, None, 1.0, "URLError: Connection refused", conn_refused
            if "host.docker.internal:3001" in url:
                return True, 200, 2.0, "HTTP 200", None
            return False, None, 1.0, "unexpected", conn_refused

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability._probe_http", side_effect=probe_gw_ok):
            rep = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["checks"][0]["status"], "ok")
        self.assertIn("host.docker.internal", rep["checks"][0]["detail"])

        # 2. Inside container: 127.0.0.1:3001 refuses & host.docker.internal DNS fails, aiostreams:3000 up -> warn
        def probe_warn_fallback(url, timeout=2.5, follow_redirects=False):
            if "127.0.0.1:3001" in url:
                return False, None, 1.0, "URLError: Connection refused", conn_refused
            if "host.docker.internal:3001" in url:
                return False, None, 1.0, "URLError: Name or service not known", dns_err
            if "aiostreams:3000" in url:
                return True, 200, 1.5, "HTTP 200", None
            return False, None, 1.0, "unexpected", conn_refused

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability._probe_http", side_effect=probe_warn_fallback):
            rep_warn = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertTrue(rep_warn["ok"])
        self.assertEqual(rep_warn["checks"][0]["status"], "warn")
        self.assertIn("stremio-net", rep_warn["checks"][0]["detail"])

        # 3. Inside container: host.docker.internal:3001 refuses connection, aiostreams:3000 up -> warn
        def probe_host_alias_refused(url, timeout=2.5, follow_redirects=False):
            if "host.docker.internal:3001" in url:
                return False, None, 1.0, "URLError: Connection refused", conn_refused
            if "aiostreams:3000" in url:
                return True, 200, 1.5, "HTTP 200", None
            return False, None, 1.0, "unexpected", conn_refused

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability._probe_http", side_effect=probe_host_alias_refused):
            rep_alias = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                origin_url="http://host.docker.internal:3001",
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertTrue(rep_alias["ok"])
        self.assertEqual(rep_alias["checks"][0]["status"], "warn")

        # 4. Inside container: AIOStreams is NOT running (aiostreams:3000 also fails) -> MUST fail
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability._probe_http", return_value=(False, None, 1.0, "URLError: Connection refused", conn_refused)):
            rep_down = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertFalse(rep_down["ok"])
        self.assertEqual(rep_down["checks"][0]["status"], "fail")

        # 5. Inside container: HTTP 502 from target MUST NOT be masked by aiostreams:3000 -> MUST fail
        http_502 = HTTPError("http://127.0.0.1:3001/api/v1/status", 502, "Bad Gateway", {}, None)
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=True), \
             patch("tools.reachability._probe_http", return_value=(False, 502, 2.0, "HTTP 502", http_502)):
            rep_502 = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertFalse(rep_502["ok"])
        self.assertEqual(rep_502["checks"][0]["status"], "fail")

        # 6. Outside container: 127.0.0.1:3001 refuses connection -> MUST fail (no container fallback)
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._in_container", return_value=False), \
             patch("tools.reachability._probe_http", return_value=(False, None, 1.0, "URLError: Connection refused", conn_refused)):
            rep_host = reachability.run_reachability_checks(
                env_vars={"AIO_ANIME_REPLICAS": "0"},
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=False,
            )
        self.assertFalse(rep_host["ok"])
        self.assertEqual(rep_host["checks"][0]["status"], "fail")

    def test_streaming_and_cloudflare_health_checks_pass_and_detect_failures(self):
        import json as _json
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [{"id": "ext1", "name": "docktun-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "active_external_connectors": [{"id": "ext1", "name": "docktun-cf", "state": "running", "is_local": False, "is_active": True, "network_mode": "bridge"}],
            "has_external": True,
        }

        def fake_details(url, headers=None, timeout=2.5):
            if url.endswith("/jellyfin/web/"):
                return True, 200, 1.5, {"content-type": "text/html"}, b"<html></html>", "HTTP 200"
            if url.endswith("/jellyfin/System/Info/Public"):
                proto = (headers or {}).get("X-Forwarded-Proto", "http")
                host = (headers or {}).get("Host", "localhost:3001")
                payload = _json.dumps({"LocalAddress": f"{proto}://{host}/jellyfin"}).encode()
                return True, 200, 1.2, {"content-type": "application/json"}, payload, "HTTP 200"
            if "/api/v1/usenet/stream/" in url:
                return True, 302, 1.1, {"location": "/static/500.mp4"}, b"", "HTTP 302"
            return True, 200, 1.0, {}, b"", "HTTP 200"

        pub_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("104.16.0.1", 0))]
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability.socket.getaddrinfo", return_value=pub_info), \
             patch("tools.reachability._probe_http", return_value=(True, 200, 1.0, "HTTP 200", None)), \
             patch("tools.reachability._probe_http_keepalive", return_value=(True, 2.0, "HTTP/1.1 keep-alive reused cleanly (200, 200)")), \
             patch("tools.reachability.socket.getaddrinfo", return_value=_PUBLIC_DNS), \
             patch("tools.reachability._probe_http_details", side_effect=fake_details):
            report = reachability.run_reachability_checks(
                env_vars={
                    "AIO_ANIME_REPLICAS": "0",
                    "USENET_ENABLED": "true",
                    "AIOSTREAMS_MEM_LIMIT": "1024m",
                    "BASE_URL": "https://media.example.dev",
                    "FORCE_PROXY_URL": "https://media.example.dev",
                },
                include_internal=False,
                include_host_ports=False,
                include_portal=False,
                include_remote=False,
                include_streaming=True,
            )

        self.assertTrue(report["ok"])
        ids = {c["id"]: c for c in report["checks"]}
        self.assertEqual(ids["stream:memory"]["status"], "ok")
        self.assertEqual(ids["stream:proxy_urls"]["status"], "ok")
        self.assertEqual(ids["stream:keepalive"]["status"], "ok")
        self.assertEqual(ids["cloudflare:jellyfin_web"]["status"], "ok")
        self.assertEqual(ids["stream:usenet_route"]["status"], "ok")

        # Fail cases: 512m mem limit with Usenet, keep-alive failure, non-HTTPS LocalAddress, 502 on usenet route
        def fake_details_bad(url, headers=None, timeout=2.5):
            if url.endswith("/jellyfin/web/"):
                return True, 200, 1.5, {}, b"<html></html>", "HTTP 200"
            if url.endswith("/jellyfin/System/Info/Public"):
                return True, 200, 1.2, {}, b'{"LocalAddress":"http://localhost:3001/jellyfin"}', "HTTP 200"
            if "/api/v1/usenet/stream/" in url:
                return False, 502, 5.0, {}, b"", "HTTP 502"
            return False, 502, 1.0, {}, b"", "HTTP 502"

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability.socket.getaddrinfo", return_value=pub_info), \
             patch("tools.reachability._probe_http_keepalive", return_value=(False, 2.0, "Origin closed HTTP/1.1 connection instead of keeping alive")), \
             patch("tools.reachability.socket.getaddrinfo", return_value=_PUBLIC_DNS), \
             patch("tools.reachability._probe_http_details", side_effect=fake_details_bad):
            bad_checks = reachability.check_streaming_and_cloudflare_health(
                env_vars={
                    "USENET_ENABLED": "true",
                    "AIOSTREAMS_MEM_LIMIT": "512m",
                    "BASE_URL": "https://media.example.dev",
                },
                origin_url="http://127.0.0.1:3001",
            )
        bad_ids = {c["id"]: c for c in bad_checks}
        self.assertEqual(bad_ids["stream:memory"]["status"], "fail")
        self.assertEqual(bad_ids["stream:keepalive"]["status"], "fail")
        self.assertEqual(bad_ids["cloudflare:jellyfin_web"]["status"], "fail")
        self.assertEqual(bad_ids["stream:usenet_route"]["status"], "fail")

    def test_invalid_origin_url_returns_structured_fail_without_raising(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [],
            "active_external_connectors": [],
            "has_external": False,
        }
        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers):
            for bad_origin in ("ftp://bad", "http://169.254.169.254", "http://127.0.0.1:3001/bad-path"):
                checks = reachability.check_streaming_and_cloudflare_health(origin_url=bad_origin)
                self.assertEqual(len(checks), 1)
                self.assertEqual(checks[0]["id"], "stream:origin")
                self.assertEqual(checks[0]["status"], "fail")
                self.assertFalse(checks[0]["ok"])

                report = reachability.run_reachability_checks(
                    env_vars={"AIO_ANIME_REPLICAS": "0"},
                    origin_url=bad_origin,
                    include_internal=False,
                    include_host_ports=False,
                    include_portal=False,
                    include_cloudflare=False,
                    include_remote=False,
                )
                self.assertFalse(report["ok"])
                self.assertEqual(report["checks"][0]["id"], "stream:origin")
                self.assertEqual(report["checks"][0]["status"], "fail")

            # Invalid CLOUDFLARE_ORIGIN_URL in env_vars also returns structured fail
            env_checks = reachability.check_streaming_and_cloudflare_health(
                env_vars={"CLOUDFLARE_ORIGIN_URL": "http://127.0.0.1:3001/path"}
            )
            self.assertEqual(env_checks[0]["id"], "stream:origin")
            self.assertEqual(env_checks[0]["status"], "fail")

    def test_real_http_keepalive_probe_reuses_socket_and_detects_close(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        class KeepAliveHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_GET(self):
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass

        class CloseHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_GET(self):
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass

        for handler, expect_ok in ((KeepAliveHandler, True), (CloseHandler, False)):
            srv = HTTPServer(("127.0.0.1", 0), handler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                ok, ms, detail = reachability._probe_http_keepalive(f"http://127.0.0.1:{srv.server_port}", path="/api/v1/health", timeout=2.0)
                self.assertEqual(ok, expect_ok, detail)
                self.assertGreaterEqual(ms, 0.0)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_usenet_404_fails_and_jellyfin_disabled_skips(self):
        mock_containers = {
            "available": True,
            "local_tunnel": {"name": "aio-tunnel", "state": "none", "status": "Not created", "is_local": True, "network_mode": "stremio-net"},
            "external_connectors": [],
            "active_external_connectors": [],
            "has_external": False,
        }

        def fake_details(url, headers=None, timeout=2.5):
            if "/api/v1/usenet/stream/" in url:
                return True, 404, 1.0, {}, b"Not Found", "HTTP 404"
            return True, 200, 1.0, {}, b"", "HTTP 200"

        with patch("tools.reachability.check_cloudflare_containers", return_value=mock_containers), \
             patch("tools.reachability._probe_http_keepalive", return_value=(True, 1.5, "OK")), \
             patch("tools.reachability.socket.getaddrinfo", return_value=_PUBLIC_DNS), \
             patch("tools.reachability._probe_http_details", side_effect=fake_details):
            checks = reachability.check_streaming_and_cloudflare_health(
                env_vars={"USENET_ENABLED": "true", "JELLYFIN_ENABLED": "false"},
                origin_url="http://127.0.0.1:3001",
            )
        ids = {c["id"]: c for c in checks}
        self.assertEqual(ids["cloudflare:jellyfin_web"]["status"], "skipped")
        self.assertEqual(ids["stream:usenet_route"]["status"], "fail")


class TestCheckStackModes(unittest.TestCase):

    def test_check_stack_full_mode_checks_internal_host_ports_portal_and_cloudflare_origin(self):
        mock_resp = MagicMock()
        mock_resp.__enter__.return_value = MagicMock(status=200, read=lambda: b'{"id":"kitsu","resources":["catalog"]}')
        with patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "0", "CLOUDFLARE_ORIGIN_URL": "http://127.0.0.1:3001"}), \
             patch("urllib.request.urlopen", return_value=mock_resp), \
             patch.object(check_stack._NO_REDIRECT_OPENER, "open", return_value=mock_resp), \
             patch("socket.create_connection"):
            results = check_stack.run_stack_checks(mode="full")

        names = {name for name, _, _ in results}
        self.assertIn("aiostreams", names)
        self.assertIn("aiometadata", names)
        self.assertIn("host:aiostreams:3001", names)
        self.assertIn("host:aiometadata:4005", names)
        self.assertIn("host:portal:8088", names)
        self.assertIn("portal:/healthz", names)
        self.assertIn("portal:/ready", names)
        self.assertIn("portal:/watch/", names)
        self.assertIn("cloudflare-origin:http://127.0.0.1:3001", names)
        self.assertTrue(all(passed for _, passed, _ in results), f"Failures: {[r for r in results if not r[1]]}")

    def test_check_stack_flags_aiostreams_3000_from_host(self):
        with patch("os.path.exists", return_value=False):
            name, ok, detail = check_stack.check_cloudflare_origin("http://aiostreams:3000")
        self.assertFalse(ok)
        self.assertIn("3001", detail)

    def test_check_stack_includes_enabled_yomi_and_checks_solver_once(self):
        with patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "1"}, clear=True):
            checks = check_stack.active_checks()
        self.assertIn("yomi", checks)
        self.assertIn("anime-meta", checks)
        self.assertEqual(checks.count("flaresolverr"), 1)

    def test_check_stack_http_paths_match_health_probes(self):
        for name, (url, _manifest) in check_stack.HTTP_CHECKS.items():
            if name == "portal":
                continue
            self.assertEqual(
                url,
                f"http://{name}:{SERVICE_PORT_MAP[name][0]}{HEALTH_PROBES[name]['path']}",
            )

    def test_check_treats_aiostreams_401_as_pass(self):
        err = HTTPError(
            "http://aiostreams:3000/api/v1/status", 401, "Unauthorized", {}, None
        )
        with patch("urllib.request.urlopen", side_effect=err):
            name, ok, detail = check_stack.check("aiostreams")
        self.assertTrue(ok)
        self.assertIn("401", detail)

    def test_check_still_fails_aiostreams_500(self):
        err = HTTPError(
            "http://aiostreams:3000/api/v1/status", 500, "Server Error", {}, None
        )
        with patch("urllib.request.urlopen", side_effect=err):
            _name, ok, _detail = check_stack.check("aiostreams")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()


class HostPortNamespaceTests(unittest.TestCase):
    def test_container_probes_gateway_never_its_own_loopback(self):
        for service in ('portal', 'aiostreams', 'aiometadata'):
            with self.subTest(service=service), patch.object(reachability, '_probe_http', return_value=(True, 200, 1, 'HTTP 200', None)) as probe:
                check = reachability._check_host_port(service, {}, 1, True, True)
                self.assertEqual(check['status'], 'ok')
                self.assertIn('host.docker.internal:', probe.call_args.args[0])

    def test_missing_gateway_dns_is_unverified_not_bad_mapping(self):
        error = URLError(socket.gaierror(-2, 'Name does not resolve'))
        with patch.object(reachability, '_probe_http', return_value=(False, None, 1, 'DNS unavailable', error)), patch.object(reachability, '_probe_tcp') as tcp:
            check = reachability._check_host_port('aiostreams', {}, 1, True, True)
        self.assertEqual(check['status'], 'skipped')
        self.assertFalse(check['required'])
        self.assertIn('unverified', check['detail'])
        tcp.assert_not_called()

    def test_real_gateway_refusal_remains_failure(self):
        error = URLError(ConnectionRefusedError())
        with patch.object(reachability, '_probe_http', return_value=(False, None, 1, 'Connection refused', error)), patch.object(reachability, '_probe_tcp', return_value=(False, 1, 'Connection refused', error)):
            check = reachability._check_host_port('aiostreams', {}, 1, True, True)
        self.assertEqual(check['status'], 'fail')
        self.assertIn('host.docker.internal:', check['target'])

    def test_http_failure_is_not_hidden_by_open_tcp_port(self):
        with patch.object(reachability, '_probe_http', return_value=(False, 503, 1, 'HTTP 503', None)), patch.object(reachability, '_probe_tcp') as tcp:
            check = reachability._check_host_port('aiometadata', {}, 1, True, True)
        self.assertEqual(check['status'], 'fail')
        tcp.assert_not_called()

    def test_host_execution_still_checks_loopback(self):
        with patch.object(reachability, '_probe_http', return_value=(True, 200, 1, 'HTTP 200', None)) as probe:
            reachability._check_host_port('aiostreams', {}, 1, False, True)
        self.assertIn('127.0.0.1:3001', probe.call_args.args[0])

    def test_both_compose_variants_supply_host_gateway(self):
        for name in ('docker-compose.yml', 'compose.manager.yml'):
            doc = yaml.safe_load((ROOT / name).read_text(encoding='utf-8'))
            self.assertIn('host.docker.internal:host-gateway', doc['services']['portal']['extra_hosts'])


class ReachabilitySSRFHardeningTests(unittest.TestCase):
    def test_is_public_url_rejects_dns_resolved_private_and_metadata_ips(self):
        for bad_ip in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "172.16.0.1", "192.168.1.1", "fc00::1", "fe80::1", "::ffff:127.0.0.1"):
            info = [(socket.AF_INET6 if ":" in bad_ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (bad_ip, 0))]
            with self.subTest(bad_ip=bad_ip), patch("tools.reachability.socket.getaddrinfo", return_value=info):
                self.assertFalse(reachability._is_public_url("https://rebind.public.dev"))

        pub_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0))]
        with patch("tools.reachability.socket.getaddrinfo", return_value=pub_info):
            self.assertTrue(reachability._is_public_url("https://watch.public.dev"))

    def test_public_redirect_handler_blocks_redirects_to_private_targets(self):
        from urllib.request import Request

        handler = reachability._PublicOnlyRedirect()
        req = Request("https://watch.public.dev/api/v1/status")
        for target in ("http://169.254.169.254/latest/meta-data", "http://127.0.0.1:8088/", "http://prowlarr:9696/"):
            with self.subTest(target=target):
                self.assertIsNone(handler.redirect_request(req, None, 302, "", {}, target))

    def test_public_redirect_handler_resolves_relative_urls_before_check(self):
        from urllib.request import Request

        handler = reachability._PublicOnlyRedirect()
        public_req = Request("https://watch.public.dev/api/v1/status")
        pub_info = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 443))]
        with patch("tools.reachability.socket.getaddrinfo", return_value=pub_info):
            redirected = handler.redirect_request(public_req, None, 302, "", {}, "/health")
        self.assertIsNotNone(redirected)
        self.assertEqual(redirected.full_url, "https://watch.public.dev/health")

        # Scheme-relative redirect to metadata IP must be blocked after urljoin.
        self.assertIsNone(handler.redirect_request(public_req, None, 302, "", {}, "//169.254.169.254/latest/meta-data"))
        # Relative redirect on a loopback origin resolves to loopback and must be blocked.
        local_req = Request("http://127.0.0.1:8088/start")
        self.assertIsNone(handler.redirect_request(local_req, None, 302, "", {}, "/admin"))

    def test_probe_http_keepalive_caps_response_drain(self):
        class OversizedResp:
            def __init__(self, total):
                self.status = 200
                self.will_close = False
                self._left = total
                self.bytes_read = 0

            def getheader(self, name):
                return "keep-alive" if name.lower() == "connection" else None

            def read(self, n=-1):
                if n is None or n < 0:
                    raise AssertionError("unbounded read() called in keep-alive probe")
                if self._left <= 0:
                    return b""
                take = min(n, self._left)
                self._left -= take
                self.bytes_read += take
                return b"x" * take

        big_r1 = OversizedResp(reachability._MAX_KEEPALIVE_DRAIN_BYTES + 4096)
        fake_conn = MagicMock()
        fake_conn.getresponse.return_value = big_r1
        with patch("tools.reachability.http.client.HTTPConnection", return_value=fake_conn):
            ok, _ms, detail = reachability._probe_http_keepalive("http://127.0.0.1:3001")
        self.assertFalse(ok)
        self.assertIn("1 MiB", detail)
        self.assertLessEqual(big_r1.bytes_read, reachability._MAX_KEEPALIVE_DRAIN_BYTES + 1)
        fake_conn.close.assert_called_once()

        ok_r1 = OversizedResp(64)
        big_r2 = OversizedResp(reachability._MAX_KEEPALIVE_DRAIN_BYTES + 4096)
        fake_conn2 = MagicMock()
        fake_conn2.getresponse.side_effect = [ok_r1, big_r2]
        with patch("tools.reachability.http.client.HTTPConnection", return_value=fake_conn2):
            ok, _ms, detail = reachability._probe_http_keepalive("http://127.0.0.1:3001")
        self.assertFalse(ok)
        self.assertIn("1 MiB", detail)
        self.assertLessEqual(big_r2.bytes_read, reachability._MAX_KEEPALIVE_DRAIN_BYTES + 1)

    def test_validate_origin_url_blocks_dns_ssrf_to_link_local_and_external_private_targets(self):
        for bad_ip in ("169.254.169.254", "fe80::1", "0.0.0.0", "127.0.0.1", "10.0.0.1", "fc00::1"):
            info = [(socket.AF_INET6 if ":" in bad_ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (bad_ip, 3001))]
            with self.subTest(bad_ip=bad_ip), patch("tools.reachability.socket.getaddrinfo", return_value=info):
                with self.assertRaises(ValueError):
                    reachability._validate_origin_url("http://evil-origin.nip.io:3001")

        # Legitimate local Docker/host origins still validate cleanly.
        for allowed in ("http://127.0.0.1:3001", "http://host.docker.internal:3001", "http://aiostreams:3000"):
            with self.subTest(allowed=allowed):
                self.assertEqual(reachability._validate_origin_url(allowed), allowed)

    def test_validate_origin_url_fails_closed_on_external_dns_error_but_allows_local_hosts(self):
        with patch("tools.reachability.socket.getaddrinfo", side_effect=socket.gaierror("NXDOMAIN")):
            with self.assertRaises(ValueError):
                reachability._validate_origin_url("http://unresolvable.example.com:3001")
            for local_origin in (
                "http://localhost:3001",
                "http://aiostreams:3000",
                "http://aiometadata:3232",
                "http://host.docker.internal:3001",
            ):
                with self.subTest(local_origin=local_origin):
                    self.assertEqual(reachability._validate_origin_url(local_origin), local_origin)
