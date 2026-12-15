#!/usr/bin/env python3
"""Bounded read-only measurements for a running AIO Local installation.

Run inside aio-portal with:
    docker exec aio-portal python3 /app/tests/benchmark_system.py

Only local service endpoints and read-only Docker/profile inspection are used.
The installed providers are inventoried without returning their URLs or secrets;
provider-backed searches and metadata lookups are deliberately not run here.
"""

import argparse
from datetime import datetime, timezone
import base64
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.resources import get_stack_resources, resolve_compose_project


DEFAULT_RUNS = 3
MAX_RUNS = 10
DEFAULT_TIMEOUT = 3.0
MAX_TIMEOUT = 10.0
PROFILE_PATH = Path("/data/aiostreams/aiostreams_install.json")
PROFILE_URL = "http://aiostreams:3000/api/v1/user"
SAFE_PRESET_TYPES = {
    "aiosubtitle", "anime-tosho-new", "comet", "custom", "debridio", "easynews-search",
    "eztv", "hdhub", "knaben", "library", "mediafusion", "meteor", "neko-bt",
    "newznab", "prowlarr", "seadex", "stremthruStore", "stremthruTorz",
    "tmdb-addon", "torrent-galaxy", "torrentio", "torrents-db", "tsukihime", "zilean",
}
SAFE_SERVICE_IDS = {
    "aiostreams", "alldebrid", "altmount", "debrider", "debridlink", "easydebrid",
    "easynews", "offcloud", "pikpak", "premiumize", "putio", "realdebrid", "seedr",
    "stremio_nntp", "stremthru_newz", "torbox", "nzbdav",
}

HTTP_PROBES = (
    ("Portal", "Core", "http://portal:8088/healthz", (200,)),
    ("AIOStreams", "Core", "http://aiostreams:3000/api/v1/status", (200, 401)),
    ("Prowlarr", "Indexers", "http://prowlarr:9696/ping", (200,)),
    ("Reclassified", "Indexers", "http://flaresolverr:8191/docs", (200,)),
    ("Zilean", "Indexers", "http://zilean:8181/dmm/filtered?query=ping", (200,)),
    ("AIOMetadata", "Metadata", "http://aiometadata:4005/health/live", (200,)),
    ("Yomi Anime Meta", "Metadata", "http://anime-meta:7006/manifest.json", (200,)),
    ("Pictorium", "Metadata", "http://pictorium:8080/api/health?probe=1", (200,)),
    ("SubSense", "Subtitles", "http://subsense:3100/manifest.json", (200,)),
    ("StremThru", "Proxies", "http://stremthru:8080/v0/health", (200,)),
    ("LumiereDB", "Metadata", "http://lumiere-db:8000/health", (200,)),
)

LOCAL_SEARCH = (
    "Zilean local search",
    "Local database read; no provider or indexer request",
    "http://zilean:8181/dmm/filtered?query=benchmark",
    (200,),
)

HTTP_CONTAINER_NAMES = {
    "Portal": "aio-portal",
    "AIOStreams": "aiostreams",
    "Prowlarr": "prowlarr",
    "Reclassified": "flaresolverr",
    "Zilean": "zilean",
    "AIOMetadata": "aiometadata",
    "Yomi Anime Meta": "anime-meta",
    "Pictorium": "pictorium",
    "SubSense": "stremio-subsense",
    "StremThru": "stremthru",
    "LumiereDB": "lumiere-db",
    "Zilean local search": "zilean",
}
TCP_CONTAINER_NAMES = {
    "Shared PostgreSQL": "shared-postgres",
    "Shared Redis": "shared-redis",
}

TCP_PROBES = (
    ("Shared PostgreSQL", "Database", "shared-postgres", 5432),
    ("Shared Redis", "Cache", "shared-redis", 6379),
)


def percentile(samples, fraction):
    """Return a nearest-rank percentile, or None when no samples succeeded."""
    if not samples:
        return None
    ordered = sorted(samples)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return round(ordered[index], 2)


def _http_sample(url, timeout):
    start = time.perf_counter()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "AIO-System-Benchmark/1.0"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read(8192)
            return {
                "status_code": response.status,
                "latency_ms": (time.perf_counter() - start) * 1000,
            }
    except urllib.error.HTTPError as error:
        return {
            "status_code": error.code,
            "latency_ms": (time.perf_counter() - start) * 1000,
        }
    except Exception as error:
        return {
            "status_code": None,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "error_type": type(error).__name__,
        }


def _summarize_samples(name, category, expected_codes, samples):
    successful = [sample["latency_ms"] for sample in samples
                  if sample["status_code"] in expected_codes]
    errors = sorted({sample["error_type"] for sample in samples if sample.get("error_type")})
    codes = sorted({sample["status_code"] for sample in samples
                    if sample["status_code"] is not None})
    passed = len(successful) == len(samples)
    result = {
        "name": name,
        "category": category,
        "status": "PASS" if passed else "FAIL",
        "samples": len(samples),
        "successful_samples": len(successful),
        "http_statuses": codes,
        "median_ms": percentile(successful, 0.50),
        "p95_ms": percentile(successful, 0.95),
        "max_ms": round(max(successful), 2) if successful else None,
    }
    if errors:
        result["error_types"] = errors
    return result


def benchmark_http(name, category, url, expected_codes, runs, timeout):
    samples = [_http_sample(url, timeout) for _ in range(runs)]
    return _summarize_samples(name, category, expected_codes, samples)


def _tcp_sample(host, port, timeout, redis_ping=False):
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout) as connection:
            if redis_ping:
                connection.settimeout(timeout)
                connection.sendall(b"PING\r\n")
                response = connection.recv(128)
                if response != b"+PONG\r\n":
                    raise OSError("Redis PING rejected")
        return {"ok": True, "latency_ms": (time.perf_counter() - start) * 1000}
    except Exception as error:
        return {
            "ok": False,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "error_type": type(error).__name__,
        }


def benchmark_tcp(name, category, host, port, runs, timeout, redis_ping=False):
    samples = [_tcp_sample(host, port, timeout, redis_ping) for _ in range(runs)]
    successful = [sample["latency_ms"] for sample in samples if sample["ok"]]
    errors = sorted({sample["error_type"] for sample in samples if sample.get("error_type")})
    result = {
        "name": name,
        "category": category,
        "status": "PASS" if len(successful) == len(samples) else "FAIL",
        "samples": len(samples),
        "successful_samples": len(successful),
        "median_ms": percentile(successful, 0.50),
        "p95_ms": percentile(successful, 0.95),
        "max_ms": round(max(successful), 2) if successful else None,
    }
    if errors:
        result["error_types"] = errors
    return result


def _skipped_probe(name, category, reason):
    return {
        "name": name,
        "category": category,
        "status": "SKIP",
        "samples": 0,
        "successful_samples": 0,
        "http_statuses": [],
        "median_ms": None,
        "p95_ms": None,
        "max_ms": None,
        "reason": reason,
    }


def _is_deployed(lifecycle, container_name):
    if lifecycle.get("status") != "PASS" or not isinstance(lifecycle.get("containers"), list):
        return True
    return any(container.get("name") == container_name for container in lifecycle["containers"])


def summarize_profile(profile):
    """Extract integration coverage indicators without returning profile values."""
    user_data = profile.get("data", {}).get("userData", {})
    preset_counts = {}
    for preset in user_data.get("presets", []):
        if not isinstance(preset, dict):
            continue
        raw_type = preset.get("type")
        preset_type = raw_type if isinstance(raw_type, str) and raw_type in SAFE_PRESET_TYPES else "custom"
        enabled = bool(preset.get("enabled"))
        key = (preset_type, enabled)
        preset_counts[key] = preset_counts.get(key, 0) + 1

    presets = [
        {"type": preset_type, "enabled": enabled, "count": count}
        for (preset_type, enabled), count in sorted(preset_counts.items())
    ]
    services = []
    for service in user_data.get("services", []):
        if not isinstance(service, dict):
            continue
        credentials = service.get("credentials")
        has_credentials = isinstance(credentials, dict) and any(
            value not in (None, "", [], {}) for value in credentials.values()
        )
        services.append({
            "id": (
                service.get("id")
                if isinstance(service.get("id"), str) and service.get("id") in SAFE_SERVICE_IDS
                else "custom"
            ),
            "enabled": bool(service.get("enabled")),
            "credentials_present": has_credentials,
        })
    services.sort(key=lambda service: (service["id"], service["enabled"]))
    return {"presets": presets, "services": services}


def read_profile_inventory(timeout):
    """Read the installed AIOStreams profile once; discard all credential values."""
    start = time.perf_counter()
    try:
        install = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {
            "status": "SKIP",
            "reason": "AIOStreams installation profile is not present",
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
        }
    except (OSError, ValueError):
        return {
            "status": "SKIP",
            "reason": "AIOStreams installation profile could not be read",
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
        }

    profile_uuid = install.get("uuid")
    password = os.environ.get("ADDON_PASSWORD")
    if not isinstance(profile_uuid, str) or not profile_uuid or not password:
        return {
            "status": "SKIP",
            "reason": "AIOStreams profile credentials are not available in the portal environment",
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
        }

    credentials = base64.b64encode(f"{profile_uuid}:{password}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        PROFILE_URL,
        headers={"Authorization": f"Basic {credentials}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            profile = json.loads(response.read(4 * 1024 * 1024))
        return {
            "status": "PASS",
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
            **summarize_profile(profile),
        }
    except urllib.error.HTTPError as error:
        return {
            "status": "FAIL",
            "http_status": error.code,
            "error_type": "HTTPError",
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
        }
    except Exception as error:
        return {
            "status": "FAIL",
            "error_type": type(error).__name__,
            "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
        }


def _docker_command(args, timeout=12):
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    ).stdout


def _parse_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (AttributeError, ValueError):
        return None


def _safe_container_name(value):
    name = value.lstrip("/") if isinstance(value, str) else ""
    return name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", name) else "unknown"


def collect_container_lifecycle(now=None):
    """Read safe lifecycle fields for containers in this Compose project only."""
    project = resolve_compose_project()
    if not project or not re.fullmatch(r"[A-Za-z0-9._-]+", project):
        return {"status": "SKIP", "reason": "Compose project could not be resolved"}
    try:
        ids = _docker_command([
            "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}",
        ]).split()
        if not ids:
            return {"status": "PASS", "containers": []}
        if len(ids) > 100:
            return {"status": "SKIP", "reason": "Compose project has more than 100 containers"}
        formatted = _docker_command([
            "inspect", "--format",
            '{{.Name}}|{{.Created}}|{{json .State}}|{{.RestartCount}}',
            *ids,
        ])
    except Exception as error:
        return {"status": "FAIL", "error_type": type(error).__name__}

    observed_at = now or datetime.now(timezone.utc)
    containers = []
    for line in formatted.splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        name, created_raw, state_raw, restart_raw = parts
        try:
            state = json.loads(state_raw)
            restart_count = int(restart_raw)
        except (ValueError, TypeError):
            continue
        created = _parse_timestamp(created_raw)
        started = _parse_timestamp(state.get("StartedAt"))
        item = {
            "name": _safe_container_name(name),
            "state": state.get("Status") if state.get("Status") in {
                "created", "running", "paused", "restarting", "removing", "exited", "dead",
            } else "unknown",
            "health": (
                (state.get("Health") or {}).get("Status")
                if (state.get("Health") or {}).get("Status") in {"starting", "healthy", "unhealthy"}
                else None
            ),
            "restart_count": restart_count,
            "oom_killed": bool(state.get("OOMKilled")),
        }
        if created and started and started.year > 1:
            item["create_to_start_seconds"] = round((started - created).total_seconds(), 2)
        if started and started.year > 1 and state.get("Status") == "running":
            item["uptime_seconds"] = round((observed_at - started).total_seconds(), 2)
        containers.append(item)
    containers.sort(key=lambda item: item["name"])
    return {"status": "PASS", "containers": containers}


def collect_resources():
    try:
        snapshot = get_stack_resources(filter_aio=True)
    except Exception as error:
        return {"status": "FAIL", "error_type": type(error).__name__}
    if not snapshot.get("success"):
        return {"status": "FAIL", "error_type": "DockerStatsUnavailable"}
    return {
        "status": "PASS",
        "container_count": snapshot.get("container_count", 0),
        "total_memory_mb": snapshot.get("total_mem_mb", 0),
        "total_cpu_percent": snapshot.get("total_cpu_percent", 0),
        "host_memory_gb": snapshot.get("host_limit_gb", 0),
        "host_memory_percent": snapshot.get("host_mem_percent", 0),
        "containers": [
            {
                "name": _safe_container_name(container.get("name")),
                "cpu_percent": container.get("cpu_percent"),
                "memory_mb": container.get("mem_used_mb"),
                "memory_limit_mb": container.get("mem_limit_mb"),
                "pids": container.get("pids"),
            }
            for container in snapshot.get("containers", [])
        ],
    }


def build_report(runs=DEFAULT_RUNS, timeout=DEFAULT_TIMEOUT):
    if not 1 <= runs <= MAX_RUNS:
        raise ValueError(f"runs must be between 1 and {MAX_RUNS}")
    if not 0.1 <= timeout <= MAX_TIMEOUT:
        raise ValueError(f"timeout must be between 0.1 and {MAX_TIMEOUT} seconds")

    lifecycle = collect_container_lifecycle()
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "scope": {
            "mode": "read-only local appliance benchmark",
            "external_provider_requests": 0,
            "configuration_or_media_writes": 0,
            "limits": {
                "runs_per_probe": runs,
                "timeout_seconds": timeout,
                "http_body_bytes_read_max": 8192,
            },
            "interpretation": [
                "Create-to-start is a Docker lifecycle interval, not service-ready time.",
                "Resource values are a single Docker stats snapshot, not peak usage.",
                "Health and local search observations do not test provider-backed playback.",
                "Provider inventory is configuration coverage only; provider calls are not made.",
            ],
        },
        "probes": [],
        "container_lifecycle": lifecycle,
    }
    for name, category, url, expected in HTTP_PROBES:
        container_name = HTTP_CONTAINER_NAMES[name]
        if _is_deployed(lifecycle, container_name):
            probe = benchmark_http(name, category, url, expected, runs, timeout)
        else:
            probe = _skipped_probe(name, category, "not deployed in this Compose project")
        report["probes"].append(probe)
    for name, category, host, port in TCP_PROBES:
        if _is_deployed(lifecycle, TCP_CONTAINER_NAMES[name]):
            probe = benchmark_tcp(
                name, category, host, port, runs, timeout, redis_ping=name == "Shared Redis",
            )
        else:
            probe = _skipped_probe(name, category, "not deployed in this Compose project")
        report["probes"].append(probe)
    name, category, url, expected = LOCAL_SEARCH
    if _is_deployed(lifecycle, HTTP_CONTAINER_NAMES[name]):
        probe = benchmark_http(name, category, url, expected, runs, timeout)
    else:
        probe = _skipped_probe(name, category, "not deployed in this Compose project")
    report["probes"].append(probe)
    report["profile_inventory"] = read_profile_inventory(timeout)
    report["resources"] = collect_resources()
    return report


def format_markdown(report):
    probes = report.get("probes", [])
    counts = {
        "PASS": sum(item["status"] == "PASS" for item in probes),
        "FAIL": sum(item["status"] == "FAIL" for item in probes),
        "SKIP": sum(item["status"] == "SKIP" for item in probes),
    }
    lines = [
        "# AIO Local system benchmark",
        "",
        f"- **Captured:** {report['created_at']}",
        f"- **Scope:** {report['scope']['mode']}",
        f"- **External provider requests:** {report['scope']['external_provider_requests']}",
        f"- **Writes to configuration or media:** {report['scope']['configuration_or_media_writes']}",
        f"- **Probe outcomes:** {counts['PASS']} passed, {counts['FAIL']} failed, {counts['SKIP']} skipped",
        "",
        "## Local service probes",
        "",
        "| Service/path | Category | Result | Samples | Median (ms) | P95 (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for probe in probes:
        median = "-" if probe["median_ms"] is None else f"{probe['median_ms']:.2f}"
        p95 = "-" if probe["p95_ms"] is None else f"{probe['p95_ms']:.2f}"
        lines.append(
            f"| {probe['name']} | {probe['category']} | {probe['status']} "
            f"| {probe['successful_samples']}/{probe['samples']} | {median} | {p95} |"
        )
    lines.extend(["", "## Resource snapshot", ""])
    resources = report.get("resources", {})
    if resources.get("status") == "PASS":
        lines.extend([
            f"- Containers: {resources['container_count']}",
            f"- Aggregate memory: {resources['total_memory_mb']} MiB",
            f"- Aggregate CPU snapshot: {resources['total_cpu_percent']}%",
            f"- Host memory: {resources['host_memory_gb']} GiB",
            "",
            "| Container | CPU % | Memory (MiB) | Limit (MiB) | PIDs |",
            "| --- | ---: | ---: | ---: | ---: |",
        ])
        for container in resources.get("containers", []):
            lines.append(
                f"| {container['name']} | {container['cpu_percent']} "
                f"| {container['memory_mb']} | {container['memory_limit_mb']} | {container['pids']} |"
            )
    else:
        lines.append(f"Resource snapshot unavailable ({resources.get('error_type', resources.get('status'))}).")
    lines.extend(["", "## Container lifecycle", ""])
    lifecycle = report.get("container_lifecycle", {})
    if lifecycle.get("status") == "PASS":
        lines.extend([
            "| Container | State | Health | Restarts | Create-to-start (s) | Uptime (s) | OOM killed |",
            "| --- | --- | --- | ---: | ---: | ---: | --- |",
        ])
        for container in lifecycle.get("containers", []):
            create_to_start = container.get("create_to_start_seconds", "-")
            uptime = container.get("uptime_seconds", "-")
            lines.append(
                f"| {container['name']} | {container.get('state') or '-'} "
                f"| {container.get('health') or '-'} | {container['restart_count']} "
                f"| {create_to_start} | {uptime} | {container['oom_killed']} |"
            )
    else:
        lines.append(
            f"Container lifecycle unavailable ({lifecycle.get('reason', lifecycle.get('error_type', 'unknown'))})."
        )
    lines.extend(["", "## Configured source inventory", ""])
    inventory = report.get("profile_inventory", {})
    if inventory.get("status") == "PASS":
        lines.append(f"Read-only profile inventory ({inventory['elapsed_ms']:.2f} ms); values and URLs omitted.")
        lines.extend(["", "### Preset types", "", "| Type | Enabled | Count |", "| --- | --- | ---: |"])
        for preset in inventory.get("presets", []):
            lines.append(f"| {preset['type']} | {preset['enabled']} | {preset['count']} |")
        lines.extend(["", "### Provider services", "", "| Service | Enabled | Credentials present |", "| --- | --- | --- |"])
        for service in inventory.get("services", []):
            lines.append(
                f"| {service['id']} | {service['enabled']} | {service['credentials_present']} |"
            )
    else:
        lines.append(f"Not available: {inventory.get('reason', inventory.get('error_type', 'unknown')).replace('|', '/').replace(chr(10), ' ')}.")
    lines.extend([
        "",
        "## Limitations",
        "",
        "This run only probes local services and reads the installed profile. It does not "
        "call public scrapers, metadata APIs, subtitles, indexers, debrid, Usenet, or "
        "playback providers. Provider inventory is not evidence that a provider search "
        "succeeded. Docker create-to-start and the current resource snapshot are not "
        "cold-start or peak-load measurements.",
        "",
    ])
    return "\n".join(lines)


def write_report(report, output_dir):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    json_path = output / f"system-benchmark-{stamp}.json"
    markdown_path = output / f"system-benchmark-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    markdown_path.write_text(format_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS,
                        help=f"local samples per probe (1..{MAX_RUNS}; default {DEFAULT_RUNS})")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"local probe timeout seconds (0.1..{MAX_TIMEOUT:g}; default {DEFAULT_TIMEOUT:g})")
    parser.add_argument("--output-dir", default="/data/benchmark-reports",
                        help="report directory (default: /data/benchmark-reports in the portal data volume)")
    args = parser.parse_args(argv)
    try:
        report = build_report(args.runs, args.timeout)
        json_path, markdown_path = write_report(report, args.output_dir)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(format_markdown(report))
    print(f"\nMachine-readable report: {json_path}")
    print(f"Human-readable report: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
