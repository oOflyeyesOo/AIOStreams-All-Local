import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit


SPEC = importlib.util.spec_from_file_location(
    "benchmark_system", Path(__file__).with_name("benchmark_system.py")
)
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


class SystemBenchmarkTests(unittest.TestCase):
    def test_percentiles_use_nearest_rank_and_handle_empty_samples(self):
        self.assertEqual(benchmark.percentile([5, 1, 3, 2, 4], 0.5), 3)
        self.assertEqual(benchmark.percentile([5, 1, 3, 2, 4], 0.95), 5)
        self.assertIsNone(benchmark.percentile([], 0.5))

    def test_profile_summary_never_returns_credentials_or_urls(self):
        secret = "fixture-secret-not-for-reports"
        profile = {
            "data": {
                "userData": {
                    "presets": [
                        {"type": "torrentio", "enabled": True, "instanceId": secret,
                         "options": {"manifestUrl": f"https://host.invalid/{secret}"}},
                        {"type": secret, "enabled": False},
                        {"type": "zilean", "enabled": False},
                    ],
                    "services": [
                        {"id": "premiumize", "enabled": True,
                         "credentials": {"apiKey": secret}},
                        {"id": secret, "enabled": False},
                    ],
                },
            },
        }

        result = benchmark.summarize_profile(profile)
        serialized = json.dumps(result)
        self.assertIn("torrentio", serialized)
        self.assertIn("premiumize", serialized)
        self.assertIn('"credentials_present": true', serialized)
        self.assertNotIn(secret, serialized)
        self.assertNotIn("host.invalid", serialized)

    def test_default_report_only_targets_local_services(self):
        with patch.object(benchmark, "benchmark_http", return_value={"status": "PASS"}) as http, \
             patch.object(benchmark, "benchmark_tcp", return_value={"status": "PASS"}), \
             patch.object(benchmark, "read_profile_inventory", return_value={"status": "SKIP"}), \
             patch.object(benchmark, "collect_container_lifecycle", return_value={"status": "SKIP"}), \
             patch.object(benchmark, "collect_resources", return_value={"status": "SKIP"}):
            report = benchmark.build_report(runs=1)

        allowed_hosts = {
            "portal", "aiostreams", "prowlarr", "flaresolverr", "zilean",
            "aiometadata", "anime-meta", "pictorium", "subsense",
            "stremthru", "lumiere-db",
        }
        requested_hosts = {
            urlsplit(call.args[2]).hostname for call in http.call_args_list
        }
        self.assertTrue(requested_hosts.issubset(allowed_hosts))
        self.assertEqual(report["scope"]["external_provider_requests"], 0)
        self.assertEqual(report["scope"]["configuration_or_media_writes"], 0)

    def test_services_outside_the_selected_compose_profile_are_skipped(self):
        lifecycle = {
            "status": "PASS",
            "containers": [{"name": "aio-portal", "state": "running"}],
        }
        with patch.object(benchmark, "benchmark_http", return_value={"status": "PASS"}) as http, \
             patch.object(benchmark, "benchmark_tcp", return_value={"status": "PASS"}), \
             patch.object(benchmark, "read_profile_inventory", return_value={"status": "SKIP"}), \
             patch.object(benchmark, "collect_container_lifecycle", return_value=lifecycle), \
             patch.object(benchmark, "collect_resources", return_value={"status": "SKIP"}):
            report = benchmark.build_report(runs=1)

        self.assertEqual(http.call_count, 1)
        skipped = [probe["name"] for probe in report["probes"] if probe["status"] == "SKIP"]
        self.assertIn("Yomi Anime Meta", skipped)
        self.assertIn("Shared Redis", skipped)
        self.assertIn("Zilean local search", skipped)

    def test_lifecycle_snapshot_reports_container_start_and_uptime_without_config(self):
        state = {
            "Status": "running",
            "StartedAt": "2026-01-01T00:00:05Z",
            "Health": {"Status": "healthy"},
            "RestartCount": 1,
            "OOMKilled": False,
        }
        with patch.object(benchmark, "resolve_compose_project", return_value="fixture-project"), \
             patch.object(benchmark, "_docker_command", side_effect=[
                 "fixture-id\n",
                 "/aiostreams|2025-12-31T23:59:50Z|" + json.dumps(state) + "|1\n",
             ]) as command:
            result = benchmark.collect_container_lifecycle(
                datetime(2026, 1, 1, 0, 0, 10, tzinfo=timezone.utc)
            )

        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["containers"][0]["create_to_start_seconds"], 15.0)
        self.assertEqual(result["containers"][0]["uptime_seconds"], 5.0)
        self.assertNotIn("Config.Env", command.call_args_list[1].args[0][3])

    def test_resource_snapshot_contains_metrics_only(self):
        with patch.object(benchmark, "get_stack_resources", return_value={
            "success": True,
            "container_count": 1,
            "total_mem_mb": 10,
            "total_cpu_percent": 2,
            "host_limit_gb": 8,
            "host_mem_percent": 1,
            "containers": [{
                "name": "aiostreams",
                "cpu_percent": 2,
                "mem_used_mb": 10,
                "mem_limit_mb": 100,
                "pids": 4,
                "mem_raw": "private-value",
                "net_io": "private-value",
            }],
        }):
            result = benchmark.collect_resources()

        serialized = json.dumps(result)
        self.assertEqual(result["status"], "PASS")
        self.assertNotIn("private-value", serialized)

    def test_profile_inventory_scrubs_values_from_live_profile_response(self):
        secret = "profile-api-key-secret"
        profile = {
            "data": {
                "userData": {
                    "presets": [
                        {"type": "prowlarr", "enabled": True,
                         "options": {"manifestUrl": f"https://private.invalid/{secret}"}},
                    ],
                    "services": [
                        {"id": "realdebrid", "enabled": True,
                         "credentials": {"apiKey": secret}},
                    ],
                },
            },
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _limit):
                return json.dumps(profile).encode()

        with tempfile.TemporaryDirectory() as directory:
            install_path = Path(directory) / "install.json"
            install_path.write_text(json.dumps({"uuid": "fixture-profile"}), encoding="utf-8")
            with patch.object(benchmark, "PROFILE_PATH", install_path), \
                 patch.dict("os.environ", {"ADDON_PASSWORD": "fixture-password"}), \
                 patch.object(benchmark.urllib.request, "urlopen", return_value=FakeResponse()):
                result = benchmark.read_profile_inventory(timeout=1)

        serialized = json.dumps(result)
        self.assertEqual(result["status"], "PASS")
        self.assertIn("prowlarr", serialized)
        self.assertNotIn(secret, serialized)
        self.assertNotIn("private.invalid", serialized)
        self.assertNotIn("fixture-password", serialized)

    def test_report_writer_creates_json_and_markdown_without_raw_urls(self):
        report = {
            "created_at": "2026-01-01T00:00:00+00:00",
            "scope": {
                "mode": "read-only local appliance benchmark",
                "external_provider_requests": 0,
                "configuration_or_media_writes": 0,
            },
            "probes": [{
                "name": "Fixture",
                "category": "Local",
                "status": "PASS",
                "samples": 1,
                "successful_samples": 1,
                "median_ms": 1.2,
                "p95_ms": 1.2,
            }],
            "resources": {"status": "SKIP"},
            "profile_inventory": {"status": "SKIP", "reason": "not installed"},
        }
        with tempfile.TemporaryDirectory() as directory:
            json_path, markdown_path = benchmark.write_report(report, directory)
            saved = json.loads(json_path.read_text(encoding="utf-8"))
            markdown = markdown_path.read_text(encoding="utf-8")

        self.assertEqual(saved, report)
        self.assertIn("Local service probes", markdown)
        self.assertNotIn("http://", markdown)

    def test_run_bounds_reject_unbounded_sample_counts(self):
        with self.assertRaises(ValueError):
            benchmark.build_report(runs=benchmark.MAX_RUNS + 1)


if __name__ == "__main__":
    unittest.main()
