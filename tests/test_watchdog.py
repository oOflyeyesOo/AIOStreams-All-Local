"""Unit tests for tools/watchdog.py.

Covers the inventory-derived probe endpoints (no Docker needed: the
endpoint builder is pure URL construction), single-endpoint probing
against a local HTTP server, and the restart-threshold logic in
probe_all_services() with all side effects mocked out.
"""

import contextlib
import http.server
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from init.service_inventory import (
    HEALTH_PROBES,
    SERVICE_CONTAINERS,
    SERVICE_PORT_MAP,
)
from tools import watchdog


class _ProbeHandler(http.server.BaseHTTPRequestHandler):
    """Serve a status code chosen by the request path."""

    def do_GET(self):
        if self.path == "/slow":
            import time

            time.sleep(1.0)
        codes = {"/ok": 200, "/auth": 401, "/missing": 404, "/error": 500, "/slow": 200}
        self.send_response(codes.get(self.path, 404))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class EndpointDerivationTests(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)

    def _endpoints(self, in_docker):
        with (
            mock.patch.object(watchdog, "is_running_in_docker", return_value=in_docker),
            # Isolate from the checkout's real .env: the file takes
            # precedence over os.environ for replica flags and ports.
            mock.patch.object(
                watchdog, "_resolve_env_file", return_value=Path("no-such-env-file.env")
            ),
        ):
            return watchdog.get_service_endpoints()

    def test_in_docker_endpoints_derive_from_inventory(self):
        endpoints = self._endpoints(True)
        self.assertEqual(
            [e["service"] for e in endpoints], list(watchdog._WATCHDOG_PROBE_ORDER)
        )
        self.assertEqual(len(endpoints), len(HEALTH_PROBES))
        for endpoint in endpoints:
            service = endpoint["service"]
            probe = HEALTH_PROBES[service]
            container_port, _host_port, _env = SERVICE_PORT_MAP[service]
            self.assertEqual(
                endpoint["url"],
                f"http://{service}:{container_port}{probe['path']}",
            )
            self.assertEqual(endpoint["expected_code"], list(probe["expected_code"]))
            self.assertEqual(endpoint["critical"], probe["critical"])
            self.assertEqual(
                endpoint["container"], SERVICE_CONTAINERS.get(service, service)
            )

    def test_host_endpoints_use_published_ports_and_skip_unexposed(self):
        endpoints = self._endpoints(False)
        services = [e["service"] for e in endpoints]
        self.assertNotIn("lumiere-db", services)
        self.assertNotIn("jikan-typesense", services)
        self.assertEqual(
            len(endpoints),
            len([p for p in HEALTH_PROBES.values() if p["host_exposed"]]),
        )
        for endpoint in endpoints:
            service = endpoint["service"]
            probe = HEALTH_PROBES[service]
            _container_port, host_port, _env = SERVICE_PORT_MAP[service]
            self.assertEqual(
                endpoint["url"],
                f"http://127.0.0.1:{host_port}{probe['path']}",
            )

    def test_replica_filter_excludes_anime_services_when_off(self):
        with mock.patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "0"}):
            services = [e["service"] for e in self._endpoints(True)]
        self.assertNotIn("anime-kitsu", services)
        self.assertNotIn("yomi", services)
        self.assertIn("aiostreams", services)
        self.assertIn("prowlarr", services)

    def test_all_inventoried_services_covered(self):
        from init.service_inventory import INTEGRATIONS

        services = {e["service"] for e in self._endpoints(True)}
        for _name, host, _port, _category in INTEGRATIONS:
            self.assertIn(host, services)


class ProbeSingleEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _endpoint(self, path, expected):
        return {
            "service": "test",
            "container": "test",
            "url": f"http://127.0.0.1:{self.port}{path}",
            "expected_code": expected,
            "critical": False,
        }

    def test_200_is_healthy(self):
        result = watchdog.probe_single_endpoint(self._endpoint("/ok", [200]))
        self.assertTrue(result["healthy"])
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["status_code"], 200)

    def test_401_is_healthy_when_expected(self):
        # aiostreams /api/v1/status requires auth when credentials are set;
        # a 401 proves the service is responding.
        result = watchdog.probe_single_endpoint(self._endpoint("/auth", [200, 401]))
        self.assertTrue(result["healthy"])
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["status_code"], 401)

    def test_unexpected_code_is_unhealthy(self):
        result = watchdog.probe_single_endpoint(self._endpoint("/missing", [200]))
        self.assertFalse(result["healthy"])
        self.assertEqual(result["status"], "unhealthy")
        self.assertEqual(result["status_code"], 404)
        self.assertEqual(result["error"], "HTTP 404")

    def test_500_is_unhealthy(self):
        result = watchdog.probe_single_endpoint(self._endpoint("/error", [200]))
        self.assertFalse(result["healthy"])
        self.assertEqual(result["status"], "unhealthy")
        self.assertEqual(result["status_code"], 500)

    def test_connection_refused_is_unhealthy(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        result = watchdog.probe_single_endpoint(
            self._endpoint("/ok", [200]).copy()
            | {"url": f"http://127.0.0.1:{closed_port}/ok"}
        )
        self.assertFalse(result["healthy"])
        self.assertEqual(result["status"], "unhealthy")
        self.assertEqual(result["status_code"], 0)
        self.assertTrue(result["error"])

    def test_timeout_is_unhealthy(self):
        result = watchdog.probe_single_endpoint(
            self._endpoint("/slow", [200]), timeout=0.2
        )
        self.assertFalse(result["healthy"])
        self.assertEqual(result["status"], "unhealthy")
        self.assertTrue(result["error"])


class RestartThresholdTests(unittest.TestCase):
    def setUp(self):
        watchdog.FAILURE_COUNTS.clear()
        watchdog.LAST_RESTART.clear()
        watchdog.PROBE_HISTORY.clear()
        self.failing = {
            "service": "svc-a",
            "container": "svc-a",
            "url": "http://svc-a:1/",
            "expected_code": [200],
            "critical": False,
        }
        self.healthy = {
            "service": "svc-b",
            "container": "svc-b",
            "url": "http://svc-b:1/",
            "expected_code": [200],
            "critical": False,
        }

    def _run(self, failing_healthy=True):
        def fake_probe(endpoint):
            healthy = endpoint["service"] == "svc-b" or failing_healthy
            return {
                "service": endpoint["service"],
                "container": endpoint["container"],
                "url": endpoint["url"],
                "healthy": healthy,
                "status": "healthy" if healthy else "unhealthy",
                "status_code": 200 if healthy else 500,
                "latency_ms": 1.0,
                "error": "" if healthy else "HTTP 500",
                "critical": False,
            }

        restarts = []
        alerts = []
        with (
            mock.patch.object(
                watchdog,
                "get_service_endpoints",
                return_value=[self.failing, self.healthy],
            ),
            mock.patch.object(watchdog, "probe_single_endpoint", side_effect=fake_probe),
            mock.patch.object(watchdog, "_container_is_managed", return_value=True),
            mock.patch.object(
                watchdog, "restart_container", side_effect=lambda c: restarts.append(c) or True
            ),
            mock.patch.object(
                watchdog, "send_discord_alert", side_effect=lambda **k: alerts.append(k) or True
            ),
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
            mock.patch.object(
                watchdog, "get_zilean_stats", return_value={"healthy": False}
            ),
        ):
            summary = watchdog.probe_all_services(
                auto_restart=True, max_failures=3, check_memory=False
            )
        return summary, restarts, alerts

    def test_no_restart_before_three_consecutive_failures(self):
        for _ in range(2):
            _summary, restarts, _alerts = self._run(failing_healthy=False)
            self.assertEqual(restarts, [])
        summary, restarts, _alerts = self._run(failing_healthy=False)
        self.assertEqual(restarts, ["svc-a"])
        self.assertEqual(summary["restarts_triggered"], ["svc-a"])
        self.assertEqual(summary["unhealthy_count"], 1)

    def test_first_restart_allowed_when_system_recently_booted(self):
        # Regression test: a missing LAST_RESTART entry means "never
        # restarted", not "restarted at monotonic time 0". With the old
        # `.get(cnt, 0)` default the first restart was wrongly
        # cooldown-blocked while the system had been up less than
        # cooldown_sec (120s), so this test failed intermittently on
        # freshly booted machines with `[] != ['svc-a']`.
        with mock.patch.object(watchdog.time, "monotonic", return_value=60.0):
            for _ in range(2):
                _summary, restarts, _alerts = self._run(failing_healthy=False)
                self.assertEqual(restarts, [])
            summary, restarts, _alerts = self._run(failing_healthy=False)
            self.assertEqual(restarts, ["svc-a"])
            self.assertEqual(summary["restarts_triggered"], ["svc-a"])

    def test_cooldown_blocks_immediate_repeat_restart(self):
        for _ in range(3):
            self._run(failing_healthy=False)
        _summary, restarts, _alerts = self._run(failing_healthy=False)
        self.assertEqual(restarts, [])

    def test_no_restart_when_auto_restart_off(self):
        with (
            mock.patch.object(
                watchdog,
                "get_service_endpoints",
                return_value=[self.failing, self.healthy],
            ),
            mock.patch.object(watchdog, "probe_single_endpoint") as fake_probe,
            mock.patch.object(watchdog, "restart_container") as restart,
            mock.patch.object(watchdog, "send_discord_alert"),
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
            mock.patch.object(
                watchdog, "get_zilean_stats", return_value={"healthy": False}
            ),
        ):
            fake_probe.side_effect = lambda ep: {
                "service": ep["service"],
                "container": ep["container"],
                "url": ep["url"],
                "healthy": ep["service"] == "svc-b",
                "status": "healthy" if ep["service"] == "svc-b" else "unhealthy",
                "status_code": 200 if ep["service"] == "svc-b" else 500,
                "latency_ms": 1.0,
                "error": "" if ep["service"] == "svc-b" else "HTTP 500",
                "critical": False,
            }
            for _ in range(4):
                watchdog.probe_all_services(
                    auto_restart=False, max_failures=3, check_memory=False
                )
            restart.assert_not_called()

    def test_recovery_resets_failure_count(self):
        for _ in range(3):
            self._run(failing_healthy=False)
        self.assertEqual(watchdog.FAILURE_COUNTS.get("svc-a"), 3)
        summary, _restarts, _alerts = self._run(failing_healthy=True)
        self.assertEqual(summary["recovered"], ["svc-a"])
        self.assertEqual(watchdog.FAILURE_COUNTS.get("svc-a"), 0)


class ProbeStatusTests(unittest.TestCase):
    """B12: every probe result carries an explicit status.

    A failed probe used to be a bare {"healthy": False, "status_code": 0}
    — indistinguishable from "never probed". Services the watchdog never
    probes (not host-exposed, or inactive for the profile) were simply
    absent. Both now say so explicitly.
    """

    def setUp(self):
        watchdog.FAILURE_COUNTS.clear()
        watchdog.LAST_RESTART.clear()
        watchdog.PROBE_HISTORY.clear()
        watchdog.DISCORD_ALERT_HISTORY.clear()
        watchdog.THROTTLED_ALERTS_COUNT = 0

    def _healthy_probe(self, endpoint):
        return {
            "service": endpoint["service"],
            "container": endpoint["container"],
            "url": endpoint["url"],
            "healthy": True,
            "status": "healthy",
            "status_code": 200,
            "latency_ms": 1.0,
            "error": "",
            "critical": False,
        }

    def test_unprobed_services_report_unknown(self):
        with (
            mock.patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "0"}),
            mock.patch.object(
                watchdog, "_resolve_env_file", return_value=Path("no-such-env-file.env")
            ),
            mock.patch.object(watchdog, "is_running_in_docker", return_value=False),
            mock.patch.object(
                watchdog, "probe_single_endpoint", side_effect=self._healthy_probe
            ),
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
        ):
            summary = watchdog.probe_all_services(auto_restart=False, check_memory=False)
        unknown = {u["service"]: u["status"] for u in summary["unknown_services"]}
        # lumiere-db is not host-exposed; anime-kitsu and yomi are
        # inactive on the core profile — none of them was probed.
        self.assertEqual(unknown["lumiere-db"], "unknown")
        self.assertEqual(unknown["anime-meta"], "unknown")
        self.assertEqual(unknown["yomi"], "unknown")
        self.assertNotIn("aiostreams", unknown)
        self.assertNotIn("zilean", unknown)
        self.assertTrue(all(s["status"] == "healthy" for s in summary["services"]))
        self.assertEqual(summary["healthy_count"], len(summary["services"]))

    def test_telemetry_with_no_history_is_unknown_not_degraded(self):
        with (
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
            mock.patch.object(
                watchdog,
                "get_zilean_stats",
                return_value={"healthy": False, "status": "unhealthy"},
            ),
        ):
            telemetry = watchdog.get_watchdog_telemetry()
        # 0/0 with no probe ever run is an absence of data, not a failure.
        self.assertEqual(telemetry["overall"], "unknown")
        self.assertIsNone(telemetry["last_probe"])
        self.assertEqual(
            {s["service"] for s in telemetry["services"]},
            set(watchdog._WATCHDOG_PROBE_ORDER),
        )
        self.assertTrue(all(s["status"] == "unknown" for s in telemetry["services"]))

    def test_telemetry_after_probe_mixes_known_and_unknown(self):
        with (
            mock.patch.dict(os.environ, {"AIO_ANIME_REPLICAS": "0"}),
            mock.patch.object(
                watchdog, "_resolve_env_file", return_value=Path("no-such-env-file.env")
            ),
            mock.patch.object(watchdog, "is_running_in_docker", return_value=False),
            mock.patch.object(
                watchdog, "probe_single_endpoint", side_effect=self._healthy_probe
            ),
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
        ):
            watchdog.probe_all_services(auto_restart=False, check_memory=False)
            telemetry = watchdog.get_watchdog_telemetry()
        by_service = {s["service"]: s["status"] for s in telemetry["services"]}
        self.assertEqual(by_service["aiostreams"], "healthy")
        self.assertEqual(by_service["zilean"], "healthy")
        self.assertEqual(by_service["lumiere-db"], "unknown")
        self.assertEqual(by_service["anime-meta"], "unknown")
        self.assertEqual(telemetry["overall"], "healthy")


def _docker_run_side_effect(stats_stdout, inspect_stdout):
    """subprocess.run stand-in dispatching on the docker subcommand.

    "docker stats" returns the given stats table; "docker inspect" returns
    the given "project|service" label line. Any other call is a test bug.
    """

    def _run(cmd, **kwargs):
        if len(cmd) >= 2 and cmd[1] == "stats":
            return mock.Mock(returncode=0, stdout=stats_stdout, stderr="")
        if len(cmd) >= 2 and cmd[1] == "inspect":
            return mock.Mock(returncode=0, stdout=inspect_stdout, stderr="")
        raise AssertionError(f"unexpected docker call: {cmd}")

    return _run


class RestartFailureAlertTests(unittest.TestCase):
    """B13: a failed restart sends an alert (once per cooldown window)."""

    def setUp(self):
        watchdog.FAILURE_COUNTS.clear()
        watchdog.LAST_RESTART.clear()
        watchdog.PROBE_HISTORY.clear()
        watchdog.DISCORD_ALERT_HISTORY.clear()
        watchdog.THROTTLED_ALERTS_COUNT = 0
        watchdog.MEMORY_FAILURES.clear()
        watchdog.LAST_MEMORY_RESTART.clear()
        self.failing = {
            "service": "svc-a",
            "container": "svc-a",
            "url": "http://svc-a:1/",
            "expected_code": [200],
            "critical": False,
        }
        self.healthy = {
            "service": "svc-b",
            "container": "svc-b",
            "url": "http://svc-b:1/",
            "expected_code": [200],
            "critical": False,
        }

    def _run(self, restart_ok, alerts, monotonic_values=None):
        def fake_probe(endpoint):
            healthy = endpoint["service"] == "svc-b"
            return {
                "service": endpoint["service"],
                "container": endpoint["container"],
                "url": endpoint["url"],
                "healthy": healthy,
                "status": "healthy" if healthy else "unhealthy",
                "status_code": 200 if healthy else 500,
                "latency_ms": 1.0,
                "error": "" if healthy else "HTTP 500",
                "critical": False,
            }

        restarts = []
        patches = [
            mock.patch.object(
                watchdog,
                "get_service_endpoints",
                return_value=[self.failing, self.healthy],
            ),
            mock.patch.object(
                watchdog, "probe_single_endpoint", side_effect=fake_probe
            ),
            mock.patch.object(watchdog, "_container_is_managed", return_value=True),
            mock.patch.object(
                watchdog,
                "restart_container",
                side_effect=lambda c: restarts.append(c) or restart_ok,
            ),
            mock.patch.object(
                watchdog,
                "send_discord_alert",
                side_effect=lambda **k: alerts.append(k) or True,
            ),
            mock.patch.object(
                watchdog,
                "check_prowlarr_indexers",
                return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []},
            ),
            mock.patch.object(
                watchdog, "get_zilean_stats", return_value={"healthy": False, "status": "unhealthy"}
            ),
        ]
        if monotonic_values is not None:
            patches.append(
                mock.patch.object(
                    watchdog.time, "monotonic", side_effect=list(monotonic_values)
                )
            )
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            summary = watchdog.probe_all_services(
                auto_restart=True, max_failures=3, check_memory=False
            )
        return summary, restarts

    def _failed_alerts(self, alerts):
        return [a for a in alerts if "Restart Failed" in a.get("title", "")]

    def test_failed_restart_sends_one_alert(self):
        alerts = []
        for _ in range(3):
            summary, _restarts = self._run(restart_ok=False, alerts=alerts)
        failed = self._failed_alerts(alerts)
        self.assertEqual(len(failed), 1)
        self.assertIn("svc-a", failed[0]["title"])
        self.assertIn("HTTP 500", failed[0]["description"])
        self.assertEqual(summary["restarts_failed"], ["svc-a"])
        self.assertEqual(summary["restarts_triggered"], [])

    def test_failed_restart_alert_is_cooldown_limited(self):
        # Four runs inside one cooldown window: the restart is attempted
        # (and fails) once, so exactly one alert goes out.
        alerts = []
        for _ in range(4):
            self._run(restart_ok=False, alerts=alerts)
        self.assertEqual(len(self._failed_alerts(alerts)), 1)

    def test_failed_restart_alerts_again_after_cooldown(self):
        alerts = []
        # One monotonic() call per probe_all_services run: the first
        # attempt happens at t=60, the next runs are still inside the
        # 120s cooldown, and t=200 is past it.
        for t in [60.0, 60.0, 60.0, 60.0, 200.0]:
            self._run(restart_ok=False, alerts=alerts, monotonic_values=[t])
        self.assertEqual(len(self._failed_alerts(alerts)), 2)

    def test_successful_restart_sends_no_failure_alert(self):
        alerts = []
        for _ in range(3):
            summary, _restarts = self._run(restart_ok=True, alerts=alerts)
        self.assertEqual(self._failed_alerts(alerts), [])
        self.assertEqual(summary["restarts_triggered"], ["svc-a"])
        self.assertEqual(summary["restarts_failed"], [])
        triggered = [a for a in alerts if "Restart Triggered" in a.get("title", "")]
        self.assertEqual(len(triggered), 1)

    def test_memory_restart_failure_alerts_once_per_cooldown(self):
        alerts = []
        # The stats mock must also answer the inspect call the restart
        # gate makes: this container IS managed (project aio-test,
        # service aiostreams), so the restart is attempted and fails.
        run = mock.Mock(
            side_effect=_docker_run_side_effect(
                "aio-aiostreams\t99.0\n", "aio-test|aiostreams\n"
            )
        )
        with (
            mock.patch.dict(os.environ, {"COMPOSE_PROJECT_NAME": "aio-test"}),
            mock.patch.object(watchdog, "_docker_run", run),
            mock.patch.object(watchdog, "restart_container", return_value=False),
            mock.patch.object(
                watchdog,
                "send_discord_alert",
                side_effect=lambda **k: alerts.append(k) or True,
            ),
        ):
            # Three consecutive hits trigger the restart attempt (which
            # fails); the fourth run is inside the 180s cooldown.
            entries = [
                watchdog.check_memory_pressure(threshold_percent=95.0, auto_restart=True)
                for _ in range(4)
            ]
        failed = self._failed_alerts(alerts)
        self.assertEqual(len(failed), 1)
        self.assertIn("aio-aiostreams", failed[0]["title"])
        self.assertTrue(entries[2][0].get("restart_failed"))


class MemoryRestartScopeTests(unittest.TestCase):
    """check_memory_pressure only restarts containers in this Compose project.

    Regression tests for the audit finding: the daemon used to restart ANY
    container over its memory threshold. All Docker calls are mocked (the
    stats table and the inspect label line); no live Docker is needed.
    """

    PROJECT = "aio-test"

    def setUp(self):
        watchdog.MEMORY_FAILURES.clear()
        watchdog.LAST_MEMORY_RESTART.clear()
        self._env = mock.patch.dict(
            os.environ, {"COMPOSE_PROJECT_NAME": self.PROJECT}
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def tearDown(self):
        watchdog.MEMORY_FAILURES.clear()
        watchdog.LAST_MEMORY_RESTART.clear()

    def _run_pressure(self, stats_stdout, inspect_stdout):
        """Three consecutive over-threshold passes; return (entries, restarts)."""
        restarts = []
        alerts = []
        run = mock.Mock(
            side_effect=_docker_run_side_effect(stats_stdout, inspect_stdout)
        )
        with (
            mock.patch.object(watchdog, "_docker_run", run),
            mock.patch.object(
                watchdog,
                "restart_container",
                side_effect=lambda c: restarts.append(c) or True,
            ),
            mock.patch.object(
                watchdog,
                "send_discord_alert",
                side_effect=lambda **k: alerts.append(k) or True,
            ),
        ):
            entries = [
                watchdog.check_memory_pressure(
                    threshold_percent=95.0, auto_restart=True
                )
                for _ in range(3)
            ]
        return entries, restarts

    def test_unrelated_container_is_not_restarted(self):
        entries, restarts = self._run_pressure(
            "foreign-app\t99.0\n", "other-project|foreign-app\n"
        )
        self.assertEqual(restarts, [])
        self.assertTrue(entries[2][0].get("restart_skipped_unmanaged"))
        self.assertNotIn("restarted", entries[2][0])

    def test_own_project_approved_service_is_restarted(self):
        entries, restarts = self._run_pressure(
            "aio-aiostreams\t99.0\n", "aio-test|aiostreams\n"
        )
        self.assertEqual(restarts, ["aio-aiostreams"])
        self.assertTrue(entries[2][0].get("restarted"))

    def test_same_name_in_another_project_is_not_restarted(self):
        # The container NAME alone is not enough: this one is called
        # aio-aiostreams but belongs to a different Compose project.
        entries, restarts = self._run_pressure(
            "aio-aiostreams\t99.0\n", "different-project|aiostreams\n"
        )
        self.assertEqual(restarts, [])
        self.assertTrue(entries[2][0].get("restart_skipped_unmanaged"))

    def test_container_without_compose_labels_is_not_restarted(self):
        entries, restarts = self._run_pressure(
            "plain-container\t99.0\n", "<no value>|<no value>\n"
        )
        self.assertEqual(restarts, [])
        self.assertTrue(entries[2][0].get("restart_skipped_unmanaged"))


class WatchdogSecurityAndTelemetryTests(unittest.TestCase):
    def setUp(self):
        watchdog.FAILURE_COUNTS.clear()
        watchdog.LAST_RESTART.clear()
        watchdog.PROBE_HISTORY.clear()
        watchdog.DISCORD_ALERT_HISTORY.clear()
        watchdog.THROTTLED_ALERTS_COUNT = 0

    def test_probe_all_services_skips_unmanaged_container_restart(self):
        failing = {
            "service": "aiostreams",
            "container": "foreign-aiostreams",
            "url": "http://127.0.0.1:3001/api/v1/status",
            "expected_code": [200],
            "critical": True,
        }
        unhealthy = {
            "service": "aiostreams",
            "container": "foreign-aiostreams",
            "url": failing["url"],
            "healthy": False,
            "status": "unhealthy",
            "status_code": 500,
            "latency_ms": 1.0,
            "error": "HTTP 500",
            "critical": True,
        }
        with (
            mock.patch.object(watchdog, "get_service_endpoints", return_value=[failing]),
            mock.patch.object(watchdog, "probe_single_endpoint", return_value=unhealthy),
            mock.patch.object(watchdog, "_container_is_managed", return_value=False),
            mock.patch.object(watchdog, "restart_container") as restart_mock,
            mock.patch.object(watchdog, "send_discord_alert") as alert_mock,
            mock.patch.object(watchdog, "check_prowlarr_indexers", return_value={"total_indexers": 0, "healthy_indexers": 0, "degraded_indexers": []}),
            mock.patch.object(watchdog, "get_zilean_stats", return_value={"healthy": True}),
        ):
            for _ in range(3):
                summary = watchdog.probe_all_services(auto_restart=True, max_failures=3, check_memory=False)
        restart_mock.assert_not_called()
        alert_mock.assert_not_called()
        self.assertEqual(summary["restarts_triggered"], [])
        self.assertTrue(summary["services"][0].get("restart_skipped_unmanaged"))

    def test_send_discord_alert_rejects_unsafe_urls_and_blocks_redirects(self):
        for bad_url in (
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:8088/api/save-env",
            "https://evil.example/api/webhooks/1/abc",
            "http://discord.com/api/webhooks/1/abc",
        ):
            with (
                mock.patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": bad_url}),
                mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open") as open_mock,
            ):
                self.assertFalse(watchdog.send_discord_alert("Title", "Body"))
                open_mock.assert_not_called()

        valid_url = "https://discord.com/api/webhooks/123456/token_abc-1"
        ok_resp = mock.MagicMock()
        ok_resp.status = 204
        ok_resp.__enter__.return_value = ok_resp
        with (
            mock.patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": valid_url}),
            mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", return_value=ok_resp) as open_mock,
        ):
            self.assertTrue(watchdog.send_discord_alert("Title", "Body"))
            open_mock.assert_called_once()

        handler = watchdog._NoRedirectHandler()
        self.assertIsNone(
            handler.redirect_request(
                watchdog.urllib.request.Request(valid_url), None, 302, "", {}, "http://127.0.0.1:8088/"
            )
        )

    def test_get_service_endpoints_honors_port_overrides(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("PORT_AIOSTREAMS=13001\nAIO_ANIME_REPLICAS=0\n", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"PORT_AIOMETADATA": "14005", "AIO_ANIME_REPLICAS": "0"}),
                mock.patch.object(watchdog, "is_running_in_docker", return_value=False),
                mock.patch.object(watchdog, "_resolve_env_file", return_value=env_file),
            ):
                endpoints = {ep["service"]: ep["url"] for ep in watchdog.get_service_endpoints()}
        self.assertEqual(endpoints["aiostreams"], "http://127.0.0.1:13001/api/v1/status")
        self.assertEqual(endpoints["aiometadata"], "http://127.0.0.1:14005/health/live")

    def test_check_prowlarr_indexers_reads_api_key_and_port_from_env_file(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("PROWLARR_API_KEY=from-dotenv-secret\nPORT_PROWLARR=19696\n", encoding="utf-8")
            captured = []

            def fake_urlopen(req, timeout=3.5):
                captured.append((req.full_url, req.get_header("X-api-key")))
                resp = mock.MagicMock()
                payload = [{"id": 1, "name": "Nyaa"}] if req.full_url.endswith("/indexer") else []
                resp.read.return_value = json.dumps(payload).encode("utf-8")
                resp.__enter__.return_value = resp
                return resp

            with (
                mock.patch.dict(os.environ, {"PROWLARR_API_KEY": ""}, clear=False),
                mock.patch.object(watchdog, "is_running_in_docker", return_value=False),
                mock.patch.object(watchdog, "_resolve_env_file", return_value=env_file),
                mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", side_effect=fake_urlopen),
            ):
                os.environ.pop("PROWLARR_API_KEY", None)
                stats = watchdog.check_prowlarr_indexers()
        self.assertTrue(stats["reachable"])
        self.assertEqual(stats["total_indexers"], 1)
        self.assertEqual(stats["healthy_indexers"], 1)
        self.assertEqual(captured[0], ("http://127.0.0.1:19696/api/v1/indexer", "from-dotenv-secret"))

    def test_probe_history_stores_indexer_health_and_zilean_stats_for_telemetry(self):
        idx_fixture = {"total_indexers": 3, "healthy_indexers": 2, "degraded_indexers": [{"id": 9, "name": "Slow"}]}
        ep = {
            "service": "zilean",
            "container": "aio-zilean",
            "url": "http://127.0.0.1:8181/healthchecks/ping",
            "expected_code": [200],
            "critical": False,
        }
        ok_probe = {
            "service": "zilean",
            "container": "aio-zilean",
            "url": ep["url"],
            "healthy": True,
            "status": "healthy",
            "status_code": 200,
            "latency_ms": 2.0,
            "error": "",
            "critical": False,
        }
        with (
            mock.patch.object(watchdog, "get_service_endpoints", return_value=[ep]),
            mock.patch.object(watchdog, "probe_single_endpoint", return_value=ok_probe),
            mock.patch.object(watchdog, "check_prowlarr_indexers", return_value=idx_fixture) as idx_mock,
        ):
            summary = watchdog.probe_all_services(auto_restart=False, check_memory=False)
            telemetry = watchdog.get_watchdog_telemetry()
        self.assertEqual(idx_mock.call_count, 1)
        self.assertEqual(watchdog.PROBE_HISTORY[-1]["indexer_health"], idx_fixture)
        self.assertEqual(telemetry["indexer_health"], summary["indexer_health"])
        self.assertEqual(telemetry["zilean_stats"], summary["zilean_stats"])

    def test_prowlarr_check_skips_disabled_indexers(self):
        import json
        indexers_payload = json.dumps([
            {"id": 1, "name": "ActiveIdx", "enable": True},
            {"id": 2, "name": "DisabledIdx", "enable": False},
        ]).encode("utf-8")
        statuses_payload = json.dumps([
            {"indexerId": 2, "disabledTill": "2026-12-31T00:00:00Z"},
        ]).encode("utf-8")
        responses = [indexers_payload, statuses_payload]

        def fake_urlopen(_req, timeout=3.5):
            ctx = mock.MagicMock()
            ctx.__enter__.return_value.read.return_value = responses.pop(0)
            return ctx

        with (
            mock.patch.object(watchdog, "is_running_in_docker", return_value=True),
            mock.patch.object(watchdog, "get_prowlarr_api_key", return_value="test-key"),
            mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", side_effect=fake_urlopen),
        ):
            res = watchdog.check_prowlarr_indexers()
        self.assertTrue(res["reachable"])
        self.assertEqual(res["total_indexers"], 1)
        self.assertEqual(res["healthy_indexers"], 1)
        self.assertEqual(res["degraded_indexers"], [])

    def test_check_prowlarr_indexers_failure_reports_unreachable_and_sanitized_error(self):
        secret = "prow+secret/key=999"
        err = watchdog.urllib.error.URLError(f"boom {secret}")
        with (
            mock.patch.object(watchdog, "is_running_in_docker", return_value=True),
            mock.patch.object(watchdog, "get_prowlarr_api_key", return_value=secret),
            mock.patch.object(watchdog, "get_webhook_url", return_value=""),
            mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", side_effect=err) as open_mock,
            mock.patch.object(watchdog.urllib.request, "urlopen") as urlopen_mock,
        ):
            res = watchdog.check_prowlarr_indexers()
        open_mock.assert_called_once()
        urlopen_mock.assert_not_called()
        self.assertFalse(res["reachable"])
        self.assertEqual(res["total_indexers"], 0)
        self.assertEqual(res["healthy_indexers"], 0)
        self.assertEqual(res["degraded_indexers"], [])
        self.assertNotIn(secret, res["error"])
        self.assertIn("[REDACTED]", res["error"])

    def test_expected_compose_project_inspects_container_label_fallback(self):
        res_mock = mock.Mock(returncode=0, stdout="custom-aio-stack\n")
        with (
            mock.patch.dict(os.environ, {"AIO_PROJECT_NAME": "", "COMPOSE_PROJECT_NAME": ""}),
            mock.patch.object(watchdog, "is_running_in_docker", return_value=False),
            mock.patch.object(watchdog, "_env_file_value", return_value=""),
            mock.patch.object(watchdog, "_docker_run", return_value=res_mock),
        ):
            self.assertEqual(watchdog._expected_compose_project(), "custom-aio-stack")

    def test_default_watchdog_interval_bounds_and_env_file_fallback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text("WATCHDOG_INTERVAL=120\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"WATCHDOG_INTERVAL": ""}):
                self.assertEqual(watchdog.default_watchdog_interval(env_file), 120)
            with mock.patch.dict(os.environ, {"WATCHDOG_INTERVAL": "45"}):
                self.assertEqual(watchdog.default_watchdog_interval(env_file), 45)
            for bad in ("5", "3601", "abc"):
                with mock.patch.dict(os.environ, {"WATCHDOG_INTERVAL": bad}):
                    self.assertEqual(watchdog.default_watchdog_interval(env_file), 60)
                env_file.write_text(f"WATCHDOG_INTERVAL={bad}\n", encoding="utf-8")
                with mock.patch.dict(os.environ, {"WATCHDOG_INTERVAL": ""}):
                    self.assertEqual(watchdog.default_watchdog_interval(env_file), 60)

    def test_sanitize_probe_error_redacts_secrets_and_raw_exceptions(self):
        secret_hook = "https://discord.com/api/webhooks/12345/secret-token-abc"
        secret_key = "prow+secret/999="
        quoted_hook = watchdog.urllib.parse.quote(secret_hook, safe="")
        quoted_key = watchdog.urllib.parse.quote(secret_key, safe="")
        with (
            mock.patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "", "PROWLARR_API_KEY": ""}, clear=False),
            mock.patch.object(watchdog, "get_webhook_url", return_value=secret_hook),
            mock.patch.object(watchdog, "get_prowlarr_api_key", return_value=secret_key),
        ):
            ue = watchdog.urllib.error.URLError(
                f"connect failed to {secret_hook} and {quoted_hook} key={secret_key} q={quoted_key}"
            )
            sanitized = watchdog._sanitize_probe_error(ue)
            self.assertNotIn("secret-token-abc", sanitized)
            self.assertNotIn(secret_key, sanitized)
            self.assertNotIn(quoted_hook, sanitized)
            self.assertNotIn(quoted_key, sanitized)
            self.assertIn("[REDACTED]", sanitized)
            raw_exc = RuntimeError("/internal/secret/path leaked")
            self.assertEqual(watchdog._sanitize_probe_error(raw_exc), "Probe failed (RuntimeError)")

    def test_send_discord_alert_restores_throttled_count_on_failure_and_is_thread_safe(self):
        valid_url = "https://discord.com/api/webhooks/123456/token_abc-1"
        watchdog.DISCORD_ALERT_HISTORY.clear()
        watchdog.THROTTLED_ALERTS_COUNT = 2
        with (
            mock.patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": valid_url}),
            mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", side_effect=OSError("down")),
        ):
            self.assertFalse(watchdog.send_discord_alert("Title", "Body"))
        self.assertEqual(watchdog.THROTTLED_ALERTS_COUNT, 2)

        watchdog.THROTTLED_ALERTS_COUNT = 0
        barrier = threading.Barrier(4)
        results = []
        res_lock = threading.Lock()
        now_val = 1000.0

        def fake_open(_req, timeout=5):
            resp = mock.MagicMock()
            resp.status = 204
            resp.__enter__.return_value = resp
            return resp

        def worker():
            barrier.wait()
            ok = watchdog.send_discord_alert("T", "B")
            with res_lock:
                results.append(ok)

        with (
            mock.patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": valid_url}),
            mock.patch.object(watchdog.time, "monotonic", return_value=now_val),
            mock.patch.object(watchdog._NO_REDIRECT_OPENER, "open", side_effect=fake_open),
        ):
            # Seed 2 alerts already sent; concurrent calls contend on the window & throttle count
            watchdog.DISCORD_ALERT_HISTORY.extend([now_val, now_val])
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(results), 4)
        self.assertGreaterEqual(watchdog.THROTTLED_ALERTS_COUNT + sum(results), 4)

    def test_check_memory_pressure_uses_state_lock(self):
        watchdog.MEMORY_FAILURES.clear()
        watchdog.LAST_MEMORY_RESTART.clear()
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout="aio-aiostreams\t99.0\n", stderr=""))
        orig_lock = watchdog._STATE_LOCK
        entered = []

        class TrackingLock:
            def __enter__(self):
                entered.append(True)
                return orig_lock.__enter__()

            def __exit__(self, *args):
                return orig_lock.__exit__(*args)

        with (
            mock.patch.object(watchdog, "_STATE_LOCK", TrackingLock()),
            mock.patch.object(watchdog, "_docker_run", run),
        ):
            watchdog.check_memory_pressure(threshold_percent=95.0, auto_restart=False)
        self.assertTrue(entered)
        self.assertEqual(watchdog.MEMORY_FAILURES["aio-aiostreams"], 1)

    def test_is_safe_webhook_url_blocks_forbidden_resolved_ips_and_allows_offline(self):
        valid_url = "https://discord.com/api/webhooks/123456/token_abc-1"
        for bad_ip in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "0.0.0.0", "224.0.0.1", "::1", "::ffff:127.0.0.1"):
            family = socket.AF_INET6 if ":" in bad_ip else socket.AF_INET
            infos = [(family, socket.SOCK_STREAM, 0, "", (bad_ip, 443))]
            with self.subTest(bad_ip=bad_ip), mock.patch.object(watchdog.socket, "getaddrinfo", return_value=infos):
                safe, _reason = watchdog.is_safe_webhook_url(valid_url)
                self.assertFalse(safe)

        pub_infos = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("162.159.136.232", 443))]
        with mock.patch.object(watchdog.socket, "getaddrinfo", return_value=pub_infos):
            self.assertTrue(watchdog.is_safe_webhook_url(valid_url)[0])

        with mock.patch.object(watchdog.socket, "getaddrinfo", side_effect=socket.gaierror("offline")):
            self.assertTrue(watchdog.is_safe_webhook_url(valid_url)[0])

    def test_env_file_value_fallback_matches_parse_env_line(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "export FOO = 'first'\n"
                "export FOO = \"bar#baz # keep\"\n"
                "exportBAR=ignored\n"
                "  SPACED  =  'val#1'  \n"
                "NESTED = '\"quoted\"'\n"
                "UNBALANCED = my'pass\"\n",
                encoding="utf-8",
            )
            with mock.patch.object(watchdog, "parse_env_line", None):
                self.assertEqual(watchdog._env_file_value(env_file, "FOO"), "bar#baz # keep")
                self.assertEqual(watchdog._env_file_value(env_file, "BAR"), "")
                self.assertEqual(watchdog._env_file_value(env_file, "SPACED"), "val#1")
                self.assertEqual(watchdog._env_file_value(env_file, "NESTED"), '"quoted"')
                self.assertEqual(watchdog._env_file_value(env_file, "UNBALANCED"), 'my\'pass"')


if __name__ == "__main__":
    unittest.main()
