#!/usr/bin/env python3
"""
AIO Local Stack Self-Healing Watchdog Daemon
===========================================
Monitors health endpoints across all services in the AIOStreams self-hosted stack.
When an unresponsive or hung service is detected (exceeding consecutive failure thresholds),
the watchdog automatically triggers a container restart and dispatches rich status alerts
via Discord Webhook (if DISCORD_WEBHOOK_URL is configured).

Can be executed as:
  • Single-pass probe:  python tools/watchdog.py --check-once
  • Background daemon:   python tools/watchdog.py --daemon --interval 60
  • Telemetry provider: Imported by portal_server.py for live dashboard health stats
"""

import argparse
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _docker_run(args, timeout=10):
    """Run one docker command.

    Host mode (systemd service, single-pass probe) runs the CLI directly.
    Inside the portal container the command travels through the Compose
    controller instead, because the portal has no Docker socket of its own.
    """
    try:
        from tools import docker_transport
    except ImportError:
        import docker_transport
    return docker_transport.run(args, timeout=timeout)


try:
    from init.service_inventory import (
        HEALTH_PROBES,
        LEGACY_COMPOSE_PROFILES_KEY,
        MANAGED_SERVICES,
        SERVICE_CONTAINERS,
        SERVICE_PORT_MAP,
        is_service_active,
    )
except ImportError:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    try:
        from init.service_inventory import (
            HEALTH_PROBES,
            LEGACY_COMPOSE_PROFILES_KEY,
            MANAGED_SERVICES,
            SERVICE_CONTAINERS,
            SERVICE_PORT_MAP,
            is_service_active,
        )
    except ImportError:
        HEALTH_PROBES = None
        LEGACY_COMPOSE_PROFILES_KEY = "COMPOSE_" + "PROFILES"
        MANAGED_SERVICES = None
        SERVICE_CONTAINERS = None
        SERVICE_PORT_MAP = None
        is_service_active = None


try:
    from tools.env_secrets import parse_env_line
except ImportError:
    # Standalone runs without the repo root on sys.path (the init import
    # above inserts it when reachable); without the shared parser the
    # single-key lookups below fall back to the previous inline split.
    parse_env_line = None


def _env_file_value(env_file, key):
    """Read one key from a .env file with the shared parser.

    Returns "" when the file is missing, unreadable, or lacks the key.
    """
    if not env_file.is_file():
        return ""
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except Exception:
        return ""
    found = ""
    for line in lines:
        if parse_env_line is not None:
            parsed = parse_env_line(line)
            if parsed is not None and parsed[0] == key:
                found = parsed[1]
        else:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            raw_key, raw_value = stripped.split("=", 1)
            raw_key = re.sub(r"^export(?:\s+|$)", "", raw_key.strip())
            if raw_key == key:
                val = raw_value.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                found = val
    return found


def is_running_in_docker() -> bool:
    """Detect whether this process is running inside a Docker container."""
    return Path("/.dockerenv").is_file() or os.environ.get("IN_DOCKER") == "1"


# Probe order for get_service_endpoints(). The first seven keep the
# historical order so dashboard/telemetry output is unchanged for them;
# the services the watchdog previously never probed are appended.
_WATCHDOG_PROBE_ORDER = (
    "aiostreams",
    "transcoder",
    "aiometadata",
    "bttrsubs",
    "zilean",
    "prowlarr",
    "flaresolverr",
    "pictorium",
    "lumiere-db",
    "yomi",
    "anime-meta",
)


def _resolve_env_file(in_docker: bool | None = None) -> Path:
    if in_docker is None:
        in_docker = is_running_in_docker()
    if in_docker:
        docker_env = Path("/data/.env")
        if docker_env.is_file():
            return docker_env
    cwd_env = Path.cwd() / ".env"
    if cwd_env.is_file():
        return cwd_env
    return Path(__file__).resolve().parent.parent / ".env"


def _resolve_port_override(env_var: str, default_port: int, env_file: Path) -> int:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        raw = _env_file_value(env_file, env_var).strip()
    if raw:
        try:
            port = int(raw)
            if 1 <= port <= 65535:
                return port
        except (TypeError, ValueError):
            pass
    return default_port


def get_service_endpoints() -> list:
    """Return endpoint probe configurations for all active stack services."""
    in_docker = is_running_in_docker()
    env_file = _resolve_env_file(in_docker)

    env_map = {}
    for key in ("AIO_ANIME_REPLICAS", "AIO_TUNNEL_REPLICAS", "CLOUDFLARE_TUNNEL_TOKEN"):
        val = _env_file_value(env_file, key)
        if val is None or val == "":
            val = os.environ.get(key, "")
        if val:
            env_map[key] = val
    if "AIO_ANIME_REPLICAS" not in env_map:
        legacy_val = os.environ.get(LEGACY_COMPOSE_PROFILES_KEY)
        if legacy_val is None or legacy_val == "":
            legacy_val = _env_file_value(env_file, LEGACY_COMPOSE_PROFILES_KEY)
        if legacy_val:
            env_map[LEGACY_COMPOSE_PROFILES_KEY] = legacy_val

    if HEALTH_PROBES is None or SERVICE_PORT_MAP is None:
        raise RuntimeError(
            "init.service_inventory is unavailable; the watchdog cannot "
            "derive its probe endpoints without the canonical inventory."
        )

    # Probe order preserves the historical order for the original seven
    # services; the four services the watchdog previously missed are
    # appended. Endpoints are derived from the canonical HEALTH_PROBES
    # table and SERVICE_PORT_MAP — do not hardcode URLs here.
    # In-Docker: internal DNS host + container port. Host: loopback +
    # published host port (honoring PORT_* overrides); skipped when not host-exposed.
    candidates = []
    for service in _WATCHDOG_PROBE_ORDER:
        probe = HEALTH_PROBES[service]
        container_port, default_host_port, env_var = SERVICE_PORT_MAP[service]
        container = (SERVICE_CONTAINERS or {}).get(service, service)
        if in_docker:
            url = f"http://{service}:{container_port}{probe['path']}"
        else:
            if not probe["host_exposed"]:
                continue
            host_port = _resolve_port_override(env_var, default_host_port, env_file)
            url = f"http://127.0.0.1:{host_port}{probe['path']}"
        candidates.append({
            "service": service,
            "container": container,
            "url": url,
            "expected_code": list(probe["expected_code"]),
            "critical": probe["critical"],
        })

    if is_service_active:
        return [c for c in candidates if is_service_active(c["service"], env_map)]
    return candidates


# State tracking across checks
_STATE_LOCK = threading.RLock()
FAILURE_COUNTS = {}
LAST_RESTART = {}
PROBE_HISTORY = []
MAX_HISTORY = 30
MEMORY_FAILURES = {}
LAST_MEMORY_RESTART = {}
DISCORD_ALERT_HISTORY = []
MAX_ALERTS_PER_WINDOW = 3
ALERT_WINDOW_SECONDS = 60
THROTTLED_ALERTS_COUNT = 0


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _is_forbidden_webhook_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None and _is_forbidden_webhook_ip(mapped):
        return True
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def is_safe_webhook_url(url_str: str) -> tuple[bool, str]:
    """Accept only HTTPS Discord webhook endpoints, never arbitrary outbound targets."""
    if not isinstance(url_str, str) or not url_str or any(ord(c) <= 32 for c in url_str):
        return False, "Invalid Discord webhook URL"
    try:
        parsed = urllib.parse.urlsplit(url_str)
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or host not in ("discord.com", "discordapp.com")
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            return False, "Use an HTTPS Discord webhook URL from Discord server settings"
        if not re.fullmatch(r"/api(?:/v[0-9]+)?/webhooks/[0-9]+/[A-Za-z0-9_-]+", parsed.path):
            return False, "Invalid Discord webhook endpoint"
    except ValueError:
        return False, "Invalid Discord webhook URL"
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        infos = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_forbidden_webhook_ip(resolved_ip):
            return False, "Discord webhook host resolved to a forbidden IP address"
    return True, ""


def get_webhook_url() -> str:
    """Read DISCORD_WEBHOOK_URL from environment or .env file."""
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if url:
        return url
    return _env_file_value(_resolve_env_file(), "DISCORD_WEBHOOK_URL")


def get_prowlarr_api_key(env_file: Path = None) -> str:
    """Resolve the Prowlarr API key: environment, then the project .env.

    Installs generate a unique PROWLARR_API_KEY into .env. A host-run watchdog does
    not have it in its process environment, so the .env lookup matters; there is
    deliberately no hardcoded fallback — a wrong published default only made
    the indexer probe fail with 401 and silently report zero indexers. Mirrors
    how get_webhook_url() already consults .env.
    """
    key = os.environ.get("PROWLARR_API_KEY", "").strip()
    if key:
        return key
    target_env = env_file if env_file is not None else _resolve_env_file()
    return _env_file_value(target_env, "PROWLARR_API_KEY").strip()


def send_discord_alert(title: str, description: str, color: int = 0x3498DB, fields: list = None) -> bool:
    """Send an embed notification to Discord Webhook with storm throttling."""
    global THROTTLED_ALERTS_COUNT
    webhook_url = get_webhook_url()
    if not webhook_url:
        return False
    safe, err = is_safe_webhook_url(webhook_url)
    if not safe:
        print(f"  [!] Skipping unsafe Discord webhook URL: {err}", file=sys.stderr)
        return False

    now = time.monotonic()
    with _STATE_LOCK:
        # Prune alerts older than the sliding window
        while DISCORD_ALERT_HISTORY and (now - DISCORD_ALERT_HISTORY[0]) > ALERT_WINDOW_SECONDS:
            DISCORD_ALERT_HISTORY.pop(0)

        if len(DISCORD_ALERT_HISTORY) >= MAX_ALERTS_PER_WINDOW:
            THROTTLED_ALERTS_COUNT += 1
            return False

        fields_list = list(fields) if fields else []
        suppressed = THROTTLED_ALERTS_COUNT
        if suppressed > 0:
            fields_list.append({
                "name": "Alert Storm Throttling",
                "value": f"{suppressed} intermediate alert(s) were suppressed during rapid-fire activity.",
                "inline": False
            })
            THROTTLED_ALERTS_COUNT = 0

    try:
        embed = {
            "title": title,
            "description": description,
            "color": color,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "footer": {"text": "AIO Local Watchdog • Self-Healing System"}
        }
        if fields_list:
            embed["fields"] = fields_list
        payload = {"embeds": [embed]}
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "AIO-Watchdog/2.0"
            }
        )
        with _NO_REDIRECT_OPENER.open(req, timeout=5) as resp:
            if resp.status in (200, 204):
                with _STATE_LOCK:
                    DISCORD_ALERT_HISTORY.append(now)
                return True
            if suppressed > 0:
                with _STATE_LOCK:
                    THROTTLED_ALERTS_COUNT += suppressed
            return False
    except Exception as e:
        if suppressed > 0:
            with _STATE_LOCK:
                THROTTLED_ALERTS_COUNT += suppressed
        err_text = str(e).replace(webhook_url, "[REDACTED]") if webhook_url else str(e)
        print(f"  [!] Failed to deliver Discord webhook: {err_text}", file=sys.stderr)
        return False


def _sanitize_probe_error(err: Exception) -> str:
    """Return a bounded, secret-free error summary for probe results."""
    webhook = get_webhook_url()
    prowlarr_key = get_prowlarr_api_key()
    if isinstance(err, urllib.error.URLError):
        raw = str(err.reason) if hasattr(err, "reason") else type(err).__name__
    else:
        raw = f"Probe failed ({type(err).__name__})"
    if webhook:
        raw = raw.replace(webhook, "[REDACTED]")
        quoted_webhook = urllib.parse.quote(webhook, safe="")
        if quoted_webhook != webhook:
            raw = raw.replace(quoted_webhook, "[REDACTED]")
    if prowlarr_key and len(prowlarr_key) >= 4:
        raw = raw.replace(prowlarr_key, "[REDACTED]")
        quoted_key = urllib.parse.quote(prowlarr_key, safe="")
        if quoted_key != prowlarr_key:
            raw = raw.replace(quoted_key, "[REDACTED]")
    raw = re.sub(r"([?&](?:api[_-]?key|apikey|token|secret|password|key)=)[^&\s]+", r"\1[REDACTED]", raw, flags=re.I)
    return raw[:240]


def probe_single_endpoint(endpoint: dict, timeout: float = 3.5) -> dict:
    """Probe a single service endpoint and return latency and health status.

    Every result carries an explicit "status": "healthy" (an expected code
    was received), "unhealthy" (wrong code, timeout, or connection
    failure), or — for services the watchdog never probed this pass —
    "unknown" (see probe_all_services(), which reports those separately
    under "unknown_services"). The "healthy" boolean is kept so existing
    consumers keep working; "status" is the authoritative reading.
    """
    url = endpoint["url"]
    expected = endpoint["expected_code"]
    if isinstance(expected, int):
        expected = [expected]

    start_time = time.monotonic()
    status_code = 0
    error_msg = ""
    healthy = False

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AIO-Watchdog/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.status
            healthy = status_code in expected
    except urllib.error.HTTPError as he:
        status_code = he.code
        healthy = status_code in expected
        if not healthy:
            error_msg = f"HTTP {he.code}"
    except urllib.error.URLError as ue:
        error_msg = _sanitize_probe_error(ue)
    except Exception as e:
        error_msg = _sanitize_probe_error(e)

    elapsed_ms = round((time.monotonic() - start_time) * 1000.0, 1)

    return {
        "service": endpoint["service"],
        "container": endpoint["container"],
        "url": url,
        "healthy": healthy,
        "status": "healthy" if healthy else "unhealthy",
        "status_code": status_code,
        "latency_ms": elapsed_ms,
        "error": error_msg,
        "critical": endpoint.get("critical", False)
    }


def _expected_compose_project() -> str:
    """Compose project the watchdog's stack belongs to.

    Resolution mirrors how the stack itself names it: AIO_PROJECT_NAME
    or COMPOSE_PROJECT_NAME from the environment, then from the project
    .env, else the project directory's basename (Compose's default when
    no project name is set — the daemon runs with WorkingDirectory set
    to the project directory, so this is the stack's project).
    """
    for key in ("AIO_PROJECT_NAME", "COMPOSE_PROJECT_NAME"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
        if is_running_in_docker():
            env_file = Path("/data/.env")
        else:
            env_file = Path.cwd() / ".env"
            if not env_file.is_file():
                env_file = Path(__file__).resolve().parent.parent / ".env"
        val = _env_file_value(env_file, key).strip()
        if val:
            return val
    try:
        res = _docker_run(
            [
                "docker", "ps", "--filter", "label=com.docker.compose.service=aiostreams",
                "--format", '{{ .Label "com.docker.compose.project" }}',
            ],
            timeout=5,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                candidate = line.strip()
                if candidate:
                    return candidate
    except Exception:
        pass
    return Path.cwd().name


def _approved_compose_services() -> set:
    """Compose service names the watchdog may restart (the stack's inventory)."""
    if MANAGED_SERVICES:
        return set(MANAGED_SERVICES)
    return set(_WATCHDOG_PROBE_ORDER)


def _container_is_managed(container_name: str) -> bool:
    """True when a container belongs to this stack.

    The container's Compose labels must say so: com.docker.compose.project
    matches the expected project AND com.docker.compose.service is an
    approved stack service. Fail closed — any inspect failure, missing
    labels, or mismatch means "not managed", so the watchdog never
    restarts a container it cannot positively identify as its own.
    """
    try:
        res = _docker_run(
            [
                "docker", "inspect", "--format",
                '{{ index .Config.Labels "com.docker.compose.project" }}|'
                '{{ index .Config.Labels "com.docker.compose.service" }}',
                container_name,
            ],
            timeout=10,
        )
    except Exception:
        return False
    if res.returncode != 0:
        return False
    out = res.stdout.strip()
    if "|" not in out:
        return False
    project, service = out.split("|", 1)
    project = project.strip()
    service = service.strip()
    if not project or not service:
        return False
    if project != _expected_compose_project():
        return False
    return service in _approved_compose_services()


def check_memory_pressure(threshold_percent: float = 95.0, auto_restart: bool = False, cooldown_sec: int = 180) -> list:
    """Check running containers for sustained memory pressure and optionally restart."""
    alerts = []
    now = time.monotonic()
    try:
        res = _docker_run(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemPerc}}"],
            timeout=10
        )
        if res.returncode != 0:
            return []
        for line in res.stdout.strip().splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            name, perc_str = parts[0].strip(), parts[1].strip().rstrip("%")
            try:
                perc = float(perc_str)
            except ValueError:
                continue
            if perc >= threshold_percent:
                with _STATE_LOCK:
                    hits = MEMORY_FAILURES.get(name, 0) + 1
                    MEMORY_FAILURES[name] = hits
                    should_attempt = False
                    if auto_restart and hits >= 3:
                        last_r = LAST_MEMORY_RESTART.get(name)
                        if last_r is None or now - last_r >= cooldown_sec:
                            LAST_MEMORY_RESTART[name] = now
                            MEMORY_FAILURES[name] = 0
                            should_attempt = True
                entry = {"container": name, "mem_percent": perc, "consecutive_hits": hits}
                if should_attempt:
                    if not _container_is_managed(name):
                        # Never restart a container the watchdog cannot
                        # positively identify as its own: another
                        # project's container (or a plain `docker run`
                        # container) that happens to share the host must
                        # not be touched. The pressure is still recorded
                        # in the entry; the hit count is reset and the
                        # skip is rate-limited by the same cooldown as a
                        # restart attempt, so this logs at most once per
                        # cooldown window. No Discord alert: a skip is
                        # the safe outcome, not a failure.
                        entry["restart_skipped_unmanaged"] = True
                        print(
                            f"  [!] Skipping memory restart for unmanaged container {name} "
                            f"({perc}% memory): not in Compose project "
                            f"'{_expected_compose_project()}' or not an approved service.",
                            flush=True,
                        )
                    else:
                        restarted = restart_container(name)
                        if restarted:
                            entry["restarted"] = True
                            send_discord_alert(
                                title=f"⚠️ AIO Watchdog: Memory Limit Restart ({name})",
                                description=f"Container `{name}` sustained {perc}% memory usage for {hits} consecutive checks.\nAutomatic restart executed to relieve memory pressure.",
                                color=0xE74C3C,
                                fields=[
                                    {"name": "Container", "value": name, "inline": True},
                                    {"name": "RAM Usage", "value": f"{perc}%", "inline": True}
                                ]
                            )
                        else:
                            # A failed restart used to be silent: the entry
                            # recorded nothing and no alert went out, so a
                            # container stuck over its memory limit looked
                            # like any other pressure alert. Alert once per
                            # restart attempt; attempts are already gated by
                            # the LAST_MEMORY_RESTART cooldown above, and
                            # send_discord_alert adds its own storm throttle.
                            entry["restart_failed"] = True
                            send_discord_alert(
                                title=f"⚠️ AIO Watchdog: Memory Limit Restart Failed ({name})",
                                description=f"Container `{name}` sustained {perc}% memory usage for {hits} consecutive checks, but the automatic restart did not succeed.\nThe container may still be over its memory limit — check it manually.",
                                color=0xE74C3C,
                                fields=[
                                    {"name": "Container", "value": name, "inline": True},
                                    {"name": "RAM Usage", "value": f"{perc}%", "inline": True}
                                ]
                            )
                alerts.append(entry)
            else:
                with _STATE_LOCK:
                    MEMORY_FAILURES[name] = 0
    except Exception:
        pass
    return alerts


def check_prowlarr_indexers() -> dict:
    """Probe Prowlarr indexer inventory and identify degraded or rate-limited indexers."""
    in_docker = is_running_in_docker()
    env_file = _resolve_env_file(in_docker)
    if in_docker:
        prowlarr_base = "http://prowlarr:9696"
    else:
        _, default_port, env_var = (SERVICE_PORT_MAP or {}).get("prowlarr", (9696, 9696, "PORT_PROWLARR"))
        host_port = _resolve_port_override(env_var, default_port, env_file)
        prowlarr_base = f"http://127.0.0.1:{host_port}"
    api_key = get_prowlarr_api_key(env_file)
    headers = {"X-Api-Key": api_key, "User-Agent": "AIO-Watchdog/2.0"}

    try:
        req_idx = urllib.request.Request(f"{prowlarr_base}/api/v1/indexer", headers=headers)
        with _NO_REDIRECT_OPENER.open(req_idx, timeout=3.5) as r:
            indexers = json.loads(r.read().decode("utf-8"))
            id_to_name = {
                idx["id"]: idx.get("name", f"Indexer #{idx['id']}")
                for idx in indexers
                if isinstance(idx, dict) and "id" in idx and idx.get("enable", True) is not False
            }

        req_st = urllib.request.Request(f"{prowlarr_base}/api/v1/indexerstatus", headers=headers)
        with _NO_REDIRECT_OPENER.open(req_st, timeout=3.5) as r:
            statuses = json.loads(r.read().decode("utf-8"))
            degraded = []
            for s in statuses:
                if isinstance(s, dict) and s.get("disabledTill") and s.get("indexerId") in id_to_name:
                    degraded.append({
                        "id": s.get("indexerId"),
                        "name": id_to_name.get(s.get("indexerId"), f"Indexer #{s.get('indexerId')}"),
                        "disabled_till": s.get("disabledTill")
                    })
            return {
                "reachable": True,
                "total_indexers": len(id_to_name),
                "healthy_indexers": len(id_to_name) - len(degraded),
                "degraded_indexers": degraded
            }
    except Exception as e:
        return {
            "reachable": False,
            "total_indexers": 0,
            "healthy_indexers": 0,
            "degraded_indexers": [],
            "error": _sanitize_probe_error(e),
        }


def get_zilean_stats() -> dict:
    """Probe Zilean DMM hash search engine and report latency and status."""
    in_docker = is_running_in_docker()
    env_file = _resolve_env_file(in_docker)
    if in_docker:
        zilean_base = "http://zilean:8181"
    else:
        _, default_port, env_var = (SERVICE_PORT_MAP or {}).get("zilean", (8181, 8181, "PORT_ZILEAN"))
        host_port = _resolve_port_override(env_var, default_port, env_file)
        zilean_base = f"http://127.0.0.1:{host_port}"
    start = time.monotonic()
    try:
        req = urllib.request.Request(f"{zilean_base}/dmm/filtered?query=ping", headers={"User-Agent": "AIO-Watchdog/2.0"})
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            elapsed = round((time.monotonic() - start) * 1000.0, 1)
            return {
                "healthy": resp.status == 200,
                "status": "healthy" if resp.status == 200 else "unhealthy",
                "status_code": resp.status,
                "latency_ms": elapsed,
                "engine": "DMM Hash Search (Active)"
            }
    except Exception as e:
        elapsed = round((time.monotonic() - start) * 1000.0, 1)
        return {
            "healthy": False,
            "status": "unhealthy",
            "status_code": 0,
            "latency_ms": elapsed,
            "error": _sanitize_probe_error(e),
            "engine": "DMM Hash Search"
        }


def restart_container(container_name: str) -> bool:
    """Trigger a docker container restart."""
    try:
        res = _docker_run(["docker", "restart", container_name], timeout=30)
        return res.returncode == 0
    except Exception as e:
        print(f"  [!] Error restarting container {container_name}: {type(e).__name__}", file=sys.stderr)
        return False


def probe_all_services(auto_restart: bool = False, max_failures: int = 3, cooldown_sec: int = 120, check_memory: bool = True, mem_threshold: float = 95.0) -> dict:
    """Run a full check pass across all service endpoints and handle self-healing."""
    endpoints = get_service_endpoints()
    results = []
    total_healthy = 0
    restarts_triggered = []
    restarts_failed = []
    recovered = []
    now = time.monotonic()

    for ep in endpoints:
        probe = probe_single_endpoint(ep)
        svc = probe["service"]
        cnt = probe["container"]

        if probe["status"] == "healthy":
            total_healthy += 1
            with _STATE_LOCK:
                prev_failures = FAILURE_COUNTS.get(svc, 0)
                FAILURE_COUNTS[svc] = 0
            if prev_failures >= max_failures:
                # Was previously marked failing, now recovered!
                recovered.append(svc)
                send_discord_alert(
                    title=f"✅ AIO Watchdog Recovery: {svc}",
                    description=f"Service `{svc}` ({cnt}) has recovered and is now responding normally.",
                    color=0x2ECC71,
                    fields=[
                        {"name": "Endpoint", "value": probe["url"], "inline": True},
                        {"name": "Latency", "value": f"{probe['latency_ms']} ms", "inline": True}
                    ]
                )
        else:
            with _STATE_LOCK:
                failures = FAILURE_COUNTS.get(svc, 0) + 1
                FAILURE_COUNTS[svc] = failures
            probe["failures"] = failures

            if auto_restart and failures >= max_failures:
                with _STATE_LOCK:
                    last_r = LAST_RESTART.get(cnt)
                    can_restart = last_r is None or now - last_r >= cooldown_sec
                    if can_restart:
                        LAST_RESTART[cnt] = now
                if can_restart:
                    if not _container_is_managed(cnt):
                        probe["restart_skipped_unmanaged"] = True
                        print(
                            f"  [!] Skipping service restart for unmanaged container {cnt} "
                            f"(service '{svc}'): not in Compose project "
                            f"'{_expected_compose_project()}' or not an approved service.",
                            flush=True,
                        )
                    else:
                        print(f"  [!] Triggering self-healing restart for {cnt} (failed {failures} checks)...", flush=True)
                        restarted = restart_container(cnt)
                        if restarted:
                            restarts_triggered.append(cnt)
                            send_discord_alert(
                                title=f"⚠️ AIO Watchdog Alert: Restart Triggered ({svc})",
                                description=f"Service `{svc}` failed {failures} consecutive health probes.\nAutomatic restart executed successfully.",
                                color=0xE67E22,
                                fields=[
                                    {"name": "Container", "value": cnt, "inline": True},
                                    {"name": "Error", "value": probe["error"] or "Timeout", "inline": True},
                                    {"name": "Consecutive Failures", "value": str(failures), "inline": True}
                                ]
                            )
                        else:
                            # A failed restart used to be silent: no alert, no
                            # record, so a container the watchdog could not
                            # restart looked like any other degraded service.
                            # Alert once per restart attempt; attempts are
                            # already gated by the LAST_RESTART cooldown above
                            # (one attempt per cooldown window per container),
                            # and send_discord_alert adds its own storm
                            # throttle, so a flapping service cannot spam the
                            # webhook.
                            restarts_failed.append(cnt)
                            send_discord_alert(
                                title=f"⚠️ AIO Watchdog Alert: Restart Failed ({svc})",
                                description=f"Service `{svc}` ({cnt}) failed {failures} consecutive health probes, but the automatic restart did not succeed.\nLast error: {probe['error'] or 'Timeout'}",
                                color=0xE74C3C,
                                fields=[
                                    {"name": "Container", "value": cnt, "inline": True},
                                    {"name": "Error", "value": probe["error"] or "Timeout", "inline": True},
                                    {"name": "Consecutive Failures", "value": str(failures), "inline": True}
                                ]
                            )
                else:
                    remaining = int(cooldown_sec - (now - last_r))
                    probe["cooldown_remaining_sec"] = remaining

        results.append(probe)

    # Services in the inventory that were not probed this pass — not
    # host-exposed in host mode, or inactive for the active Compose
    # profile. Their health is unknown to the watchdog, not healthy and
    # not failed; report them explicitly instead of leaving them absent.
    probed_services = {p["service"] for p in results}
    unknown_services = [
        {"service": service, "status": "unknown"}
        for service in _WATCHDOG_PROBE_ORDER
        if service not in probed_services
    ]

    mem_alerts = check_memory_pressure(threshold_percent=mem_threshold, auto_restart=auto_restart) if check_memory else []
    prowlarr_idx = check_prowlarr_indexers()
    zilean_probe = next((p for p in results if p.get("service") == "zilean"), None)
    if zilean_probe is not None:
        zilean_stats = {
            "healthy": zilean_probe.get("status") == "healthy",
            "status": zilean_probe.get("status", "unknown"),
            "message": "Zilean DMM cache responding" if zilean_probe.get("status") == "healthy" else (zilean_probe.get("error") or "Non-200 response")
        }
    else:
        zilean_stats = get_zilean_stats()

    timestamp = datetime.now(timezone.utc).isoformat()
    summary = {
        "timestamp": timestamp,
        "total_services": len(endpoints),
        "healthy_count": total_healthy,
        "unhealthy_count": len(endpoints) - total_healthy,
        "overall_status": "healthy" if total_healthy == len(endpoints) else "degraded",
        "restarts_triggered": restarts_triggered,
        "restarts_failed": restarts_failed,
        "recovered": recovered,
        "services": results,
        "unknown_services": unknown_services,
        "memory_alerts": mem_alerts,
        "indexer_health": prowlarr_idx,
        "zilean_stats": zilean_stats
    }

    with _STATE_LOCK:
        PROBE_HISTORY.append({
            "timestamp": timestamp,
            "healthy_count": total_healthy,
            "total_services": len(endpoints),
            "restarts_triggered": len(restarts_triggered),
            "restarts_failed": len(restarts_failed),
            "services": [{"service": p["service"], "status": p["status"]} for p in results],
            "unknown_services": [u["service"] for u in unknown_services],
            "indexer_health": prowlarr_idx,
            "zilean_stats": zilean_stats,
        })
        if len(PROBE_HISTORY) > MAX_HISTORY:
            PROBE_HISTORY.pop(0)

    return summary


def get_watchdog_telemetry() -> dict:
    """Retrieve summarized watchdog telemetry for the portal.

    "services" covers every inventoried service with its last-known
    status: probed services carry their last probe status
    ("healthy"/"unhealthy"), services never probed carry "unknown", so a
    consumer can tell "never probed" apart from "probed and failing".
    With no probe history at all the overall reading is "unknown", not
    "degraded" — 0/0 healthy is an absence of data, not a failure.
    """
    with _STATE_LOCK:
        history_snapshot = list(PROBE_HISTORY)
        failure_snapshot = dict(FAILURE_COUNTS)
    latest = history_snapshot[-1] if history_snapshot else None
    if latest is not None:
        probed = {s["service"]: s["status"] for s in latest.get("services", [])}
        services = [
            {"service": service, "status": probed.get(service, "unknown")}
            for service in _WATCHDOG_PROBE_ORDER
        ]
        overall = (
            "healthy"
            if latest["healthy_count"] == latest["total_services"]
            else "degraded"
        )
    else:
        services = [
            {"service": service, "status": "unknown"}
            for service in _WATCHDOG_PROBE_ORDER
        ]
        overall = "unknown"
    indexer_health = latest.get("indexer_health") if latest is not None else None
    if indexer_health is None:
        indexer_health = check_prowlarr_indexers()
    zilean_stats = latest.get("zilean_stats") if latest is not None else None
    if zilean_stats is None:
        zilean_stats = get_zilean_stats()
    return {
        "status": "active",
        "last_probe": latest["timestamp"] if latest else None,
        "healthy_count": latest["healthy_count"] if latest else 0,
        "total_services": latest["total_services"] if latest else 0,
        "overall": overall,
        "services": services,
        "failure_counts": failure_snapshot,
        "indexer_health": indexer_health,
        "zilean_stats": zilean_stats,
        "history": history_snapshot
    }


def default_watchdog_interval(env_file: Path = None) -> int:
    """Resolve the default watchdog probe interval from WATCHDOG_INTERVAL (10-3600s, default 60)."""
    raw = os.environ.get("WATCHDOG_INTERVAL", "").strip()
    if not raw:
        raw = _env_file_value(env_file or _resolve_env_file(), "WATCHDOG_INTERVAL").strip()
    if raw:
        try:
            val = int(raw)
            if 10 <= val <= 3600:
                return val
        except (TypeError, ValueError):
            pass
    return 60


def run_daemon(interval: int = None, max_failures: int = 3, auto_restart: bool = True, mem_threshold: float = 95.0):
    """Run watchdog loop indefinitely."""
    if interval is None:
        interval = default_watchdog_interval()
    else:
        interval = max(10, min(3600, int(interval)))
    print(f"\n=========================================================================")
    print(f"  AIO Local Self-Healing Watchdog Daemon Active")
    print(f"=========================================================================")
    print(f"  Interval       : Every {interval} seconds")
    print(f"  Failure Threshold: {max_failures} consecutive checks before restart")
    print(f"  Auto-Restart   : {'Enabled' if auto_restart else 'Disabled'}")
    webhook = get_webhook_url()
    print(f"  Discord Alerts : {'Configured' if webhook else 'Not configured (set DISCORD_WEBHOOK_URL in .env)'}")
    print(f"=========================================================================\n")

    try:
        while True:
            summary = probe_all_services(auto_restart=auto_restart, max_failures=max_failures, mem_threshold=mem_threshold)
            status_sym = "✓" if summary["overall_status"] == "healthy" else "!"
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [{status_sym}] Checked {summary['total_services']} services: {summary['healthy_count']} healthy, {summary['unhealthy_count']} degraded.")
            if summary["restarts_triggered"]:
                print(f"    -> Self-healing restarted: {', '.join(summary['restarts_triggered'])}")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[i] Watchdog daemon stopped by user.")


def main():
    parser = argparse.ArgumentParser(description="AIO Local Stack Self-Healing Watchdog Daemon")
    parser.add_argument("--check-once", "--probe", action="store_true", help="Run a single health probe pass and exit")
    parser.add_argument("--daemon", action="store_true", help="Run continuously in background daemon loop")
    parser.add_argument("--interval", type=int, default=None, help="Check interval in seconds for daemon mode (default: WATCHDOG_INTERVAL or 60)")
    parser.add_argument("--max-failures", type=int, default=3, help="Consecutive failures before restart (default: 3)")
    parser.add_argument("--mem-threshold", type=float, default=95.0, help="Memory percentage threshold for auto-restart (default: 95.0)")
    parser.add_argument("--no-restart", action="store_true", help="Disable automatic container restarts")
    parser.add_argument("--json", action="store_true", help="Output results in JSON format")

    args = parser.parse_args()

    if args.daemon:
        run_daemon(interval=args.interval, max_failures=args.max_failures, auto_restart=not args.no_restart, mem_threshold=args.mem_threshold)
    else:
        summary = probe_all_services(auto_restart=not args.no_restart, max_failures=args.max_failures, mem_threshold=args.mem_threshold)
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print("\n=========================================================================")
            print(f"  AIO Local Stack Health & Self-Healing Probe ({summary['timestamp'][:19]})")
            print("=========================================================================")
            header = f"{'SERVICE':<16} {'STATUS':<10} {'LATENCY':<12} {'HTTP':<8} {'ENDPOINT'}"
            print(header)
            print("-" * 75)
            for s in summary["services"]:
                status_str = "✓ HEALTHY" if s["status"] == "healthy" else "✗ DEGRADED"
                code_str = str(s["status_code"]) if s["status_code"] else "ERR"
                lat_str = f"{s['latency_ms']} ms"
                print(f"{s['service']:<16} {status_str:<10} {lat_str:<12} {code_str:<8} {s['url']}")
                if s["error"]:
                    print(f"    ↳ Error: {s['error']}")
            if summary["unknown_services"]:
                print(f"UNKNOWN: {', '.join(u['service'] for u in summary['unknown_services'])} (not probed this pass)")
            print("=" * 75)
            print(f"SUMMARY: {summary['healthy_count']} / {summary['total_services']} services operational ({summary['overall_status'].upper()})\n")


if __name__ == "__main__":
    main()
