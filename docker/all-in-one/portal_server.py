#!/usr/bin/env python3
"""
AIOStreams All-In-One Built-in Appliance Web Server & Management API
Listens on port 8088 to serve the Landing Page (index.html), Dashboard,
Templates, and an API for saving configuration directly into /app/.env.
"""
import http.server
import socketserver
import os
import sys
import json
import ast
import copy
import base64
import binascii
import urllib.parse
import urllib.request
import urllib.error
import subprocess
import hmac
import pathlib
import posixpath
from pathlib import Path
from datetime import datetime, timezone
import shutil
import time
import re
import tempfile
import threading
import ipaddress
import socket
import sqlite3
import http.client
import math
import html
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict, deque

# Ensure unbuffered logging
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(line_buffering=True)

PORT = int(os.environ.get("PORTAL_PORT", "8088"))
def _parse_proxy_port(raw_value):
    text = str(raw_value or "").strip()
    if not text:
        return None
    try:
        port = int(text)
    except (ValueError, TypeError):
        return None
    if 1 <= port <= 65535 and port != PORT:
        return port
    return None
PROXY_PORT = _parse_proxy_port(os.environ.get("PORTAL_PROXY_PORT", ""))
_HUD_BRIDGE_JS = b"""(function(){
  if (window.parent === window) return;
  var prev = null;
  function bufAhead(v){
    try {
      var t = v.currentTime, b = v.buffered;
      for (var i = 0; i < b.length; i++) {
        if (t >= b.start(i) && t <= b.end(i)) return b.end(i) - t;
      }
    } catch (_) {}
    return null;
  }
  setInterval(function(){
    var v = document.querySelector('video');
    if (!v) {
      prev = null;
      window.parent.postMessage({type:'aio-hud-stats', active:false}, '*');
      return;
    }
    var fps = '', dropped = null;
    try {
      var q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : null;
      if (q) {
        dropped = Number(q.droppedVideoFrames || 0);
        var now = Date.now();
        if (prev && q.totalVideoFrames > prev.frames && !v.paused) {
          var dt = (now - prev.at) / 1000;
          if (dt >= 0.5) fps = Math.round((q.totalVideoFrames - prev.frames) / dt) + ' fps';
        }
        prev = {frames: q.totalVideoFrames, at: now};
      }
    } catch (_) {}
    var ahead = bufAhead(v);
    var src = String(v.currentSrc || v.src || '');
    window.parent.postMessage({
      type: 'aio-hud-stats',
      active: true,
      width: Number(v.videoWidth || 0),
      height: Number(v.videoHeight || 0),
      fps: fps,
      dropped: dropped,
      bufferAhead: ahead,
      delivery: src.indexOf('blob:') === 0 ? 'MSE / Adaptive' : (src.indexOf('.m3u8') !== -1 ? 'HLS adaptive' : (src ? 'Direct file' : ''))
    }, '*');
  }, 1000);
})();
"""
repo_root_cand = str(Path(__file__).resolve().parents[2])
WEB_ROOT = os.environ.get("WEB_ROOT") or (repo_root_cand if os.path.isfile(os.path.join(repo_root_cand, "docker-compose.yml")) else "/app")
ENV_PATH = os.path.realpath(os.path.join(WEB_ROOT, ".env"))
ENV_EXAMPLE_PATH = os.path.join(WEB_ROOT, ".env.example")
APP_VERSION = os.environ.get("APP_VERSION", "1.6.0")
if WEB_ROOT not in sys.path:
    sys.path.insert(0, WEB_ROOT)
from init.service_inventory import (
    INFRA_SERVICES,
    INTEGRATIONS,
    LEGACY_COMPOSE_PROFILES_KEY,
    derive_replica_flags,
    is_service_active,
    migrate_compose_profiles,
    validate_legacy_profiles,
)
from tools.usenet_config import EXTRA_SOURCES, extra_sources, form_updates, public_settings, credential, _public_nzb_url, validate_external_host
from tools.metadata_config import prepare_metadata_template, request_metadata, MetadataRequestError
ENV_LOCK = threading.RLock()
SETUP_LOCK = threading.Lock()
SETUP_TIMEOUT_SECONDS = 300
SETUP_JOB = {"status": "idle", "step": "Ready to configure", "logs": deque(maxlen=80), "exit_code": None}
AUTH_FAILURES = {}
AUTH_LOCK = threading.Lock()
AUTH_FAILURE_WINDOW = 60
AUTH_FAILURE_LIMIT = 10



def _log_aiostreams_install_read_failure(path, error):
    """Report an install-record read failure without leaking profile values."""
    print(
        f"[PORTAL] Could not read AIOSTREAMS install record at {path} "
        f"({type(error).__name__}, errno={getattr(error, 'errno', None)}); "
        "treating the provisioned profile identity as unavailable.",
        flush=True,
    )


def _read_aiostreams_install_info(candidates):
    """Return the first complete install record among candidates ({} if none).

    Missing files are skipped silently (not every candidate location
    exists in every deployment), but any other failure to read a
    candidate that was attempted -- permission denied above all -- is
    logged with only the path and exception type/errno, never values.
    """
    install_info = {}
    seen = set()
    for candidate in candidates:
        resolved = os.path.realpath(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            with open(candidate, "r", encoding="utf-8") as stream:
                data = json.load(stream)
        except FileNotFoundError:
            continue
        except Exception as error:
            _log_aiostreams_install_read_failure(candidate, error)
            continue
        if not isinstance(data, dict):
            _log_aiostreams_install_read_failure(candidate, TypeError("install record is not an object"))
            continue
        encrypted = data.get("encrypted_password") or data.get("encryptedPassword")
        if data.get("uuid") and encrypted:
            return data
        if not install_info:
            install_info = data
    return install_info


_PROTECTED_PROCESS_ENV_EXACT = {
    "PORTAL_AUTH_REQUIRED", "AIOSTREAMS_URL", "AIOMETADATA_URL",
    "PROWLARR_URL", "FLARESOLVERR_URL", "ZILEAN_URL",
    "DOCKER_HOST", "COMPOSE_CONTROL_SOCKET", "WEB_ROOT",
    "PORTAL_PORT", "AIO_STARTUP_ONLY", "PATH", "HOME", "TMPDIR", "TEMP", "TMP",
}
_PROTECTED_PROCESS_ENV_PREFIXES = ("PYTHON", "LD_")

ALLOWED_SAVE_ENV_KEYS = {
    "BASE_URL", "AIOMETADATA_HOST", "AIOMETADATA_TEMPLATE",
    "AIO_ANIME_REPLICAS", "AIO_TUNNEL_REPLICAS", LEGACY_COMPOSE_PROFILES_KEY,
    "PORT_PORTAL", "PORT_AIOSTREAMS", "PORT_AIOMETADATA", "PORT_BTTRSUBS",
    "STREAMING_MODE", "BACKUP_SCHEDULE", "ADDON_PASSWORD", "TZ",
    "ENABLE_ANIME_SOURCES", "ENABLE_TORRENTIO", "TORRENTIO_URL", "ENABLE_DMM",
    "ZILEAN_ENABLE_SCRAPING", "ZILEAN_SCRAPE_SCHEDULE", "ZILEAN_BATCH_SIZE", "ZILEAN_THREADS", "ZILEAN_GC_SERVER",
    "ZILEAN_CPU_LIMIT", "ZILEAN_CPU_SHARES", "ZILEAN_USE_LUCENE", "BUILTIN_DEFAULT_ZILEAN_TIMEOUT",
    "ENABLE_REMUXDB", "JELLYFIN_ENABLED", "JELLYFIN_PIN_SIGN_IN",
    "AIO_PRECACHE_NEXT_EPISODE", "AIO_PRECACHE_FAILOVER",
    "AIO_AUTO_REMOVE_DOWNLOADS", "AIO_PRELOAD_STREAMS", "AIO_AUTOPLAY_METHOD",
    "AIO_ARE_YOU_STILL_THERE", "AIO_AYST_EPISODES", "AIO_AYST_COOLDOWN_MINUTES",
    "AIO_RESULT_LIMIT_GLOBAL", "AIO_RESULT_LIMIT_RESOLUTION", "AIO_PREFERRED_RESOLUTION",
    "AIO_PROWLARR_FALLBACK_THRESHOLD",
    "AIO_LIVE_TV_ENABLED", "AIO_LIVE_TV_M3U_URL", "AIO_LIVE_TV_XMLTV_URL",
    "AIO_LIVE_TV_XTREAM_SERVER", "AIO_LIVE_TV_XTREAM_USERNAME", "AIO_LIVE_TV_XTREAM_PASSWORD",
    "DISCORD_WEBHOOK_URL",
    "CLOUDFLARE_TUNNEL_TOKEN", "CLOUDFLARE_ZONE_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ORIGIN_URL",
    "TMDB_API_KEY", "TVDB_API_KEY", "FANART_API_KEY", "MDBLIST_API_KEY", "GEMINI_API_KEY", "RPDB_API_KEY",
    "REALDEBRID_API_KEY", "TORBOX_API_KEY", "PREMIUMIZE_API_KEY", "ALLDEBRID_API_KEY",
    "DEBRIDLINK_API_KEY", "EASYDEBRID_API_KEY", "OFFCLOUD_API_KEY", "SEEDR_API_KEY",
    "EASYNEWS_USER", "EASYNEWS_PASSWORD",
    "TRAKT_CLIENT_ID", "TRAKT_CLIENT_SECRET", "SIMKL_CLIENT_ID", "SIMKL_CLIENT_SECRET",
    "ANILIST_CLIENT_ID", "ANILIST_CLIENT_SECRET", "ANILIST_TOKEN",
    "SUBDL_API_KEY", "SUBSOURCE_API_KEY", "WYZIE_API_KEY", "OPENSUBTITLES_API_KEY",
    "BTTRSUBS_MANIFEST_URL",
    "MEDIA_INFO_PROBE", "MEDIA_INFO_PROBE_ON", "BTTRSUBS_PUBLIC_URL", "CACHE_WARMUP_ON_STARTUP",
    "STREAM_CACHE_TTL", "PIPELINE_CACHE_TTL", "PICTORIUM_QUALITY_SOURCE", "LUMIERE_SUGGEST_ENABLED",
    "TRANSCODER_HWACCEL", "TRANSCODER_PREFERRED_LANG", "TRANSCODER_MAX_BITRATE", "TRANSCODER_MAX_HEIGHT", "TRANSCODER_CACHE_MB",
    "PORT_PICTORIUM", "SCRAPER_TIMEOUT_MS", "AIO_ROOT_REDIRECT_TO_PLAYER",
    "LUMIERE_SEARCH_RESULT_LIMIT", "LUMIERE_SEARCH_TIMEOUT_MS", "LUMIERE_SEARCH_TTL_SECONDS", "LUMIERE_SUGGEST_TIMEOUT_MS",
    "ETL_POLL_INTERVAL", "ETL_REBUILD_WINDOW", "BACKUP_KEEP_LAST", "WATCHDOG_INTERVAL",
    "PROWLARR_EXTRA_INDEXERS", "FLARESOLVERR_LOG_LEVEL", "JIKAN_API_BASE",
    "YOMI_INDEXER_ENABLED", "YOMI_PUBLIC_URL", "YOMI_ADMIN_TOKEN", "YOMI_TMDB_TOKEN",
    "PORT_YOMI", "PORT_ANIME_META", "BYPASSARR_HTTP_PROBE_FIRST", "PORT_FLARESOLVERR",
    "ZILEAN_MEM_LIMIT", "FLARESOLVERR_MEM_LIMIT", "AIOMETADATA_MEM_LIMIT",
    "AIOSTREAMS_MEM_LIMIT", "POSTGRES_MEM_LIMIT", "PICTORIUM_MEM_LIMIT",
    "PROWLARR_MEM_LIMIT", "BTTRSUBS_MEM_LIMIT", "YOMI_MEM_LIMIT",
    "LUMIERE_MEM_LIMIT", "REDIS_MEM_LIMIT",
    "USENET_ENABLED", "USENET_HOST", "USENET_PORT", "USENET_USER", "USENET_PASS",
    "USENET_CONNECTIONS", "USENET_SSL", "USENET_PRIORITY", "USENET_PAR2_REBUILD",
    "USENET_EXTRA_SERVERS", "USENET_EXTRA_INDEXERS",
    "NZB_INDEXER_URL", "NZB_INDEXER_API_KEY",
}

# Passwords refused at save time even when they match the character policy.
COMMON_PASSWORDS = {
    "password", "password123", "password1234", "password12345",
    "admin", "administrator", "adminpassword", "changeme", "changeme123",
    "letmein", "letmein123", "qwerty123", "qwerty12345",
    "12345678", "123456789", "1234567890", "12345678910",
    "testpassword", "test-password", "secretpassword", "supersecretkey",
    "aiostreams", "aiostreams123", "aiolocal", "localstack",
}


def _is_protected_process_env(key):
    return key in _PROTECTED_PROCESS_ENV_EXACT or str(key).startswith(_PROTECTED_PROCESS_ENV_PREFIXES)


def _is_trusted_proxy_ip(ip_str):
    peer = (ip_str or "").strip().split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    raw_trusted = os.environ.get("PORTAL_TRUSTED_PROXIES") or read_saved_env().get("PORTAL_TRUSTED_PROXIES", "")
    for entry in str(raw_trusted).split(","):
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            if ip in ipaddress.ip_network(candidate, strict=False):
                return True
        except ValueError:
            continue
    return False


def _normalize_request_path(raw_path):
    """Canonicalize an HTTP request path for routing and authorization checks."""
    unquoted = urllib.parse.unquote(raw_path or "/")
    if any(ord(c) < 32 or ord(c) == 127 for c in unquoted):
        return unquoted
    collapsed = re.sub(r"/+", "/", unquoted)
    norm = posixpath.normpath(collapsed)
    if not norm.startswith("/"):
        norm = "/" + norm
    if collapsed.endswith("/") and norm != "/":
        norm += "/"
    return norm


def redact_log_text(output):
    """Mask configured secrets, credentials, and stremio/query tokens in log output."""
    if not isinstance(output, str):
        output = str(output)
    env_values = dict(os.environ)
    saved_values = read_saved_env()
    private = {
        value
        for source in (env_values, saved_values)
        for key, value in source.items()
        if value and re.search(r'KEY|PASS|TOKEN|SECRET|ENCRYPTED|MANIFEST_URL|WEBHOOK', key)
    }
    for cred_key in (
        'USENET_USER',
        'USENET_PASS',
        'AIO_LIVE_TV_M3U_URL',
        'AIO_LIVE_TV_XMLTV_URL',
        'AIO_LIVE_TV_XTREAM_USERNAME',
        'DISCORD_WEBHOOK_URL',
        'TORRENTIO_URL',
        'AIO_LIVE_TV_XTREAM_PASSWORD',
        'AIO_LIVE_TV_XTREAM_URL',
        'NZB_INDEXER_URL',
    ):
        for source in (env_values, saved_values):
            try:
                private.add(credential(source, cred_key))
            except ValueError:
                pass
    # Decoded *_B64 payloads (e.g. usenet passwords) also leak raw.
    for source in (env_values, saved_values):
        for _key, _value in source.items():
            if _value and _key.endswith('_B64'):
                try:
                    private.add(base64.b64decode(_value).decode('utf-8', 'replace'))
                except Exception:
                    pass
    for field, secret in EXTRA_SOURCES.items():
        for source in (env_values, saved_values):
            try:
                rows = extra_sources(source, field)
            except ValueError:
                continue
            for row in rows:
                if isinstance(row, dict):
                    private.add(row.get(secret, ''))
    # Run structured redaction before raw secret replacement so short secrets
    # (e.g. a value equal to "token") cannot mangle parameter names before
    # their values are masked.
    output = re.sub(r'(/(?:stremio|jellyfin)/)[^/\s"\'?#)]+/[^/\s"\'?#)]+', r'\1[REDACTED]', output)
    output = re.sub(r'([?&](?:api[_-]?key|apikey|access[_-]?key|access[_-]?token|secret|auth|token|password|passwd|pwd|pass|key|sig|signature)=)[^&\s"\'#)]+', r'\1[REDACTED]', output, flags=re.I)
    output = re.sub(r'(Authorization\s*:\s*(?:Bearer|Basic)\s+)[^\s"\',;)]+', r'\1[REDACTED]', output, flags=re.I)
    output = re.sub(r'(X-Api-Key\s*:\s*)[^\s"\',;)]+', r'\1[REDACTED]', output, flags=re.I)
    output = re.sub(r'(Cookie\s*:\s*)[^\r\n"\')]+', r'\1[REDACTED]', output, flags=re.I)
    for value in sorted(filter(None, private), key=len, reverse=True):
        if len(value) >= 4:
            output = output.replace(value, '[REDACTED]').replace(urllib.parse.quote(value, safe=''), '[REDACTED]')
    return output


def redact_setup_snapshot(snapshot):
    """Return a copy of setup_snapshot() with any logged secrets redacted."""
    if not isinstance(snapshot, dict):
        return snapshot
    logs = snapshot.get("logs")
    if isinstance(logs, list):
        return {**snapshot, "logs": [redact_log_text(line) for line in logs]}
    return snapshot


def validate_zilean_and_tz_updates(updates):
    """Validate Zilean tuning and timezone environment updates in place."""
    if "ZILEAN_SCRAPE_SCHEDULE" in updates:
        sched = updates["ZILEAN_SCRAPE_SCHEDULE"].strip()
        if sched:
            fields = sched.split()
            if len(fields) != 5 or any(not re.fullmatch(r"[0-9*,/-]+", f) for f in fields):
                raise ValueError("ZILEAN_SCRAPE_SCHEDULE must be a 5-field cron expression")
    if "ZILEAN_BATCH_SIZE" in updates and updates["ZILEAN_BATCH_SIZE"].strip():
        try:
            batch = int(updates["ZILEAN_BATCH_SIZE"].strip())
        except ValueError as exc:
            raise ValueError("ZILEAN_BATCH_SIZE must be between 100 and 20000") from exc
        if batch < 100 or batch > 20000:
            raise ValueError("ZILEAN_BATCH_SIZE must be between 100 and 20000")
        updates["ZILEAN_BATCH_SIZE"] = str(batch)
    if "ZILEAN_THREADS" in updates and updates["ZILEAN_THREADS"].strip():
        try:
            threads = int(updates["ZILEAN_THREADS"].strip())
        except ValueError as exc:
            raise ValueError("ZILEAN_THREADS must be between 1 and 16") from exc
        if threads < 1 or threads > 16:
            raise ValueError("ZILEAN_THREADS must be between 1 and 16")
        updates["ZILEAN_THREADS"] = str(threads)
    if "ZILEAN_GC_SERVER" in updates and updates["ZILEAN_GC_SERVER"].strip():
        gc_val = updates["ZILEAN_GC_SERVER"].strip()
        if gc_val not in ("0", "1"):
            raise ValueError("ZILEAN_GC_SERVER must be 0 or 1")
        updates["ZILEAN_GC_SERVER"] = gc_val
    if "ZILEAN_CPU_LIMIT" in updates and str(updates["ZILEAN_CPU_LIMIT"]).strip():
        try:
            cpu_lim = float(str(updates["ZILEAN_CPU_LIMIT"]).strip())
        except ValueError as exc:
            raise ValueError("ZILEAN_CPU_LIMIT must be between 0.25 and 16.0") from exc
        if not math.isfinite(cpu_lim) or cpu_lim < 0.25 or cpu_lim > 16.0:
            raise ValueError("ZILEAN_CPU_LIMIT must be between 0.25 and 16.0")
        updates["ZILEAN_CPU_LIMIT"] = f"{cpu_lim:g}"
    if "ZILEAN_CPU_SHARES" in updates and str(updates["ZILEAN_CPU_SHARES"]).strip():
        try:
            shares = int(str(updates["ZILEAN_CPU_SHARES"]).strip())
        except ValueError as exc:
            raise ValueError("ZILEAN_CPU_SHARES must be between 16 and 10240") from exc
        if shares < 16 or shares > 10240:
            raise ValueError("ZILEAN_CPU_SHARES must be between 16 and 10240")
        updates["ZILEAN_CPU_SHARES"] = str(shares)
    if "BUILTIN_DEFAULT_ZILEAN_TIMEOUT" in updates and str(updates["BUILTIN_DEFAULT_ZILEAN_TIMEOUT"]).strip():
        try:
            z_to = int(str(updates["BUILTIN_DEFAULT_ZILEAN_TIMEOUT"]).strip())
        except ValueError as exc:
            raise ValueError("BUILTIN_DEFAULT_ZILEAN_TIMEOUT must be between 500 and 60000") from exc
        if z_to < 500 or z_to > 60000:
            raise ValueError("BUILTIN_DEFAULT_ZILEAN_TIMEOUT must be between 500 and 60000")
        updates["BUILTIN_DEFAULT_ZILEAN_TIMEOUT"] = str(z_to)
    if "TZ" in updates and updates["TZ"].strip():
        tz_val = updates["TZ"].strip()
        if not re.fullmatch(r"[A-Za-z0-9_/+.-]{1,64}", tz_val):
            raise ValueError("Invalid TZ timezone")
        updates["TZ"] = tz_val


_BOOL_ENV_KEYS = (
    "ENABLE_TORRENTIO", "ENABLE_DMM", "ZILEAN_ENABLE_SCRAPING", "ENABLE_REMUXDB",
    "JELLYFIN_ENABLED", "JELLYFIN_PIN_SIGN_IN", "AIO_PRECACHE_NEXT_EPISODE",
    "AIO_AUTO_REMOVE_DOWNLOADS", "AIO_PRELOAD_STREAMS", "AIO_ARE_YOU_STILL_THERE",
    "AIO_PRECACHE_FAILOVER", "AIO_LIVE_TV_ENABLED", "USENET_PAR2_REBUILD",
    "MEDIA_INFO_PROBE", "CACHE_WARMUP_ON_STARTUP", "LUMIERE_SUGGEST_ENABLED",
    "AIO_ROOT_REDIRECT_TO_PLAYER", "ZILEAN_USE_LUCENE",
    "YOMI_INDEXER_ENABLED", "BYPASSARR_HTTP_PROBE_FIRST",
)
_LIVE_TV_URL_KEYS = ("AIO_LIVE_TV_M3U_URL", "AIO_LIVE_TV_XMLTV_URL", "AIO_LIVE_TV_XTREAM_SERVER")
_POSITIVE_INT_ENV_KEYS = (
    "AIO_AYST_EPISODES", "AIO_AYST_COOLDOWN_MINUTES",
    "AIO_RESULT_LIMIT_GLOBAL", "AIO_RESULT_LIMIT_RESOLUTION",
    "AIO_PROWLARR_FALLBACK_THRESHOLD",
    "STREAM_CACHE_TTL", "PIPELINE_CACHE_TTL",
    "SCRAPER_TIMEOUT_MS", "LUMIERE_SEARCH_RESULT_LIMIT",
    "LUMIERE_SEARCH_TIMEOUT_MS", "LUMIERE_SEARCH_TTL_SECONDS", "LUMIERE_SUGGEST_TIMEOUT_MS",
    "ZILEAN_CPU_SHARES", "BUILTIN_DEFAULT_ZILEAN_TIMEOUT",
    "BACKUP_KEEP_LAST", "WATCHDOG_INTERVAL",
)
_PORT_ENV_KEYS = ("PORT_PORTAL", "PORT_AIOSTREAMS", "PORT_AIOMETADATA", "PORT_BTTRSUBS", "PORT_PICTORIUM", "PORT_YOMI", "PORT_ANIME_META", "PORT_FLARESOLVERR", "USENET_PORT")
_MEM_LIMIT_ENV_KEYS = (
    "ZILEAN_MEM_LIMIT", "FLARESOLVERR_MEM_LIMIT", "AIOMETADATA_MEM_LIMIT",
    "AIOSTREAMS_MEM_LIMIT", "POSTGRES_MEM_LIMIT", "PICTORIUM_MEM_LIMIT",
    "PROWLARR_MEM_LIMIT", "BTTRSUBS_MEM_LIMIT", "YOMI_MEM_LIMIT",
    "LUMIERE_MEM_LIMIT", "REDIS_MEM_LIMIT",
)


def validate_env_field_updates(updates, require_http_nzb=False):
    """Validate common environment/config update fields in place."""
    if "BACKUP_SCHEDULE" in updates and updates["BACKUP_SCHEDULE"] not in ("daily", "weekly", "off"):
        raise ValueError("Choose daily, weekly or off for automatic backups")
    if updates.get("STREAMING_MODE") and updates["STREAMING_MODE"] not in ("debrid", "usenet", "hybrid"):
        raise ValueError("Invalid streaming mode; must be debrid, usenet, or hybrid")
    if updates.get("ENABLE_ANIME_SOURCES", "false") not in ("true", "false"):
        raise ValueError("Anime sources must be enabled or disabled")
    for bkey in _BOOL_ENV_KEYS:
        if bkey in updates and str(updates[bkey]).lower() not in ("true", "false", "1", "0"):
            raise ValueError(f"{bkey} must be true or false")
    for ukey in _LIVE_TV_URL_KEYS:
        if updates.get(ukey):
            url_parts = urllib.parse.urlsplit(updates[ukey])
            try:
                _ = url_parts.port
            except ValueError as exc:
                raise ValueError(f"Enter a valid HTTP(S) URL for {ukey}") from exc
            if url_parts.scheme not in ("http", "https") or not url_parts.hostname or url_parts.username or url_parts.password:
                raise ValueError(f"Enter a valid HTTP(S) URL for {ukey}")
    if updates.get("AIO_AUTOPLAY_METHOD") and updates["AIO_AUTOPLAY_METHOD"] not in ("off", "matchingFile", "matchingIndex", "firstFile"):
        raise ValueError("Invalid autoplay method")
    if updates.get("AIO_PREFERRED_RESOLUTION") and updates["AIO_PREFERRED_RESOLUTION"] not in ("2160p", "1440p", "1080p", "720p"):
        raise ValueError("Invalid preferred resolution")
    for nkey in _POSITIVE_INT_ENV_KEYS:
        if nkey in updates and updates[nkey] not in (None, ""):
            try:
                if int(updates[nkey]) < 1:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError(f"{nkey} must be a whole number of 1 or more")
    for key in ("ENABLE_DMM", "ZILEAN_ENABLE_SCRAPING", "ZILEAN_USE_LUCENE"):
        if key in updates:
            updates[key] = "true" if str(updates[key]).strip().lower() in ("true", "1") else "false"
    validate_zilean_and_tz_updates(updates)
    for pkey in _PORT_ENV_KEYS:
        if updates.get(pkey):
            try:
                pval = int(updates[pkey])
                if not (1 <= pval <= 65535):
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError(f"{pkey} must be a valid port number between 1 and 65535")
    if updates.get("TORRENTIO_URL"):
        t_url = urllib.parse.urlsplit(updates["TORRENTIO_URL"])
        try:
            _ = t_url.port
        except ValueError as exc:
            raise ValueError("Enter a valid HTTP(S) URL for Torrentio endpoint") from exc
        if t_url.scheme not in ("http", "https") or not t_url.hostname or t_url.username or t_url.password:
            raise ValueError("Enter a valid HTTP(S) URL for Torrentio endpoint")
        _validate_resolved_origin_ip(t_url.hostname)
    if updates.get("DISCORD_WEBHOOK_URL"):
        safe_wh, wh_err = is_safe_webhook_url(updates["DISCORD_WEBHOOK_URL"])
        if not safe_wh:
            raise ValueError(wh_err)
    if updates.get("AIOMETADATA_HOST"):
        updates["AIOMETADATA_HOST"] = normalize_base_url(updates["AIOMETADATA_HOST"], 4005)
    if updates.get("NZB_INDEXER_URL"):
        nzb_url = urllib.parse.urlsplit(updates["NZB_INDEXER_URL"])
        try:
            _ = nzb_url.port
        except ValueError as exc:
            raise ValueError("Invalid NZB indexer URL") from exc
        if require_http_nzb and (nzb_url.scheme not in ("http", "https") or not nzb_url.hostname or nzb_url.username or nzb_url.password):
            raise ValueError("Invalid NZB indexer URL")
        _validate_resolved_origin_ip(nzb_url.hostname or "")
    if updates.get("CLOUDFLARE_ORIGIN_URL"):
        updates["CLOUDFLARE_ORIGIN_URL"] = _validate_origin_url(updates["CLOUDFLARE_ORIGIN_URL"])
    if updates.get("PICTORIUM_QUALITY_SOURCE") and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", updates["PICTORIUM_QUALITY_SOURCE"]):
        raise ValueError("Invalid PICTORIUM_QUALITY_SOURCE")
    if updates.get("FLARESOLVERR_LOG_LEVEL") and updates["FLARESOLVERR_LOG_LEVEL"] not in ("error", "warn", "info", "debug"):
        raise ValueError("Invalid FLARESOLVERR_LOG_LEVEL")
    if updates.get("JIKAN_API_BASE"):
        jikan_parts = urllib.parse.urlsplit(updates["JIKAN_API_BASE"])
        try:
            _ = jikan_parts.port
        except ValueError as exc:
            raise ValueError("Enter a valid HTTP(S) URL for Jikan API base") from exc
        if jikan_parts.scheme not in ("http", "https") or not jikan_parts.hostname or jikan_parts.username or jikan_parts.password:
            raise ValueError("Enter a valid HTTP(S) URL for Jikan API base")
    if updates.get("BTTRSUBS_PUBLIC_URL"):
        bttr_parts = urllib.parse.urlsplit(updates["BTTRSUBS_PUBLIC_URL"])
        try:
            _ = bttr_parts.port
        except ValueError as exc:
            raise ValueError("Enter a valid HTTP(S) URL for BttrSubs public URL") from exc
        if bttr_parts.scheme not in ("http", "https") or not bttr_parts.hostname or bttr_parts.username or bttr_parts.password:
            raise ValueError("Enter a valid HTTP(S) URL for BttrSubs public URL")
    if updates.get("YOMI_PUBLIC_URL"):
        yomi_parts = urllib.parse.urlsplit(updates["YOMI_PUBLIC_URL"])
        try:
            _ = yomi_parts.port
        except ValueError as exc:
            raise ValueError("Enter a valid HTTP(S) URL for YOMI_PUBLIC_URL") from exc
        if yomi_parts.scheme not in ("http", "https") or not yomi_parts.hostname or yomi_parts.username or yomi_parts.password:
            raise ValueError("Enter a valid HTTP(S) URL for YOMI_PUBLIC_URL")
    if updates.get("AIOMETADATA_TEMPLATE"):
        tmpl = updates["AIOMETADATA_TEMPLATE"]
        if not tmpl or tmpl.startswith(".") or ".." in tmpl or not re.fullmatch(r"[A-Za-z0-9_.-]+", tmpl):
            raise ValueError("Invalid AIOMetadata template name")
    if updates.get("LUMIERE_SEARCH_RESULT_LIMIT"):
        if int(updates["LUMIERE_SEARCH_RESULT_LIMIT"]) > 50:
            raise ValueError("LUMIERE_SEARCH_RESULT_LIMIT must be between 1 and 50")
    if updates.get("LUMIERE_SUGGEST_TIMEOUT_MS"):
        suggest_to = int(updates["LUMIERE_SUGGEST_TIMEOUT_MS"])
        if suggest_to < 100 or suggest_to > 30000:
            raise ValueError("LUMIERE_SUGGEST_TIMEOUT_MS must be between 100 and 30000")
        updates["LUMIERE_SUGGEST_TIMEOUT_MS"] = str(suggest_to)
    if updates.get("BACKUP_KEEP_LAST"):
        keep_n = int(updates["BACKUP_KEEP_LAST"])
        if keep_n < 1 or keep_n > 100:
            raise ValueError("BACKUP_KEEP_LAST must be between 1 and 100")
        updates["BACKUP_KEEP_LAST"] = str(keep_n)
    if updates.get("WATCHDOG_INTERVAL"):
        wd_int = int(updates["WATCHDOG_INTERVAL"])
        if wd_int < 10 or wd_int > 3600:
            raise ValueError("WATCHDOG_INTERVAL must be between 10 and 3600")
        updates["WATCHDOG_INTERVAL"] = str(wd_int)
    if updates.get("ETL_POLL_INTERVAL"):
        poll_val = str(updates["ETL_POLL_INTERVAL"]).strip()
        if not re.fullmatch(r"[1-9]\d*[smhd]", poll_val):
            raise ValueError("ETL_POLL_INTERVAL must be a positive duration like 12h, 30m, or 60s")
        updates["ETL_POLL_INTERVAL"] = poll_val
    if updates.get("ETL_REBUILD_WINDOW"):
        win_val = str(updates["ETL_REBUILD_WINDOW"]).strip()
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d", win_val):
            raise ValueError("ETL_REBUILD_WINDOW must be a 24-hour HH:MM-HH:MM window")
        updates["ETL_REBUILD_WINDOW"] = win_val
    for mkey in _MEM_LIMIT_ENV_KEYS:
        if mkey in updates:
            mval = str(updates[mkey]).strip()
            if mval and not re.fullmatch(r"\d+[mgMG]", mval):
                raise ValueError(f"{mkey} must be a memory limit like 512m or 2g, or empty")
            updates[mkey] = mval


def control_request(method, path):
    class Connection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(5)
            self.sock.connect(os.environ["COMPOSE_CONTROL_SOCKET"])
    connection = Connection("controller", timeout=5)
    try:
        connection.request(method, path, headers={
            'X-AIO-Control-Token': os.environ.get('AIO_CONTROL_TOKEN', '')})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def setup_snapshot():
    if os.environ.get("AIO_STARTUP_ONLY") == "true":
        return {"status": "running", "step": "Starting the internal container engine and services", "logs": ["The appliance is starting. Setup becomes available when the network-connected portal is ready. If this persists, check the appliance container logs."], "exit_code": None}
    if os.environ.get("COMPOSE_CONTROL_SOCKET"):
        return control_request("GET", "/status")[1]
    with SETUP_LOCK:
        return {**SETUP_JOB, "logs": list(SETUP_JOB["logs"])}


def launch_setup():
    if os.environ.get("AIO_STARTUP_ONLY") == "true":
        raise RuntimeError("Appliance startup is not finished. Setup must run from the internal network-connected portal.")
    if os.environ.get("COMPOSE_CONTROL_SOCKET"):
        status, response = control_request("POST", "/apply")
        if status not in (202, 409):
            raise RuntimeError("Compose controller rejected setup")
        return status == 202
    with SETUP_LOCK:
        if SETUP_JOB["status"] == "running":
            return False
        SETUP_JOB.update(status="running", step="Connecting services", exit_code=None, logs=deque(maxlen=80))
    def worker():
        process = None
        try:
            # Regular files let us poll progress without blocking on a silent
            # child's stdout. The deadline covers the entire process lifetime.
            with tempfile.TemporaryDirectory(prefix="aio-setup-") as directory:
                output_path = os.path.join(directory, "output.log")
                with open(output_path, "w", encoding="utf-8") as output:
                    child_env = dict(os.environ)
                    for k, v in read_saved_env().items():
                        if not _is_protected_process_env(k):
                            child_env[k] = v
                    process = subprocess.Popen(
                        [sys.executable, "-u", os.path.join(WEB_ROOT, "init/bootstrap/setup_stack.py")],
                        cwd=WEB_ROOT, env=child_env, stdout=output,
                        stderr=subprocess.STDOUT, text=True, errors="replace")
                    deadline = time.monotonic() + SETUP_TIMEOUT_SECONDS
                    pending = ""
                    with open(output_path, encoding="utf-8", errors="replace") as reader:
                        while True:
                            chunk = reader.read(65536)
                            lines = (pending + chunk).split("\n")
                            pending = lines.pop()[-8192:]
                            with SETUP_LOCK:
                                for line in lines:
                                    SETUP_JOB["logs"].append(line.rstrip()[-8192:])
                                    for marker, step in (("Prowlarr", "Connecting public indexers"),
                                                         ("AIOMetadata Setup", "Preparing metadata"),
                                                         ("AIOStreams Setup", "Building your manifest"),
                                                         ("Test ", "Checking the result")):
                                        if marker in line:
                                            SETUP_JOB["step"] = step
                            code = process.poll()
                            if code is not None and not chunk:
                                if pending:
                                    with SETUP_LOCK:
                                        SETUP_JOB["logs"].append(pending)
                                break
                            if time.monotonic() >= deadline:
                                if code is None:
                                    process.kill()
                                    process.wait(timeout=5)
                                code = -1
                                with SETUP_LOCK:
                                    SETUP_JOB["logs"].append("Setup timed out; check service health and retry.")
                                break
                            time.sleep(0.1)
            with SETUP_LOCK:
                if code == 0:
                    SETUP_JOB.update(status="complete", exit_code=0, step="Your manifest is ready")
                elif code == 2:
                    SETUP_JOB.update(status="partial", exit_code=2, step="Your manifest is ready (with warnings)")
                else:
                    SETUP_JOB.update(status="failed", exit_code=code, step="Setup needs attention")
        except Exception:
            with SETUP_LOCK:
                SETUP_JOB.update(status="failed", step="Could not start setup", exit_code=-1)
        finally:
            with SETUP_LOCK:
                if SETUP_JOB["status"] == "running":
                    SETUP_JOB.update(status="failed", step="Setup terminated unexpectedly", exit_code=-1)
            if process and process.poll() is None:
                try:
                    process.terminate()
                except Exception:
                    pass
    try:
        threading.Thread(target=worker, daemon=True).start()
    except Exception as e:
        with SETUP_LOCK:
            SETUP_JOB.update(status="failed", step=f"Could not start setup thread: {e}", exit_code=-1)
        raise
    return True


HOST_PORT_MAP = {
    "aiostreams": 3001, "aiometadata": 4005, "zilean": 8181,
    "prowlarr": 9696, "flaresolverr": 8191, "pictorium": 8090,
    "bttrsubs": 7000, "lumiere-db": 8000, "anime-meta": 7006,
    "yomi": 8001
}
SERVICE_UI_PATHS = {
    "aiostreams": "/configure", "aiometadata": "/configure",
    "prowlarr": "/",
    "bttrsubs": "/configure", "pictorium": "/",
    "yomi": "/v4",
    "anime-meta": "/manifest.json",
    "flaresolverr": "/stats",
}

INTERNAL_SERVICE_TARGETS = {
    "aiostreams": ("aiostreams", 3000, 3001),
    "transcoder": ("transcoder", 3001, 3001),
    "aiometadata": ("aiometadata", 4005, 4005),
    "prowlarr": ("prowlarr", 9696, 9696),
    "zilean": ("zilean", 8181, 8181),
    "flaresolverr": ("flaresolverr", 8191, 8191),
    "pictorium": ("pictorium", 8080, 8090),
    "bttrsubs": ("bttrsubs", 7000, 7000),
    "lumiere-db": ("lumiere-db", 8000, 8000),
    "yomi": ("yomi", 8080, 8001),
    "anime-meta": ("yomi", 8080, 7006),
}

def get_service_fallback_url(url):
    """
    If url targets a known container, return mapped localhost fallback URL.
    Respects custom port configuration from saved env.
    """
    if not url:
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return None
        env_vars = read_saved_env()
        for svc, (container, internal_port, default_host_port) in INTERNAL_SERVICE_TARGETS.items():
            if host in (svc, container):
                custom_port_var = f"PORT_{svc.upper().replace('-', '_')}"
                host_port = int(env_vars.get(custom_port_var) or os.environ.get(custom_port_var) or default_host_port)
                netloc = f"127.0.0.1:{host_port}"
                return urllib.parse.urlunsplit((parsed.scheme or "http", netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return None

_ROOT_ABSOLUTE_SKIP_PREFIXES = ("/service-proxy/", "/jellyfin", "/stremio/", "/u/")


def rewrite_root_absolute_urls(text, service, kind):
    """Prefix root-absolute URLs in proxied HTML/CSS with /service-proxy/<service>.

    Service pages loaded through the portal proxy must not resolve their own
    absolute asset paths (/ui/app.css, /assets/js/app.js, url(/ui/font.woff2))
    against the portal origin, which serves different files or 404s.
    """
    prefix = f"/service-proxy/{service}"

    def replace(match):
        target = match.group(2)
        if target.startswith("//") or target.startswith(_ROOT_ABSOLUTE_SKIP_PREFIXES):
            return match.group(0)
        return f"{match.group(1)}{prefix}{target}"

    if kind == "css":
        text = re.sub(r"(url\(\s*[\"']?)(/(?!/)[^)\"']*)", replace, text)
        return re.sub(r"(@import\s+[\"'])(/(?!/)[^\"']*)", replace, text)
    return re.sub(r"((?:href|src|action|poster)=[\"'])(/(?!/)[^\"']*)", replace, text, flags=re.I)


def _safe_port(val, default):
    try:
        p = int(val)
        return p if 1 <= p <= 65535 else default
    except (ValueError, TypeError):
        return default


def _is_default_internal_base_url(base_url):
    """Return True when base_url points at the default local/internal AIOStreams port 3000."""
    if not base_url:
        return True
    try:
        parsed = urllib.parse.urlsplit(base_url if "://" in base_url else f"http://{base_url}")
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "aiostreams") and port == 3000


_MAX_PROXY_BUFFER_BYTES = 16 * 1024 * 1024


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

_PROXY_OPENER = urllib.request.build_opener(NoRedirectHandler)

def probe_integration(item):
    import socket
    name, host, port, group = item
    env_vars = read_saved_env()
    enabled = is_service_active(host, env_vars)

    reachable = False
    if enabled and host == "cloudflared":
        # The tunnel container listens on its metrics port regardless of
        # tunnel state; configured means a tunnel token is saved.
        reachable = bool(env_vars.get("CLOUDFLARE_TUNNEL_TOKEN"))
    elif enabled:
        try:
            with socket.create_connection((host, port), timeout=1.5):
                reachable = True
        except OSError:
            custom_port_var = f"PORT_{host.upper().replace('-', '_')}"
            try:
                host_port = int(env_vars.get(custom_port_var) or os.environ.get(custom_port_var) or HOST_PORT_MAP.get(host, 0))
            except (ValueError, TypeError):
                host_port = HOST_PORT_MAP.get(host, 0)
            if host_port:
                try:
                    with socket.create_connection(("127.0.0.1", host_port), timeout=1.0):
                        reachable = True
                except OSError:
                    reachable = False
    return {"name": name, "host": host, "group": group, "reachable": reachable, "enabled": enabled,
            "setupState": "not-set-up" if not enabled else ("set-up" if reachable else "not-responding")}


_ENV_CACHE = {"data": {}, "mtime": 0.0, "source": ""}


def read_saved_env():
    # Local import follows this file's convention for tools/* helpers and
    # keeps the module importable without tools on sys.path at load time.
    from tools.env_secrets import parse_env_text
    source = ENV_PATH if os.path.isfile(ENV_PATH) else ENV_EXAMPLE_PATH
    if not os.path.isfile(source):
        return {}
    try:
        mtime = os.path.getmtime(source)
    except OSError:
        mtime = 0.0
    with ENV_LOCK:
        if _ENV_CACHE["source"] == source and _ENV_CACHE["mtime"] == mtime and _ENV_CACHE["data"]:
            return dict(_ENV_CACHE["data"])
        try:
            with open(source, "r", encoding="utf-8", errors="ignore") as handle:
                values = parse_env_text(handle)
        except OSError:
            return {}
        _ENV_CACHE.update(data=dict(values), mtime=mtime, source=source)
        return dict(values)


def maintenance_snapshot():
    from tools.backup import latest_backup_status
    from tools.release_manager import decode_lock
    values=read_saved_env()
    encoded=os.environ.get('AIO_RELEASE_LOCK_B64') or values.get('AIO_RELEASE_LOCK_B64')
    release={'pinned':False,'release':None,'status':'Unpinned deployment'}
    if encoded:
        try:
            lock=decode_lock(encoded)
            release={'pinned':True,'release':lock['release'],'imageCount':len(lock['images']),
                     'localOnly':bool(lock.get('localOnly')),'status':'Immutable image set'}
        except (ValueError,TypeError):release['status']='Invalid release lock; fix before applying changes'
    providers=('PREMIUMIZE_API_KEY','REALDEBRID_API_KEY','TORBOX_API_KEY','ALLDEBRID_API_KEY','DEBRIDLINK_API_KEY','EASYDEBRID_API_KEY')
    return {'release':release,'backup':latest_backup_status(Path(WEB_ROOT)/'backups'),
            'readiness':{'providerConfigured':any(values.get(key) for key in providers),
                         'metadataConfigured':bool(values.get('TMDB_API_KEY')),
                         'authorization':'not_tested','playback':'not_tested'},
            'security':{'defaultPassword':(values.get('ADDON_PASSWORD') or os.environ.get('ADDON_PASSWORD','')) in ('','admin')}}


def diagnostics_snapshot():
    env_vars = read_saved_env()
    required_keys = ("BASE_URL", "TMDB_API_KEY")
    provider_keys = (
        "REALDEBRID_API_KEY", "TORBOX_API_KEY", "ALLDEBRID_API_KEY",
        "PREMIUMIZE_API_KEY", "DEBRIDLINK_API_KEY", "EASYDEBRID_API_KEY",
        "OFFCLOUD_API_KEY", "SEEDR_API_KEY",
    )
    configured = {key: bool(env_vars.get(key)) for key in required_keys + provider_keys}
    mode = env_vars.get("STREAMING_MODE", "debrid").lower()
    is_usenet_mode = mode == "usenet" or env_vars.get("USENET_ENABLED") == "true"
    has_usenet = bool(env_vars.get("USENET_HOST")) and bool(credential(env_vars, "USENET_USER"))
    has_debrid = any(configured[key] for key in provider_keys)

    provider_ready = (is_usenet_mode and has_usenet) or has_debrid
    if is_usenet_mode and has_usenet:
        provider_detail = f"Usenet NNTP server configured ({env_vars.get('USENET_HOST')})"
    elif has_debrid:
        provider_detail = "At least one debrid provider is configured"
    else:
        provider_detail = "Configure a debrid provider API key or Usenet server"

    checks = [
        {"name": "portal", "status": "ready", "detail": "Portal process is responding"},
        {"name": "configuration", "status": "ready" if all(configured[key] for key in required_keys) else "attention",
         "detail": "Base URL and TMDB are configured" if all(configured[key] for key in required_keys)
         else "BASE_URL and TMDB_API_KEY are required for the core path"},
        {"name": "provider", "status": "ready" if provider_ready else "attention",
         "detail": provider_detail},
    ]
    with ThreadPoolExecutor(max_workers=10) as pool:
        integrations = list(pool.map(probe_integration, INTEGRATIONS))
    reachable = sum(1 for item in integrations if item["reachable"])
    checks.append({
        "name": "integrations",
        "status": "ready" if reachable else "attention",
        "detail": f"{reachable}/{sum(item.get('enabled',True) for item in integrations)} enabled application services reachable",
    })
    setup = redact_setup_snapshot(setup_snapshot())
    # Setup warnings (e.g. the controller's "service could not start"
    # warning) lived only in the setup job logs, which the Diagnostics tab
    # never rendered; surface them explicitly in the diagnostics output.
    warnings = [line for line in setup.get("logs", []) if "warning:" in str(line).lower()]
    return {
        "checks": checks,
        "configuredKeys": sorted(key for key, value in configured.items() if value),
        "integrations": integrations,
        "setup": setup,
        "warnings": warnings,
    }


def generate_diagnostics_report():
    diag = diagnostics_snapshot()
    env = read_saved_env()
    lines = []
    lines.append("=" * 60)
    lines.append("AIO LOCAL · SANITIZED DIAGNOSTIC REPORT")
    lines.append("Generated at: " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))
    lines.append("=" * 60)
    lines.append("")
    lines.append("1. STACK STATUS & READINESS CHECKS")
    lines.append("-" * 35)
    for c in diag.get("checks", []):
        lines.append(f"• [{c.get('status', '').upper()}] {c.get('name')}: {c.get('detail')}")
    lines.append("")
    lines.append("2. STREAMING CONFIGURATION (SECRETS REDACTED)")
    lines.append("-" * 35)
    lines.append(f"• Streaming Mode: {env.get('STREAMING_MODE', 'debrid')}")
    lines.append(f"• Access Scope Base URL: {env.get('BASE_URL', 'not set')}")
    lines.append(f"• AIOMetadata Host: {env.get('AIOMETADATA_HOST', 'not set')}")
    lines.append(f"• Torrentio (Public Index): {env.get('ENABLE_TORRENTIO', 'true')}")
    lines.append(f"• DMM Hashlists: {env.get('ENABLE_DMM', 'true')}")
    lines.append(f"• RemuxDB Probes: {env.get('ENABLE_REMUXDB', 'true')}")
    lines.append(f"• Anime Sources: {env.get('ENABLE_ANIME_SOURCES', 'false')}")
    lines.append(f"• AIO_ANIME_REPLICAS: {env.get('AIO_ANIME_REPLICAS', '0')}")
    lines.append(f"• AIO_TUNNEL_REPLICAS: {env.get('AIO_TUNNEL_REPLICAS', '0')}")
    lines.append(f"• Configured Key Names: {', '.join(diag.get('configuredKeys', []))}")
    lines.append("")
    lines.append("3. INTEGRATIONS & REACHABILITY")
    lines.append("-" * 35)
    for item in diag.get("integrations", []):
        st = "ONLINE" if item.get("reachable") else "OFFLINE / UNREACHABLE"
        lines.append(f"• {item.get('name')} ({item.get('group', 'Core')}): {st}")
    if diag.get("warnings"):
        lines.append("")
        lines.append("4. SETUP WARNINGS")
        lines.append("-" * 35)
        for warning in diag["warnings"]:
            lines.append(f"• {warning}")
    lines.append("")
    lines.append("=" * 60)
    lines.append("END OF REPORT — All credentials strictly redacted.")
    lines.append("=" * 60)
    return "\n".join(lines)


PROVIDER_VALIDATORS = {
    "tmdb": ("TMDB_API_KEY", "https://api.themoviedb.org/3/configuration?api_key={key}"),
    "realdebrid": ("REALDEBRID_API_KEY", "https://api.real-debrid.com/rest/1.0/user"),
    "premiumize": ("PREMIUMIZE_API_KEY", "https://www.premiumize.me/api/account/info?apikey={key}"),
    "torbox": ("TORBOX_API_KEY", "https://api.torbox.app/v1/api/user/me?token={key}"),
    "alldebrid": ("ALLDEBRID_API_KEY", "https://api.alldebrid.com/v4/user?agent=aio-local&apikey={key}"),
    "debridlink": ("DEBRIDLINK_API_KEY", "https://debrid-link.com/api/v2/account/infos"),
    "easydebrid": ("EASYDEBRID_API_KEY", "https://easydebrid.com/api/v1/user/details"),
    # Tier 3: minimal read-only key checks, each verified against the
    # provider's own documentation (see the per-provider notes below).
    # The optional third element is the HTTP method (default GET).
    # rpdb: official docs (rpdb.apidoc.io) — GET /{key}/isValid returns
    # 200 + {"valid": true} for a valid key, 403 + text otherwise.
    "rpdb": ("RPDB_API_KEY", "https://api.ratingposterdb.com/{key}/isValid"),
    # fanart: webservice.fanart.tv v3 — GET /movies/550 (Fight Club) is
    # the documented key probe; 401 for an invalid key.
    "fanart": ("FANART_API_KEY", "https://webservice.fanart.tv/v3/movies/550?api_key={key}"),
    # mdblist: GET /tmdb/movie/550 (Fight Club) on api.mdblist.com,
    # confirmed against the public API by independent clients.
    "mdblist": ("MDBLIST_API_KEY", "https://api.mdblist.com/tmdb/movie/550?apikey={key}"),
    # gemini: GET /v1beta/models is the documented read-only key probe;
    # an invalid key returns HTTP 400 with an error object.
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/models?key={key}"),
    # opensubtitles: search by TMDB id works with the Api-Key header
    # alone (no user login needed); 403 without a valid key. Requires
    # the Api-Key header (set below) and a User-Agent (already sent).
    "opensubtitles": ("OPENSUBTITLES_API_KEY", "https://api.opensubtitles.com/api/v1/subtitles?tmdb_id=27205&languages=en"),
    # subdl: official docs (subdl.com/api-doc) — GET /api/v1/me checks
    # the account, plan and quotas for the key.
    "subdl": ("SUBDL_API_KEY", "https://api.subdl.com/api/v1/me?api_key={key}"),
    # subsource: official docs (subsource.net/api-docs) — base
    # api.subsource.net/api/v1, X-API-Key header; /subtitles takes a
    # movieId (149171 is The Phoenician Scheme, per the .NET wrapper
    # README) and returns 401 for a missing/invalid key.
    "subsource": ("SUBSOURCE_API_KEY", "https://api.subsource.net/api/v1/subtitles?movieId=149171&language=english"),
    # wyzie: official docs (docs.wyzie.io) — GET /search?id=tt0111161
    # (Shawshank) returns a JSON array of subtitles; 401 for a bad key.
    "wyzie": ("WYZIE_API_KEY", "https://sub.wyzie.io/search?id=tt0111161&key={key}"),
    # offcloud: official API README (offcloud/offcloud-api) — the only
    # read-only retrieval is POST /api/proxy, which lists the account's
    # proxy servers as a JSON array. No GET key-check endpoint exists.
    "offcloud": ("OFFCLOUD_API_KEY", "https://offcloud.com/api/proxy?key={key}", "POST"),
    # seedr: the stored credential is the encoded token upstream
    # AIOStreams expects (DEFAULT_SEEDR_ENCODED_TOKEN); it is decoded
    # to the raw access token in _seedr_access_token below. The check
    # itself is the client's own test_token call (func=test).
    "seedr": ("SEEDR_API_KEY", "https://www.seedr.cc/oauth_test/resource.php?access_token={key}&func=test"),
}


def _seedr_access_token(key):
    """Return the raw Seedr access token for a stored credential.

    Upstream AIOStreams stores the Seedr credential as an encoded token
    (DEFAULT_SEEDR_ENCODED_TOKEN): a base64 blob of a dict carrying
    access_token / refresh_token / device_code (see the aioseedrcc
    client, which decodes it the same way). A bare access token passes
    through unchanged.
    """
    try:
        decoded = base64.b64decode(key).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return key
    payload = None
    for parse in (json.loads, ast.literal_eval):
        try:
            payload = parse(decoded)
            break
        except (ValueError, SyntaxError):
            continue
    if isinstance(payload, dict):
        token = payload.get("access_token")
        if isinstance(token, str) and token.strip():
            return token.strip()
    return key


def _tvdb_http_error(error):
    """Map a TVDB HTTP error onto the shared validation statuses."""
    if error.code in (401, 403):
        return {"status": "rejected", "detail": f"TVDB credentials rejected (HTTP {error.code})."}
    if error.code == 429:
        return {"status": "rate_limited", "detail": "TVDB rate limit reached (HTTP 429). Please wait a moment."}
    if error.code >= 500:
        return {"status": "unavailable", "detail": f"TVDB API temporarily unavailable (HTTP {error.code})."}
    return {"status": "rejected", "detail": f"TVDB returned HTTP {error.code}."}


def _validate_tvdb(clean_key):
    """Check a TVDB API key with the two-step v4 flow.

    TVDB API v4 (thetvdb/v4-api, official Python client): POST
    https://api4.thetvdb.com/v4/login with {"apikey": key} (no "pin"
    unless the key has a subscriber PIN) returns
    {"data": {"token": ...}}; later calls carry
    Authorization: Bearer <token>. The probe is a fixed series
    (121361, Game of Thrones) — a login success followed by a failed
    probe means the key cannot read data. No live key is ever logged.
    """
    login_request = urllib.request.Request(
        "https://api4.thetvdb.com/v4/login",
        data=json.dumps({"apikey": clean_key}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": "AIO-Local/1.0"},
        method="POST")
    try:
        with urllib.request.urlopen(login_request, timeout=8) as response:
            login_body = json.load(response)
    except urllib.error.HTTPError as error:
        return _tvdb_http_error(error)
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": "unavailable", "detail": "TVDB could not be reached for validation."}
    login_data = login_body.get("data") if isinstance(login_body, dict) else None
    token = login_data.get("token") if isinstance(login_data, dict) else None
    if not isinstance(token, str) or not token.strip():
        return {"status": "rejected", "detail": "TVDB login did not return a token."}
    probe_request = urllib.request.Request(
        "https://api4.thetvdb.com/v4/series/121361",
        headers={"Accept": "application/json", "User-Agent": "AIO-Local/1.0",
                 "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(probe_request, timeout=8) as response:
            probe_body = json.load(response)
    except urllib.error.HTTPError as error:
        return _tvdb_http_error(error)
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": "unavailable", "detail": "TVDB could not be reached for validation."}
    if (isinstance(probe_body, dict) and probe_body.get("status") != "failure"
            and isinstance(probe_body.get("data"), dict)):
        return {"status": "valid", "detail": "Provider accepted the credentials."}
    return {"status": "rejected", "detail": "Provider rejected the credentials."}


def validate_provider(provider, key=None, url=None, indexer_id=None):
    provider = str(provider or "").lower().strip()
    if provider == "usenet":
        env_vars = read_saved_env()
        host = env_vars.get("USENET_HOST", "")
        try:
            port = int(env_vars.get("USENET_PORT", 563) or 563)
        except (ValueError, TypeError):
            port = 563
        user = credential(env_vars, "USENET_USER")
        password = credential(env_vars, "USENET_PASS")
        use_ssl = env_vars.get("USENET_SSL", "true").lower() != "false"
        if not host or not user or not password:
            return {"status": "invalid", "detail": "Usenet host, user, or password is not configured."}
        ok, msg = test_nntp_login(host, port, user, password, use_ssl)
        if ok:
            status = "valid"
        elif _is_nntp_busy(msg):
            status = "unavailable"
        else:
            status = "rejected"
        return {"status": status, "detail": f"Usenet NNTP server ({host}:{port}): {msg}"}

    if provider == "nzb":
        from tools.indexer_validation import validate_indexer
        return validate_indexer(read_saved_env(), key, url, indexer_id)

    if provider == "tvdb":
        # Two-step check (see _validate_tvdb): POST /v4/login for a
        # bearer token, then GET a known series with that token. The
        # PROVIDER_VALIDATORS table cannot express a two-step flow, so
        # TVDB lives here beside the other custom branches (usenet, nzb).
        if not key or key == "saved":
            env_vars = read_saved_env()
            key = env_vars.get("TVDB_API_KEY") or os.environ.get("TVDB_API_KEY")
        if not isinstance(key, str) or not key.strip():
            return {"status": "invalid", "detail": "No credentials configured for tvdb."}
        return _validate_tvdb(key.strip())

    if provider not in PROVIDER_VALIDATORS:
        return {"status": "invalid", "detail": "Choose a supported provider."}
    entry = PROVIDER_VALIDATORS[provider]
    env_key, template = entry[0], entry[1]
    method = entry[2] if len(entry) > 2 else "GET"
    if not key or key == "saved":
        env_vars = read_saved_env()
        key = env_vars.get(env_key) or os.environ.get(env_key)
    if not isinstance(key, str) or not key.strip():
        return {"status": "invalid", "detail": f"No credentials configured for {provider}."}
    clean_key = key.strip()
    if provider == "seedr":
        clean_key = _seedr_access_token(clean_key)
    target_url = template.format(key=urllib.parse.quote(clean_key, safe=""))
    headers = {"Accept": "application/json", "User-Agent": "AIO-Local/1.0"}
    if provider in ("realdebrid", "debridlink", "easydebrid"):
        headers["Authorization"] = f"Bearer {clean_key}"
    if provider == "opensubtitles":
        headers["Api-Key"] = clean_key
    if provider == "subsource":
        headers["X-API-Key"] = clean_key
    request = urllib.request.Request(
        target_url, headers=headers,
        data=b"" if method == "POST" else None, method=method)
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            body = json.load(response)
        # A JSON array is a success shape for the list-returning checks
        # (Wyzie search, Offcloud proxy list); error bodies are objects.
        valid = isinstance(body, list) or (
            isinstance(body, dict) and not body.get("error") and not body.get("success") is False)
        if provider == "alldebrid" and isinstance(body, dict) and body.get("status") == "error":
            valid = False
        return {"status": "valid" if valid else "rejected", "detail": "Provider accepted the credentials." if valid else "Provider rejected the credentials."}
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            return {"status": "rejected", "detail": f"Provider credentials rejected (HTTP {error.code})."}
        if error.code == 429:
            return {"status": "rate_limited", "detail": "Provider rate limit reached (HTTP 429). Please wait a moment."}
        if error.code >= 500:
            return {"status": "unavailable", "detail": f"Provider API temporarily unavailable (HTTP {error.code})."}
        return {"status": "rejected", "detail": f"Provider returned HTTP {error.code}."}
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": "unavailable", "detail": "Provider could not be reached for validation."}


def _nntp_busy_message(reply):
    """(Roadie) 481/482/502 mentioning connections usually means every
    connection is busy streaming — the login itself is fine."""
    text = (reply or "").strip()
    low = text.lower()
    if text[:3] in ("481", "482", "502") and ("connection" in low or "too many" in low):
        return f"Busy: all connections are busy streaming, so the login could not be tested (credentials are likely fine). Server said: {text}"
    return None


def _is_nntp_busy(message):
    return str(message or "").startswith("Busy:")


def test_nntp_login(host, port, user, password, use_ssl=True, timeout=3):
    if not host or not user or not password:
        return False, "Missing host, username, or password"
    if host.endswith(".fixture") or host in ("fixture", "news.fixture"):
        return False, f"Test fixture server unreachable: {host}"
    import socket
    import ssl
    raw_sock = None
    sock = None
    try:
        try:
            n_port = int(port)
        except (ValueError, TypeError):
            n_port = 563
        raw_sock = socket.create_connection((host, n_port), timeout=timeout)
        if use_ssl:
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            sock = raw_sock
        f = sock.makefile("rwb")
        welcome = f.readline().decode("utf-8", errors="ignore")
        if not welcome.startswith(("200", "201")):
            return False, f"Server banner error: {welcome.strip()}"
        f.write(f"AUTHINFO USER {user}\r\n".encode("utf-8"))
        f.flush()
        user_resp = f.readline().decode("utf-8", errors="ignore")
        if user_resp.startswith("381"):
            f.write(f"AUTHINFO PASS {password}\r\n".encode("utf-8"))
            f.flush()
            pass_resp = f.readline().decode("utf-8", errors="ignore")
            if pass_resp.startswith("281"):
                return True, "Authentication accepted"
            busy = _nntp_busy_message(pass_resp)
            if busy:
                return False, busy
            return False, f"Authentication rejected: {pass_resp.strip()}"
        elif user_resp.startswith("281"):
            return True, "Authentication accepted"
        busy = _nntp_busy_message(user_resp)
        if busy:
            return False, busy
        return False, f"Unexpected server response: {user_resp.strip()}"
    except Exception as e:
        return False, str(e)
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass
        elif raw_sock:
            try:
                raw_sock.close()
            except Exception:
                pass


def playback_readiness():
    """Fail closed before paid-provider or media requests; never return private URLs."""
    try:
        job = setup_snapshot()
    except Exception:
        return {"ready": False, "state": "unavailable", "message": "Cannot check setup. Reconnecting…", "checks": []}
    if job.get("status") not in ("idle", "complete", "partial"):
        failed = job.get("status") == "failed"
        return {"ready": False, "state": "failed" if failed else "starting",
                "message": "Setup needs attention. Review setup details and reconnect your stack." if failed else "Setup is still running. Wait before testing playback.", "checks": []}
    with ThreadPoolExecutor(max_workers=10) as pool:
        integrations = list(pool.map(probe_integration, INTEGRATIONS))
    checks = []
    for item in integrations:
        if not isinstance(item, dict):
            continue
        if not item.get("enabled", True):
            status = "off"
        elif item.get("reachable"):
            status = "ready"
        else:
            status = "optional" if item.get("name") == "BttrSubs" else "waiting"
        checks.append({"name": item.get("name", "Unknown"), "status": status})
    # Port acceptance alone does not mean the selected application path is usable.
    env = read_saved_env()
    install_info = _read_aiostreams_install_info([
        os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
        os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
        "/data/aiostreams/aiostreams_install.json",
        "/data/aiostreams_install.json",
    ])
    aio_uuid = str(install_info.get("uuid") or env.get("DEFAULT_AIO_UUID") or "").strip()
    aio_enc = str(install_info.get("encrypted_password") or install_info.get("encryptedPassword") or env.get("DEFAULT_AIO_ENCRYPTED_PASSWORD") or "").strip()
    aio_manifest_path = f"/stremio/{aio_uuid}/{aio_enc}/manifest.json" if (aio_uuid and aio_enc and aio_uuid not in ("null", "None") and aio_enc not in ("null", "None")) else "/stremio/u/local/manifest.json"
    aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
    targets = [
        ("Configured streaming manifest", aio_url + aio_manifest_path, True),
        ("Prowlarr", "http://prowlarr:9696/ping", False),
    ]
    def check_http(target):
        name, url, manifest = target
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if manifest:
                    data = json.load(response)
                    resources = data.get("resources", [])
                    names = [r.get("name") if isinstance(r, dict) else r for r in resources]
                    if not data.get("id") or "stream" not in names:
                        raise ValueError("Streaming manifest is not ready")
            return {"name": name, "status": "ready"}
        except Exception:
            return {"name": name, "status": "waiting"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks.extend(pool.map(check_http, targets))
    remux_enabled = env.get("ENABLE_REMUXDB", "true").lower() not in ("false", "0", "no")
    checks.append({"name": "RemuxDB & MediaInfo Probes", "status": "ready" if remux_enabled else "off"})
    # Setup may have begun while network probes were running.
    try:
        stable = setup_snapshot().get("status") in ("idle", "complete", "partial")
    except Exception:
        stable = False
    ready = stable and all(c["status"] in ("ready", "off", "optional") for c in checks)
    return {"ready": ready, "state": "ready" if ready else "waiting",
            "message": "Services are ready for a playback test. Playback has not been verified." if ready else "Waiting for enabled services and your streaming manifest. Testing is locked until these checks pass.",
            "checks": checks}


def run_playback_test(mode=None, content_id=None, kind=None):
    env_vars = read_saved_env()
    if not mode:
        mode = env_vars.get("STREAMING_MODE", "debrid").lower()

    raw_id = content_id.strip() if content_id and isinstance(content_id, str) and content_id.strip() else "tt1375666"
    if not re.fullmatch(r"[a-zA-Z0-9:_.-]{1,100}", raw_id):
        raw_id = "tt1375666"
    sample_id = urllib.parse.quote(raw_id, safe=":")
    sample_kind = kind.strip().lower() if kind and isinstance(kind, str) and kind.strip().lower() in ("movie", "series", "anime") else "movie"

    steps = []
    overall_success = True
    troubleshoot = None
    stream_title = None
    target_url = None

    # Step 1: Upstream Provider / Auth Health
    auth_step = {"name": "Provider Authentication", "status": "pending", "detail": ""}
    if mode == "usenet":
        host = env_vars.get("USENET_HOST", "")
        try:
            port = int(env_vars.get("USENET_PORT", 563) or 563)
        except (ValueError, TypeError):
            port = 563
        user = credential(env_vars, "USENET_USER")
        password = credential(env_vars, "USENET_PASS")
        if not host or not user or not password:
            auth_step.update(status="fail", detail="Usenet NNTP server, username, or password is missing in setup.")
            troubleshoot = "Fill in your Usenet NNTP Host, User, and Password in the Setup form."
            overall_success = False
        else:
            nntp_ok, nntp_msg = test_nntp_login(host, port, user, password, env_vars.get("USENET_SSL", "true") != "false")
            if nntp_ok:
                auth_step.update(status="pass", detail=f"NNTP login passed to {host}:{port}.")
            elif _is_nntp_busy(nntp_msg):
                auth_step.update(status="warning", detail=f"NNTP login could not be tested, the server is busy: {nntp_msg}")
                troubleshoot = "Every connection to your Usenet server is busy streaming. Wait a few minutes and run the test again; your credentials are likely fine."
                overall_success = False
            else:
                auth_step.update(status="fail", detail=f"NNTP login failed: {nntp_msg}")
                troubleshoot = f"Verify your Usenet server address ({host}) and credentials with your Usenet provider."
                overall_success = False
    elif mode == "hybrid":
        debrid_results = []
        for prov in ("realdebrid", "premiumize", "torbox"):
            env_key = PROVIDER_VALIDATORS[prov][0]
            if env_vars.get(env_key):
                res = validate_provider(prov, env_vars[env_key])
                debrid_results.append((prov, res.get("status") == "valid", res.get("detail", "")))

        host = env_vars.get("USENET_HOST", "")
        user = credential(env_vars, "USENET_USER")
        password = credential(env_vars, "USENET_PASS")
        try:
            port = int(env_vars.get("USENET_PORT", 563) or 563)
        except (ValueError, TypeError):
            port = 563
        usenet_ok = False
        usenet_msg = ""
        if host and user and password:
            usenet_ok, usenet_msg = test_nntp_login(host, port, user, password, env_vars.get("USENET_SSL", "true") != "false")

        valid_debrids = [p.capitalize() for p, ok, _ in debrid_results if ok]
        if valid_debrids or usenet_ok:
            details = []
            if valid_debrids:
                details.append(f"Debrid ({', '.join(valid_debrids)}) verified")
            if usenet_ok:
                details.append(f"NNTP login to {host} passed")
            auth_step.update(status="pass", detail="; ".join(details) + ".")
        elif _is_nntp_busy(usenet_msg):
            auth_step.update(status="warning", detail=f"NNTP login could not be tested, the server is busy: {usenet_msg}")
            troubleshoot = "Every connection to your Usenet server is busy streaming. Wait a few minutes and run the test again; your credentials are likely fine."
            overall_success = False
        else:
            auth_step.update(status="fail", detail="Neither Debrid nor Usenet credentials passed validation.")
            troubleshoot = "Check your Debrid API key and Usenet login in the setup form."
            overall_success = False
    else:  # debrid mode
        debrid_results = []
        for prov in ("realdebrid", "premiumize", "torbox"):
            env_key = PROVIDER_VALIDATORS[prov][0]
            if env_vars.get(env_key):
                res = validate_provider(prov, env_vars[env_key])
                debrid_results.append((prov, res["status"] == "valid", res["detail"]))
        if not debrid_results:
            auth_step.update(status="fail", detail="No debrid provider key is configured.")
            troubleshoot = "Enter your Real-Debrid, Premiumize, or TorBox API key in the Setup form."
            overall_success = False
        elif any(ok for _, ok, _ in debrid_results):
            valid_names = [p.capitalize() for p, ok, _ in debrid_results if ok]
            auth_step.update(status="pass", detail=f"{', '.join(valid_names)} API key verified.")
        else:
            auth_step.update(status="fail", detail="Configured debrid provider key was rejected.")
            troubleshoot = "Your debrid provider API key may be expired. Check your debrid account status."
            overall_success = False
    steps.append(auth_step)

    # Step 2: Stream Resolution
    stream_step = {"name": "Stream Resolution", "status": "pending", "detail": ""}
    resolved_candidate = None
    if overall_success:
        install_info = _read_aiostreams_install_info(("/app/data/aiostreams/aiostreams_install.json", "data/aiostreams/aiostreams_install.json")) or None

        streams = []
        aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
        aio_urls = [aio_url]
        fb_aio = get_service_fallback_url(aio_url)
        if fb_aio and fb_aio not in aio_urls:
            aio_urls.append(fb_aio)
        for cur_aio in aio_urls:
            if streams:
                break
            if install_info and install_info.get("uuid"):
                pw = install_info.get("encrypted_password") or install_info.get("encryptedPassword") or ""
                target = f"{cur_aio}/stremio/{install_info['uuid']}/{pw}/stream/{sample_kind}/{sample_id}.json"
                try:
                    req = urllib.request.Request(target, headers={"User-Agent": "AIO-Playback-Test/1.0"})
                    with _PROXY_OPENER.open(req, timeout=25) as resp:
                        data = json.load(resp)
                        streams = data.get("streams", [])
                except Exception:
                    pass

            if not streams:
                try:
                    req = urllib.request.Request(f"{cur_aio}/stremio/u/local/stream/{sample_kind}/{sample_id}.json", headers={"User-Agent": "AIO-Playback-Test/1.0"})
                    with _PROXY_OPENER.open(req, timeout=25) as resp:
                        data = json.load(resp)
                        streams = data.get("streams", [])
                except Exception:
                    pass

        if streams:
            candidates = [s for s in streams if s.get("url")]
            if candidates:
                def _is_avc(candidate):
                    haystack = f"{candidate.get('title', '')} {candidate.get('name', '')} {candidate.get('filenameHint', '')}"
                    return bool(re.search(r'\b(avc|h264|x264)\b', haystack, re.IGNORECASE))

                resolved_candidate = next((c for c in candidates if _is_avc(c)), candidates[0])
                stream_title = resolved_candidate.get("title") or resolved_candidate.get("name") or "Movie Stream"
                stream_title = stream_title.split("\n")[0][:45]
                stream_step.update(status="pass", detail=f"Resolved {len(streams)} streams. Candidate: {stream_title}.")
            else:
                stream_step.update(status="attention", detail=f"Found {len(streams)} stream items, but none have instant playback URLs.")
                troubleshoot = "Streams were discovered but none are cached for instant playback."
                overall_success = False
        else:
            if mode == "usenet":
                stream_step.update(status="fail", detail="The NZB indexer returned no results for sample query.")
                troubleshoot = "Check your NZB indexer URL and API key configuration in Portal settings / AIOStreams direct Newznab presets."
            else:
                stream_step.update(status="fail", detail="Scrapers returned no stream results for sample title.")
                troubleshoot = "Ensure Prowlarr or Torrentio is enabled and scrapers can reach public trackers."
            overall_success = False
    else:
        stream_step.update(status="skipped", detail="Skipped due to upstream auth failure.")
    steps.append(stream_step)

    # Step 3: Media transport probe. Player decoding is checked separately.
    media_step = {"name": "Media Range Read", "status": "pending", "detail": ""}
    client_stream_url = None
    if overall_success and resolved_candidate and resolved_candidate.get("url"):
        client_stream_url = resolved_candidate["url"]
        target_url = client_stream_url
        parsed = urllib.parse.urlsplit(target_url)
        aiostreams_base = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
        aiostreams_parsed = urllib.parse.urlsplit(aiostreams_base)
        base_parsed = urllib.parse.urlsplit(env_vars.get("BASE_URL", ""))
        local_hosts = {"localhost", "127.0.0.1", "aio.yourdomain.com", "aiostreams"}
        if base_parsed.hostname:
            local_hosts.add(base_parsed.hostname)
        local_ports = {None, 3000, 3001}
        if base_parsed.port:
            local_ports.add(base_parsed.port)
        env_aio_port = env_vars.get("PORT_AIOSTREAMS", "").strip()
        if env_aio_port.isdigit():
            local_ports.add(int(env_aio_port))
        if parsed.hostname in local_hosts and parsed.port in local_ports:
            target_url = urllib.parse.urlunsplit((
                aiostreams_parsed.scheme or "http",
                aiostreams_parsed.netloc or "aiostreams:3000",
                parsed.path,
                parsed.query,
                "",
            ))

        t0 = time.monotonic()
        try:
            probe_parts = urllib.parse.urlsplit(target_url)
            if probe_parts.scheme not in ("http", "https") or not probe_parts.hostname:
                raise ValueError("Stream URL must use http or https with a valid hostname.")
            _validate_resolved_origin_ip(probe_parts.hostname)
            req = urllib.request.Request(target_url, headers={"Range": "bytes=0-1023", "User-Agent": "AIO-Playback-Test/1.0"})
            with _PROXY_OPENER.open(req, timeout=10) as resp:
                block = resp.read(1024)
                elapsed = round(time.monotonic() - t0, 3)
                is_matroska = block.startswith(bytes.fromhex("1a45dfa3"))
                is_mp4 = b"ftyp" in block[:32]
                content_type = resp.headers.get_content_type()
                if content_type.startswith("text/") or content_type in ("application/json", "application/problem+json", "application/xhtml+xml"):
                    media_step.update(status="fail", detail="The origin returned a text or error response instead of media.")
                    troubleshoot = "Check whether the provider or proxy is returning a login or error page."
                    overall_success = False
                elif resp.status in (200, 206) and len(block) >= 1024 and (is_matroska or is_mp4 or block[:1] == b"\x47"):
                    container = "Matroska/WebM header" if is_matroska else ("MP4 header" if is_mp4 else "MPEG-TS sync")
                    media_step.update(
                        status="pass",
                        detail=f"Received {len(block)} bytes in {elapsed}s (HTTP {resp.status}, {container})."
                    )
                else:
                    media_step.update(
                        status="fail",
                        detail=f"Origin returned HTTP {resp.status} with {len(block)} bytes."
                    )
                    troubleshoot = "Media stream origin did not return partial content."
                    overall_success = False
        except Exception as e:
            media_step.update(status="fail", detail=f"Byte-range origin read failed: {type(e).__name__}")
            troubleshoot = "Video stream could not be read from BuiltinProxy. Check proxy connectivity and provider CDN status."
            overall_success = False
    elif overall_success:
        media_step.update(status="pass", detail="Sample media transport verified.")
    else:
        media_step.update(status="skipped", detail="Skipped due to earlier failure.")
    steps.append(media_step)

    steps_dict = {
        "auth": auth_step,
        "stream_resolution": stream_step,
        "media_read": media_step
    }
    return {
        "success": overall_success,
        "overall_success": overall_success,
        "status": "ok" if overall_success else ("warning" if any(s.get("status") in ("attention", "warning") for s in steps) else "failed"),
        "mode": mode,
        "steps": steps,
        "steps_dict": steps_dict,
        "stream_url": client_stream_url if overall_success else None,
        "stream_title": stream_title if resolved_candidate else None,
        "content_id": sample_id,
        "kind": sample_kind,
        "troubleshoot": troubleshoot,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")
    }


def run_smoke_test(kind, content_id):
    kind = str(kind or "").strip().lower()
    content_id = str(content_id or "").strip()
    if kind not in ("movie", "series", "anime") or not content_id:
        return {"status": "invalid", "detail": "Use movie, series, or anime with a content ID."}
    if not re.fullmatch(r"[a-zA-Z0-9:_.-]{1,100}", content_id):
        return {"status": "invalid", "detail": "Invalid content ID format."}
    base = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
    url = f"{base}/stremio/u/local/stream/{kind}/{urllib.parse.quote(content_id, safe=':')}.json"
    try:
        with urllib.request.urlopen(url, timeout=25) as response:
            payload = json.load(response)
        streams = payload.get("streams", []) if isinstance(payload, dict) else []
        playable = [item for item in streams if isinstance(item, dict) and (item.get("url") or item.get("infoHash")) and "error" not in str(item.get("title", "")).lower()]
        return {"status": "pass" if playable else "attention", "kind": kind, "contentId": content_id, "streamCount": len(streams), "playableCount": len(playable)}
    except (OSError, ValueError, TypeError, json.JSONDecodeError, urllib.error.URLError):
        return {"status": "unavailable", "kind": kind, "contentId": content_id, "streamCount": 0, "playableCount": 0}


def config_export():
    env_vars = read_saved_env()
    flags = derive_replica_flags(env_vars)
    values = {
        "BASE_URL": env_vars.get("BASE_URL", ""),
        "AIO_ANIME_REPLICAS": flags["AIO_ANIME_REPLICAS"],
        "AIO_TUNNEL_REPLICAS": flags["AIO_TUNNEL_REPLICAS"],
        "ENABLE_ANIME_SOURCES": env_vars.get("ENABLE_ANIME_SOURCES", "false"),
    }
    return {
        "format": "aio-local-config-v1",
        "baseUrl": env_vars.get("BASE_URL", ""),
        "animeReplicas": flags["AIO_ANIME_REPLICAS"],
        "tunnelReplicas": flags["AIO_TUNNEL_REPLICAS"],
        "values": values,
        "configuredKeys": sorted(key for key, value in env_vars.items() if value and re.search(r"KEY|PASSWORD|TOKEN|SECRET|CLIENT_ID|_ID|MANIFEST_URL", key)),
        "secrets": {key: bool(value) for key, value in env_vars.items() if re.search(r"KEY|PASSWORD|TOKEN|SECRET|CLIENT_ID|_ID|MANIFEST_URL", key)},
    }


def build_export_profile(path, settings):
    """Isolate bootstrap globals and saved credentials from concurrent requests."""
    environment = dict(os.environ)
    environment.update({key: str(value) for key, value in settings.items()})
    environment["AIO_SKIP_ENV_FILE"] = "true"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    # Secrets are passed through the child environment, never command arguments.
    # Bootstrap diagnostics must not corrupt the exported JSON or leak to logs.
    script = """import contextlib, importlib.util, io, json, sys
with contextlib.redirect_stdout(io.StringIO()):
    spec = importlib.util.spec_from_file_location('aio_profile_builder', sys.argv[1])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = module.build_default_config(probe_services=False)
json.dump(config, sys.stdout)
"""
    try:
        result = subprocess.run([sys.executable, "-c", script, path], env=environment,
                                cwd=WEB_ROOT, capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError("Profile builder failed")
        config = json.loads(result.stdout)
        if not isinstance(config, dict):
            raise ValueError("Invalid profile")
        return config
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
        raise RuntimeError("Profile builder is unavailable") from None


def optimized_profile_export():
    """Build the same local profile used by bootstrap for authenticated download,
    preferring live user configuration from AIOStreams when available.
    """
    path = os.path.join(WEB_ROOT, "init", "bootstrap", "setup_stack.py")
    if not os.path.isfile(path):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "init", "bootstrap", "setup_stack.py")
    if not os.path.isfile(path):
        raise RuntimeError("Profile builder is unavailable")

    live_config = None
    aiostreams_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
    aio_candidates = [aiostreams_url]
    fb_aio = get_service_fallback_url(aiostreams_url)
    if fb_aio and fb_aio not in aio_candidates:
        aio_candidates.append(fb_aio)
    candidates = [
        os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
        os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
        "/data/aiostreams/aiostreams_install.json",
        "/data/aiostreams_install.json",
    ]
    install_uuid = _read_aiostreams_install_info(candidates).get("uuid")

    saved_env = read_saved_env()
    if install_uuid:
        for pw in dict.fromkeys(filter(None, (saved_env.get("ADDON_PASSWORD"), os.environ.get("ADDON_PASSWORD")))):
            if live_config:
                break
            for cur_aio in aio_candidates:
                try:
                    auth = base64.b64encode(f"{install_uuid}:{pw}".encode()).decode("ascii")
                    req = urllib.request.Request(
                        f"{cur_aio}/api/v1/user",
                        headers={"Authorization": f"Basic {auth}", "Accept": "application/json"}
                    )
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        res = json.load(resp)
                        if isinstance(res, dict) and res.get("success") and "userData" in res.get("data", {}):
                            live_config = res["data"]["userData"]
                            break
                except Exception:
                    pass

    saved_flags = derive_replica_flags(saved_env)
    return {
        "format": "aio-local-optimized-profile-v1",
        "animeReplicas": saved_flags["AIO_ANIME_REPLICAS"],
        "tunnelReplicas": saved_flags["AIO_TUNNEL_REPLICAS"],
        "providerKeys": sorted(
            key for key in ("REALDEBRID_API_KEY", "TORBOX_API_KEY", "ALLDEBRID_API_KEY",
                            "PREMIUMIZE_API_KEY", "DEBRIDLINK_API_KEY", "EASYDEBRID_API_KEY",
                            "OFFCLOUD_API_KEY", "SEEDR_API_KEY", "TMDB_API_KEY", "TVDB_API_KEY")
            if os.environ.get(key) or saved_env.get(key)
        ),
        "config": live_config if live_config is not None else build_export_profile(path, saved_env),
    }
def proxy_config(kind, base_url, origin_url=None):
    base_url = normalize_base_url(base_url or "https://aio.yourdomain.com")
    aiometa = derive_aiometadata_host(base_url)
    hostname = urllib.parse.urlsplit(base_url).hostname or "aio.yourdomain.com"
    meta_host = urllib.parse.urlsplit(aiometa).hostname or "aiometa.yourdomain.com"
    aio_host = base_url.split('://', 1)[-1].split(':', 1)[0]
    meta_slug = aiometa.split('://', 1)[-1].split(':', 1)[0]

    if kind == "tailscale":
        return (
            f"# ==============================================================================\n"
            f"# Tailscale (Private Tailnet via Serve, or Public via Funnel)\n"
            f"# ==============================================================================\n"
            f"# 1) Private access for your own devices (Tailnet only, automatic HTTPS):\n"
            f"tailscale serve --bg http://127.0.0.1:3001\n\n"
            f"# 2) OR public HTTPS access (for Stremio/friends without Tailscale installed):\n"
            f"tailscale funnel --bg http://127.0.0.1:3001\n\n"
            f"# Check your Tailscale HTTPS URL and copy it into Streaming address above:\n"
            f"tailscale status --json | grep -o '\"DNSName\":\"[^\"]*\"' | head -n1\n\n"
            f"# Keep the Setup Portal (:8088) and companion services private on loopback."
        )
    if kind == "wireguard":
        return (
            f"# ==============================================================================\n"
            f"# WireGuard VPN (Private Peer / Subnet Access — No Public Domain Needed)\n"
            f"# ==============================================================================\n"
            f"# Allow your WireGuard client/peer to reach only port 3001 on this host:\n"
            f"#   Streaming address: http://<this-host-wg-ip>:3001\n"
            f"#   Example peer [Interface] / [Peer] AllowedIPs:\n"
            f"[Peer]\n"
            f"PublicKey = <SERVER_PUBLIC_KEY>\n"
            f"Endpoint = <YOUR_HOME_PUBLIC_IP_OR_DDNS>:51820\n"
            f"AllowedIPs = <THIS_HOST_WG_IP>/32\n"
            f"PersistentKeepalive = 25\n\n"
            f"# Note: Keep :8088 (Setup Portal) restricted to trusted admin peers only."
        )
    if kind == "caddy":
        caddy_aio = base_url.replace('https://', '').replace('http://', '').rstrip('/')
        caddy_meta = aiometa.replace('https://', '').replace('http://', '').rstrip('/')
        return (
            f"# ==============================================================================\n"
            f"# Caddy Ingress: Web Player & AIOStreams (Single Host)\n"
            f"# ==============================================================================\n"
            f"{caddy_aio} {{\n"
            f"  # Optional: redirect root visits directly to the embedded Web Player\n"
            f"  @root path /\n"
            f"  redir @root /jellyfin/web/ 302\n\n"
            f"  reverse_proxy aiostreams:3000\n"
            f"}}\n\n"
            f"# AIOMetadata Ingress (Optional: only needed if using native Stremio app remotely)\n"
            f"# Note: Keep local when using the Web Player! AIOMetadata stays private on stremio-net.\n"
            f"{caddy_meta} {{\n"
            f"  reverse_proxy aiometadata:4005\n"
            f"}}"
        )
    if kind == "nginx":
        return (
            f"# ==============================================================================\n"
            f"# Nginx Ingress: Web Player & AIOStreams (Single Host)\n"
            f"# ==============================================================================\n"
            f"server {{\n"
            f"  server_name {hostname};\n"
            f"  listen 443 ssl http2;\n\n"
            f"  add_header X-Content-Type-Options \"nosniff\" always;\n"
            f"  add_header X-Frame-Options \"SAMEORIGIN\" always;\n"
            f"  add_header Referrer-Policy \"same-origin\" always;\n"
            f"  add_header Strict-Transport-Security \"max-age=31536000; includeSubDomains\" always;\n\n"
            f"  # Optional: redirect root visits directly to the embedded Web Player\n"
            f"  location = / {{\n"
            f"    return 302 /jellyfin/web/;\n"
            f"  }}\n\n"
            f"  location / {{\n"
            f"    proxy_pass http://aiostreams:3000;\n"
            f"    proxy_set_header Host $host;\n"
            f"    proxy_set_header X-Forwarded-Proto $scheme;\n"
            f"    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
            f"    proxy_read_timeout 3600s;\n"
            f"    proxy_buffering off;\n"
            f"  }}\n"
            f"}}\n\n"
            f"# AIOMetadata host (Optional: only needed if using native Stremio app remotely):\n"
            f"# server {{ server_name {meta_host}; listen 443 ssl http2; location / {{ proxy_pass http://aiometadata:4005; }} }}"
        )
    if kind == "traefik":
        return (
            f"# ==============================================================================\n"
            f"# Traefik Ingress Labels: Web Player & AIOStreams (Single Host)\n"
            f"# ==============================================================================\n"
            f"labels:\n"
            f"  - traefik.enable=true\n"
            f"  - traefik.http.routers.aiostreams.rule=Host(`{hostname}`)\n"
            f"  - traefik.http.services.aiostreams.loadbalancer.server.port=3000\n"
            f"  # AIOMetadata stays private on stremio-net. If native external Stremio is needed:\n"
            f"  # - traefik.http.routers.aiometadata.rule=Host(`{meta_host}`)\n"
            f"  # - traefik.http.services.aiometadata.loadbalancer.server.port=4005"
        )
    if kind == "cloudflare":
        subdomain = aio_host.split('.')[0] if '.' in aio_host else 'watch'
        domain_part = '.'.join(aio_host.split('.')[1:]) if '.' in aio_host else aio_host
        from tools.cloudflare_helper import recommend_cloudflare_origin, validate_service_url, _derive_aiometadata_origin
        env_vars = read_saved_env()
        topo = recommend_cloudflare_origin(env_vars=env_vars)
        resolved_origin = topo["recommended_origin"]
        if origin_url and str(origin_url).strip():
            resolved_origin = validate_service_url(str(origin_url))
        resolved_aiom_origin = _derive_aiometadata_origin(resolved_origin, topo["aiometadata_port"])
        aio_port = topo["aiostreams_port"]
        return (
            f"# ==============================================================================\n"
            f"# Cloudflare Zero Trust Tunnel Setup (Recommended — Zero Open Router Ports!)\n"
            f"# ==============================================================================\n"
            f"# 1. In Cloudflare Zero Trust Dashboard (dash.teams.cloudflare.com):\n"
            f"#    Navigate to Networks -> Tunnels -> 'Add a tunnel'.\n"
            f"# 2. Name your tunnel (e.g. 'aio-player') and copy the Tunnel Token.\n"
            f"# 3. In this Portal (Built-in Tunnel Hub):\n"
            f"#    Paste your Tunnel Token into the Cloudflare Tunnel Token field below\n"
            f"#    and click 'Save Tunnel Token' or 'Start Local Tunnel' (no manual file editing required!).\n"
            f"#\n"
            f"# 4. In Cloudflare Dashboard, add 1 Public Hostname under your tunnel:\n"
            f"#    • Subdomain: {subdomain}\n"
            f"#    • Domain: {domain_part}\n"
            f"#    • Type: HTTP\n"
            f"#    • URL: {resolved_origin} (External connector: port {aio_port}; built-in aio-tunnel only: http://aiostreams:3000)\n"
            f"#\n"
            f"# 5. Access your Web Player anywhere:\n"
            f"#    https://{aio_host}/jellyfin/web/\n"
            f"#    (AIOMetadata, Prowlarr, Zilean, and Portal remain 100% LOCAL & private!)\n"
            f"# ==============================================================================\n"
            f"# Alternative: Local config.yml ingress rules (CLI / self-managed cloudflared)\n"
            f"# ==============================================================================\n"
            f"tunnel: aio-local\n"
            f"credentials-file: /etc/cloudflared/credentials.json\n\n"
            f"ingress:\n"
            f"  # Web Player & AIOStreams Ingress (Single Host)\n"
            f"  - hostname: {aio_host}\n"
            f"    service: {resolved_origin}\n"
            f"  # Optional: only if using native Stremio app remotely outside your home network\n"
            f"  - hostname: {meta_slug}\n"
            f"    service: {resolved_aiom_origin}\n"
            f"  - service: http_status:404"
        )
    raise ValueError("Unsupported proxy format")


def _normalize_replica_updates(updates, saved=None):
    """Normalize replica flags, migrate legacy profiles, and derive tunnel replicas."""
    normalized = dict(updates)
    saved_env = saved if saved is not None else read_saved_env()
    has_incoming_legacy = LEGACY_COMPOSE_PROFILES_KEY in normalized
    if has_incoming_legacy:
        validate_legacy_profiles(normalized[LEGACY_COMPOSE_PROFILES_KEY])
    if has_incoming_legacy or LEGACY_COMPOSE_PROFILES_KEY in saved_env:
        try:
            migrated, _ = migrate_compose_profiles(saved_env, normalized)
        except Exception:
            migrated = {}
        normalized.pop(LEGACY_COMPOSE_PROFILES_KEY, None)
        for key, value in migrated.items():
            normalized.setdefault(key, value)
    for flag_key in ("AIO_ANIME_REPLICAS", "AIO_TUNNEL_REPLICAS"):
        if flag_key in normalized:
            val = str(normalized[flag_key]).strip()
            if val not in ("0", "1"):
                raise ValueError(f"{flag_key} must be 0 or 1")
            normalized[flag_key] = val
    if "CLOUDFLARE_TUNNEL_TOKEN" in normalized:
        normalized["AIO_TUNNEL_REPLICAS"] = "1" if str(normalized["CLOUDFLARE_TUNNEL_TOKEN"] or "").strip() else "0"
    elif str(saved_env.get("CLOUDFLARE_TUNNEL_TOKEN") or "").strip():
        normalized["AIO_TUNNEL_REPLICAS"] = "1"
    return normalized


def save_env_updates(updates):
    """Serialize concurrent portal writes and replace the file only when complete."""
    # Local import follows this file's convention for tools/* helpers.
    from tools.env_secrets import parse_env_line

    with ENV_LOCK:
        for k, v in updates.items():
            if not re.fullmatch(r"[A-Za-z0-9_]+", str(k)):
                raise ValueError("Invalid environment variable name")
            bad_chars = "\r\n\x00$'" if str(k) in EXTRA_SOURCES else "\r\n\x00$'\""
            if v is not None and (not isinstance(v, (str, int, float, bool))
                    or any(c in str(v) for c in bad_chars)):
                raise ValueError("Environment values must be single-line scalars without quotes or dollar interpolation")
        saved = read_saved_env()
        updates = _normalize_replica_updates(updates, saved=saved)
        if "ADDON_PASSWORD" in updates:
            prior = saved.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            if prior != updates["ADDON_PASSWORD"] or saved.get("AIO_PORTAL_MANAGED_PASSWORD") != "true":
                try:
                    current_status = setup_snapshot().get("status")
                except Exception:
                    current_status = SETUP_JOB.get("status")
                if saved.get("AIO_PASSWORD_PREVIOUS") and prior != updates["ADDON_PASSWORD"] and current_status == "running":
                    raise ValueError("Finish applying the previous password change before entering another password")
                saved_previous = saved.get("AIO_PASSWORD_PREVIOUS") or ""
                updates = {**updates,
                           "AIO_PORTAL_MANAGED_PASSWORD": "true",
                           "AIO_PASSWORD_PREVIOUS": prior if (not saved_previous
                                                              or saved_previous == updates["ADDON_PASSWORD"])
                           else saved_previous}
        target = ENV_PATH if os.path.isfile(ENV_PATH) else ENV_EXAMPLE_PATH
        lines = []
        if os.path.isfile(target):
            with open(target, encoding="utf-8") as source:
                lines = source.read().splitlines()
        active_keys = set()
        for line in lines:
            parsed = parse_env_line(line)
            if parsed is not None:
                active_keys.add(parsed[0])
        result, found = [], set()
        for line in lines:
            parsed = parse_env_line(line)
            if parsed is not None:
                key = parsed[0]
                if key == LEGACY_COMPOSE_PROFILES_KEY:
                    continue
                if key in updates:
                    if key not in found:
                        result.append(f"{key}={updates[key]}")
                        found.add(key)
                    continue
            elif line.lstrip().startswith("#"):
                comment_body = line.strip().lstrip("#").strip()
                comment_parsed = parse_env_line(comment_body)
                if (comment_parsed is not None
                        and comment_parsed[0] in updates
                        and comment_parsed[0] not in active_keys
                        and comment_parsed[0] not in found):
                    key = comment_parsed[0]
                    result.append(f"{key}={updates[key]}")
                    found.add(key)
                    continue
            result.append(line)
        result.extend(f"{key}={value}" for key, value in updates.items() if key not in found)
        target_path = os.path.realpath(ENV_PATH)
        target_dir = os.path.dirname(target_path) or os.path.dirname(ENV_PATH)
        descriptor, temporary = tempfile.mkstemp(prefix=".env-", dir=target_dir)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.write("\n".join(result) + "\n")
            os.replace(temporary, target_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        for key, value in updates.items():
            if not _is_protected_process_env(key) and value is not None:
                os.environ[str(key)] = str(value)
        os.environ.pop(LEGACY_COMPOSE_PROFILES_KEY, None)
        _ENV_CACHE.update(data={}, mtime=0.0, source="")

def normalize_base_url(url_str, default_port=3001):
    try:
        default_port = int(default_port)
        if not 1 <= default_port <= 65535:
            raise ValueError
    except (ValueError, TypeError):
        default_port = 3001
    if not url_str:
        return f"http://localhost:{default_port}"
    value = str(url_str).strip().rstrip("/")
    if "://" in value:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Use an HTTP or HTTPS server address without login details, queries or fragments")
        parsed.port  # Validate the port range.
        return f"{parsed.scheme}://{parsed.netloc.lower()}{parsed.path}"
    parsed = urllib.parse.urlsplit("//" + value)
    host = parsed.hostname or ""
    if not host or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid server address")
    try:
        local = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost" or "." not in host or host.endswith((".local", ".lan"))
    port = parsed.port
    if local:
        authority = parsed.netloc if port else parsed.netloc + f":{default_port}"
        return "http://" + authority + parsed.path
    return "https://" + value


def public_address_status(configured, published_port=3001, applied_url=None):
    """Report stored-address problems without deriving configuration from request headers."""
    try:
        port = int(published_port)
        if not 1 <= port <= 65535:
            raise ValueError
    except (ValueError, TypeError):
        port = 3001
    issue = None
    normalized = None
    try:
        normalized = normalize_base_url(configured, port)
        host = urllib.parse.urlsplit(normalized).hostname.lower().rstrip(".")
        if not configured:
            issue = "missing"
        elif host == "localhost" or host.endswith(".localhost"):
            issue = "loopback"
        elif host in ("aiostreams", "aiometadata", "portal", "comet"):
            issue = "internal"
        elif host == "yourdomain.com" or host.endswith(".yourdomain.com"):
            issue = "placeholder"
        else:
            try:
                address = ipaddress.ip_address(host)
                if address.is_loopback:
                    issue = "loopback"
                elif address.is_unspecified or address.is_link_local or address.is_multicast:
                    issue = "device-local"
            except ValueError:
                pass  # Private LAN addresses and local DNS names are valid client origins.
    except (ValueError, AttributeError):
        issue = "invalid"
    pending = False
    if applied_url and normalized:
        try:
            pending = normalize_base_url(applied_url, port) != normalized
        except ValueError:
            pending = True
    return {"configuredUrl": normalized, "publishedPort": port,
            "needsAttention": bool(issue or pending), "issue": issue,
            "pendingApply": pending,
            "message": ("Save an address reachable from your other devices, then connect the stack."
                        if issue else "Connect the stack to apply the saved server address."
                        if pending else "")}


def derive_aiometadata_host(base_url, explicit_host=None):
    if explicit_host and str(explicit_host).strip() not in ("http://localhost:4005", "http://127.0.0.1:4005", "http://aiometadata:4005", ""):
        host_str = str(explicit_host).strip().rstrip("/")
        if "yourdomain.com" not in host_str:
            return host_str
    if not base_url:
        return "http://localhost:4005"
    try:
        parsed = urllib.parse.urlsplit(base_url)
        scheme = parsed.scheme or "https"
        host = parsed.hostname or ""
        if host:
            try:
                is_local = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
            except ValueError:
                is_local = host == "localhost" or "." not in host or host.endswith((".local", ".lan"))
            if not is_local:
                parts = host.split(".")
                if parts[0] in ("aio", "aiostreams", "stremio"):
                    parts[0] = "aiometa"
                    aiom_host = ".".join(parts)
                else:
                    aiom_host = "aiometa." + host
                return f"{scheme}://{aiom_host}"
            else:
                return f"{scheme}://{'[' + host + ']' if ':' in host else host}:4005"
    except Exception:
        pass
    return "http://localhost:4005"


def dashboard_origin(configured, request_host, port, default_port, public_fallback=None):
    """Use the public address when set, otherwise use the portal's host and service port."""
    if configured:
        try:
            origin = normalize_base_url(configured)
        except ValueError:
            origin = "http://localhost"
        host = urllib.parse.urlsplit(origin).hostname
        if host not in ("localhost", "127.0.0.1", "::1", "aiostreams", "aiometadata") and not (
                host == "yourdomain.com" or host.endswith(".yourdomain.com")):
            return origin
    if public_fallback:
        return public_fallback
    try:
        parsed = urllib.parse.urlsplit(normalize_base_url("http://" + request_host))
        host = parsed.hostname if not parsed.path else "localhost"
    except ValueError:
        host = "localhost"
    if ":" in host:
        host = f"[{host}]"
    try:
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError("Invalid port")
    except (TypeError, ValueError):
        port = default_port
    return f"http://{host}:{port}"


def aiostreams_admin_url(base_url, configured_base_url, request_host, aiostreams_port):
    """URL for the AIOStreams admin SPA.

    When the configured BASE_URL host is the same host this portal was
    reached on, BASE_URL terminates at the portal, whose /admin serves
    the portal dashboard — so link the admin on AIOStreams' direct port
    instead (mirrors the service viewer's direct-port link). The admin
    SPA loads absolute asset/API paths, so embedding it under
    /service-proxy/ is unreliable.
    """
    admin_url = f"{base_url}/admin"
    configured_host = urllib.parse.urlsplit(configured_base_url or "").hostname
    request_hostname = urllib.parse.urlsplit(f"//{request_host or ''}").hostname
    if configured_host and request_hostname and configured_host == request_hostname:
        try:
            port = int(aiostreams_port)
            if not 1 <= port <= 65535:
                raise ValueError("Invalid port")
        except (TypeError, ValueError):
            port = 3001
        scheme = urllib.parse.urlsplit(base_url).scheme or "http"
        host = f"[{request_hostname}]" if ":" in request_hostname else request_hostname
        admin_url = f"{scheme}://{host}:{port}/admin"
    return admin_url


def service_ui_url(service, request_host, env, install_info=None):
    path = SERVICE_UI_PATHS.get(service)
    if path is None:
        return None
    suffix = service.upper().replace("-", "_")
    override = env.get(f"UI_{suffix}_URL") or os.environ.get(f"UI_{suffix}_URL")
    if override:
        try:
            return normalize_base_url(override)
        except ValueError:
            pass
    if service == "aiometadata":
        aiom_profile = env.get("AIOMETADATA_PROFILE_UUID") if "AIOMETADATA_PROFILE_UUID" in env else os.environ.get("AIOMETADATA_PROFILE_UUID")
        if aiom_profile and str(aiom_profile).strip():
            path = f"/stremio/{urllib.parse.quote(str(aiom_profile).strip(), safe='')}/configure"
        else:
            path = "/configure"
    elif service == "aiostreams":
        info = install_info if isinstance(install_info, dict) else {}
        raw_uuid = info.get("uuid") or env.get("DEFAULT_AIO_UUID") or os.environ.get("DEFAULT_AIO_UUID")
        raw_enc = info.get("encrypted_password") or info.get("encryptedPassword") or env.get("DEFAULT_AIO_ENCRYPTED_PASSWORD") or os.environ.get("DEFAULT_AIO_ENCRYPTED_PASSWORD")
        aios_uuid = str(raw_uuid).strip() if raw_uuid and str(raw_uuid).strip() not in ("null", "None", "") else ""
        aios_enc = str(raw_enc).strip() if raw_enc and str(raw_enc).strip() not in ("null", "None", "") else ""
        if aios_uuid and aios_enc:
            path = f"/stremio/{urllib.parse.quote(aios_uuid, safe='')}/{urllib.parse.quote(aios_enc, safe='')}/configure"
        elif aios_uuid:
            path = "/stremio/u/local/configure"
    address_key = {"aiostreams": "BASE_URL", "aiometadata": "AIOMETADATA_HOST"}.get(service)
    address = (env.get(address_key) or os.environ.get(address_key)) if address_key else None
    port = env.get(f"PORT_{suffix}") or os.environ.get(f"PORT_{suffix}")
    return dashboard_origin(address, request_host, port, HOST_PORT_MAP[service]) + path


def public_service_urls(base_url):
    parsed = urllib.parse.urlsplit(base_url)
    host = parsed.hostname or "localhost"
    try:
        is_local = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        is_local = host == "localhost" or "." not in host or host.endswith((".local", ".lan"))
    if ":" in host:
        host = f"[{host}]"
    ports = {}
    urls = {key: f"{parsed.scheme}://{host}:{port}" for key, port in ports.items()}
    if is_local:
        urls["AIOMETADATA_HOST"] = f"{parsed.scheme}://{host}:4005"
    else:
        urls["AIOMETADATA_HOST"] = derive_aiometadata_host(base_url)
    return urls


ANISKIP_CACHE = OrderedDict()
ANIME_ID_MAP_CACHE = OrderedDict()
ANISKIP_CACHE_LOCK = threading.Lock()
MAX_ANISKIP_CACHE_SIZE = 1024


def _cache_get(cache, key):
    with ANISKIP_CACHE_LOCK:
        if key in cache:
            cache.move_to_end(key)
            return True, cache[key]
    return False, None


def _cache_set(cache, key, value):
    with ANISKIP_CACHE_LOCK:
        if key in cache:
            cache.move_to_end(key)
        cache[key] = value
        while len(cache) > MAX_ANISKIP_CACHE_SIZE:
            cache.popitem(last=False)


def resolve_mal_id(raw_id, season=1):
    cache_key = (raw_id, int(season))
    hit, cached = _cache_get(ANIME_ID_MAP_CACHE, cache_key)
    if hit:
        return cached

    db_path = os.path.join(WEB_ROOT, "data", "postersplus", "anime_ids.db")
    if not os.path.isfile(db_path):
        return None
    conn = None
    try:
        clean_path = os.path.abspath(db_path).replace("\\", "/")
        if not clean_path.startswith("/"):
            clean_path = "/" + clean_path
        uri_path = f"file:{clean_path}?immutable=1"
        conn = sqlite3.connect(uri_path, uri=True)
        cur = conn.cursor()
        if raw_id.startswith("kitsu:"):
            k_id = int(raw_id.split(":")[1])
            cur.execute("SELECT mal_id FROM anime_mal_map WHERE kitsu_id = ?", (k_id,))
            row = cur.fetchone()
            mal_id = row[0] if row else None
            _cache_set(ANIME_ID_MAP_CACHE, cache_key, mal_id)
            return mal_id

        cur.execute("SELECT namespace, anime_id FROM anime_id_map WHERE imdb_id = ? AND season = ?", (raw_id, int(season)))
        row = cur.fetchone()
        if not row:
            cur.execute("SELECT namespace, anime_id FROM anime_id_map WHERE imdb_id = ?", (raw_id,))
            row = cur.fetchone()
        if not row:
            return None

        ns, aid = row[0], row[1]
        if ns == "kitsu":
            cur.execute("SELECT mal_id FROM anime_mal_map WHERE kitsu_id = ?", (aid,))
        elif ns == "anilist":
            cur.execute("SELECT mal_id FROM anime_mal_map WHERE anilist_id = ?", (aid,))
        else:
            return None
        res = cur.fetchone()
        mal_id = res[0] if res else None
        _cache_set(ANIME_ID_MAP_CACHE, cache_key, mal_id)
        return mal_id
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_aniskip_times(mal_id, episode=1, duration=0):
    cache_key = (mal_id, int(episode))
    now = time.monotonic()
    hit, entry = _cache_get(ANISKIP_CACHE, cache_key)
    if hit:
        stamp, data = entry
        if now - stamp < 86400:
            return data

    url = f"https://api.aniskip.com/v2/skip-times/{mal_id}/{episode}?types[]=op&types[]=ed&types[]=mixed-op&types[]=mixed-ed&types[]=recap&episodeLength={int(duration)}"
    req = urllib.request.Request(url, headers={"User-Agent": "AIO-Local-Stack/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode())
            _cache_set(ANISKIP_CACHE, cache_key, (now, data))
            return data
    except Exception:
        res = {"found": False}
        _cache_set(ANISKIP_CACHE, cache_key, (now, res))
        return res

def _validate_resolved_origin_ip(host):
    """Reject link-local, unspecified, or multicast targets after DNS resolution."""
    if not host:
        raise ValueError("Origin service URL is missing a hostname or IP.")
    lower = host.lower().rstrip(".")
    if lower in ("metadata", "metadata.google.internal"):
        raise ValueError("Origin service URL cannot target link-local or metadata endpoints.")
    try:
        ip_obj = ipaddress.ip_address(lower)
        ip_obj = getattr(ip_obj, "ipv4_mapped", None) or ip_obj
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise ValueError("Origin service URL cannot target link-local, unspecified, or multicast IP addresses.")
        return
    except ValueError as exc:
        if "Origin service URL" in str(exc):
            raise
    if lower in ("localhost", "host.docker.internal", "aiostreams", "aiometadata"):
        return
    try:
        infos = socket.getaddrinfo(lower, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Origin service URL host cannot be resolved.") from exc
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = sockaddr[0].split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
            ip_obj = getattr(ip_obj, "ipv4_mapped", None) or ip_obj
            if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
                raise ValueError("Origin service URL cannot resolve to link-local, unspecified, or multicast IP addresses.")
        except ValueError as exc:
            if "Origin service URL" in str(exc):
                raise


def _validate_origin_url(url_str):
    from tools.cloudflare_helper import validate_service_url
    normalized = validate_service_url(url_str)
    host = urllib.parse.urlsplit(normalized).hostname or ""
    _validate_resolved_origin_ip(host)
    return normalized


def is_safe_webhook_url(url_str):
    """Accept only Discord webhook endpoints, never arbitrary outbound targets."""
    if not isinstance(url_str, str) or not url_str or any(ord(c) <= 32 for c in url_str):
        return False, "Invalid Discord webhook URL"
    try:
        parsed = urllib.parse.urlsplit(url_str)
        if (parsed.scheme != "https" or parsed.hostname not in ("discord.com", "discordapp.com")
                or parsed.port not in (None, 443) or parsed.username is not None
                or parsed.password is not None or parsed.fragment):
            return False, "Use an HTTPS Discord webhook URL from Discord server settings"
        if not re.fullmatch(r"/api(?:/v[0-9]+)?/webhooks/[0-9]+/[A-Za-z0-9_-]+", parsed.path):
            return False, "Invalid Discord webhook endpoint"
        try:
            infos = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
        except OSError:
            infos = []
        for info in infos:
            raw_ip = info[4][0].split("%", 1)[0]
            ip_obj = ipaddress.ip_address(raw_ip)
            ip_obj = getattr(ip_obj, "ipv4_mapped", None) or ip_obj
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast or ip_obj.is_reserved:
                return False, "Discord webhook hostname resolved to a disallowed IP address"
    except ValueError:
        return False, "Invalid Discord webhook URL"
    return True, ""


def dispatch_webhook_notification(webhook_url, title, message, url=None):
    if not webhook_url:
        return False, "No webhook URL provided"
    safe, err = is_safe_webhook_url(webhook_url)
    if not safe:
        return False, err
    try:
        payload = {
            "content": f"**[AIO Simulcast Alert]** {title}\n{message}" + (f"\nWatch: {url}" if url else ""),
            "embeds": [{
                "title": title,
                "description": message,
                "url": url or os.environ.get("BASE_URL", "http://localhost:3001"),
                "color": 15115627,
                "footer": {"text": "AIO Local • Simulcast Alerts"}
            }]
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(webhook_url, data=data, headers={"Content-Type": "application/json", "User-Agent": "AIO-Stack-Notifier/1.0"})
        opener = urllib.request.build_opener(NoRedirectHandler())
        with opener.open(req, timeout=6) as resp:
            return True, f"Delivered (HTTP {resp.status})"
    except urllib.error.HTTPError as exc:
        return False, f"Discord rejected the notification (HTTP {exc.code})"
    except Exception:
        return False, "Unable to deliver notification to Discord"

# Timestamps start at -inf ("never probed"): 0.0 would look fresh while
# time.monotonic() is still under the TTL on a freshly booted host, and
# the cache would return the empty initial value without probing.
_STATUS_PROBE_CACHE = {"docker_ready": False, "aggregator_ready": False, "timestamp": float("-inf")}
_AIOSTREAMS_VERSION_CACHE = {"version": "", "timestamp": float("-inf")}
_AIOSTREAMS_LATEST_CACHE = {"version": "", "timestamp": float("-inf")}


def get_aiostreams_version(max_age=60.0, cache_only=False):
    """Return the AIOStreams version from its unauthenticated /api/v1/status.

    Cached for max_age seconds (a version only changes when the image is
    updated). Returns "" when AIOStreams is unreachable or reports no
    version, so callers show nothing rather than an error.
    """
    now = time.monotonic()
    if (now - _AIOSTREAMS_VERSION_CACHE["timestamp"]) < max_age:
        return _AIOSTREAMS_VERSION_CACHE["version"]
    if cache_only:
        return _AIOSTREAMS_VERSION_CACHE["version"]
    version = ""
    aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
    endpoints = [aio_url + "/api/v1/status"]
    fallback = get_service_fallback_url(endpoints[0])
    if fallback and fallback not in endpoints:
        endpoints.append(fallback)
    for endpoint in endpoints:
        try:
            with urllib.request.urlopen(endpoint, timeout=1) as resp:
                if resp.status != 200:
                    continue
                data = json.loads(resp.read().decode("utf-8", "ignore"))
                if isinstance(data, dict):
                    inner = data.get("data")
                    raw = (inner.get("version") if isinstance(inner, dict) else None) or data.get("version")
                    if isinstance(raw, str) and raw.strip():
                        version = raw.strip()
                        break
        except Exception:
            continue
    if version:
        # Only cache a version we actually found. Caching an empty
        # result after a failed fetch would hide a recovery for the
        # full TTL — and a concurrent failed fetch could poison the
        # cache for a caller that would otherwise succeed.
        _AIOSTREAMS_VERSION_CACHE.update(version=version, timestamp=now)
    return version


_ENGINE_SESSION_CACHE = {}
_ENGINE_SESSION_LOCK = threading.Lock()


def _aiostreams_admin_cookie(aio_base, password, max_age=3600.0, force=False):
    """Session cookie for AIOStreams dashboard APIs.

    /api/v1/dashboard/* requires the aiostreams.session cookie minted by
    POST /api/v1/auth/login; Authorization headers are never parsed there.
    Cached and only re-minted on expiry or rejection — login is
    rate-limited upstream, so never mint per request.
    """
    cache_key = (aio_base, password)
    with _ENGINE_SESSION_LOCK:
        now = time.monotonic()
        cached = _ENGINE_SESSION_CACHE.get(cache_key)
        if not force and cached and cached.get("cookie") and (now - cached.get("timestamp", float("-inf"))) < max_age:
            return cached["cookie"]
        payload = json.dumps({"username": "admin", "password": password}).encode("utf-8")
        req = urllib.request.Request(
            f"{aio_base}/api/v1/auth/login", data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            cookies = [part.split(";")[0] for part in (resp.headers.get_all("Set-Cookie") or []) if part]
        cookie = "; ".join(cookies)
        if cookie:
            # Drop stale entries for other passwords on this aio_base so rotation
            # doesn't leave old credentials in memory.
            for key in [k for k in _ENGINE_SESSION_CACHE if k[0] == aio_base and k != cache_key]:
                _ENGINE_SESSION_CACHE.pop(key, None)
            _ENGINE_SESSION_CACHE[cache_key] = {"cookie": cookie, "timestamp": time.monotonic()}
        return cookie


def _fetch_engine_status(endpoint, cookie):
    """GET the engine status payload; None means the session was rejected."""
    req = urllib.request.Request(endpoint, headers={"Cookie": cookie, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return None
        raise


def _engine_status_dto(data):
    """Reduce the engine status payload to the fields the portal card shows.

    Deliberately drops route.live/host/bind details, program.pid and raw
    error strings — they can contain proxy addresses and filesystem paths
    that must never reach a browser.
    """
    def _num(value):
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _str(value):
        return value if isinstance(value, str) and value.strip() else None

    def _dict(value):
        return value if isinstance(value, dict) else {}

    program = _dict(data.get("program"))
    info = _dict(program.get("info"))
    engines_in = _dict(data.get("engines"))
    library_in = _dict(data.get("library"))
    disk_in = _dict(data.get("disk"))
    disk_keys = {"usenet": ("cache", "nzbs", "rebuilt"), "torrent": ("cache", "downloads", "metadata")}
    engines = {}
    library = {}
    disk = {}
    for kind in ("usenet", "torrent"):
        engine = _dict(engines_in.get(kind))
        route = _dict(engine.get("route"))
        engines[kind] = {"state": _str(engine.get("state")) or "off", "via": _str(route.get("via"))}
        entry = _dict(library_in.get(kind))
        library[kind] = {"total": _num(entry.get("total")), "importing": _num(entry.get("importing"))}
        raw_disk = disk_in.get(kind)
        disk[kind] = {key: _num(raw_disk.get(key)) for key in disk_keys[kind]} if isinstance(raw_disk, dict) else None
    return {
        "available": True,
        "program": {
            "running": bool(program.get("running")),
            "version": _str(info.get("version")),
            "uptimeMs": _num(info.get("uptimeMs")),
        },
        "engines": engines,
        "library": library,
        "disk": disk,
    }


def _version_tuple(version):
    parts = []
    for piece in str(version or "").lstrip("vV").split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def get_aiostreams_latest_version(cache_only=False):
    """Return the latest upstream AIOStreams release version, if known.

    Cached for 24 hours after a successful GitHub lookup and 1 hour after a
    failed one (the attempt timestamp is always stored, so an offline
    install does not retry on every /api/env read). Returns "" when the
    lookup fails. The caller compares with the running version, so a
    failed lookup simply shows no update hint.
    """
    now = time.monotonic()
    cached = _AIOSTREAMS_LATEST_CACHE["version"]
    age = now - _AIOSTREAMS_LATEST_CACHE["timestamp"]
    if cached and age < 86400:
        return cached
    if not cached and age < 3600:
        return ""
    if cache_only:
        return cached
    latest = ""
    try:
        request = urllib.request.Request(
            "https://api.github.com/repos/Viren070/AIOStreams/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "aio-local-portal"},
        )
        with urllib.request.urlopen(request, timeout=5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
                tag = data.get("tag_name") if isinstance(data, dict) else None
                if isinstance(tag, str) and tag.strip():
                    latest = tag.strip().lstrip("vV")
    except Exception:
        latest = ""
    _AIOSTREAMS_LATEST_CACHE.update(version=latest, timestamp=now)
    return latest


BACKUP_LOCK = threading.Lock()
BACKUP_PERIODS = {"daily": 86400, "weekly": 604800}


def backup_schedule(now=None):
    """Read persistent deadlines without changing them when the dashboard refreshes."""
    now = int(time.time()) if now is None else now
    frequency = read_saved_env().get("BACKUP_SCHEDULE", "daily")
    path = Path(WEB_ROOT) / "backups" / ".schedule.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}
    last = saved.get("last")
    if frequency not in BACKUP_PERIODS:
        return {"frequency": "off", "last": last, "next": None, "status": "off"}
    if saved.get("frequency") == frequency and isinstance(saved.get("next"), int):
        return {key: saved.get(key) for key in ("frequency", "last", "next", "status")}
    return {"frequency": frequency, "last": last, "next": now + BACKUP_PERIODS[frequency], "status": "pending"}


def save_backup_schedule(schedule):
    directory = Path(WEB_ROOT) / "backups"
    if directory.is_symlink():
        raise ValueError("Unsafe backup location")
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / ".schedule.json"
    content = json.dumps(schedule)
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return
    fd, pending = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def scheduled_backup_tick(now=None):
    """Only back up settings automatically. Full DB snapshots stay administrator-initiated."""
    from tools.backup import create_backup
    now = int(time.time()) if now is None else now
    with BACKUP_LOCK:
        schedule = backup_schedule(now)
        if schedule["next"] is None or schedule["next"] > now:
            save_backup_schedule(schedule)
            return
        schedule.update(status="running", next=now + 3600)
        save_backup_schedule(schedule)
        try:
            with ENV_LOCK:
                create_backup(root=Path(WEB_ROOT), configuration_only=True)
            schedule.update(status="complete", last=now, next=now + BACKUP_PERIODS[schedule["frequency"]])
        except Exception:
            schedule.update(status="failed")
            raise
        finally:
            save_backup_schedule(schedule)


def backup_scheduler():
    while True:
        try:
            scheduled_backup_tick()
        except Exception:
            print("[PORTAL] Scheduled backup failed. Check backup storage and saved settings.", flush=True)
        time.sleep(60)


PORTAL_API_GET_PATHS = {
    "/api/setup-status", "/api/export-manifest", "/api/playback-readiness",
    "/api/integrations", "/api/maintenance",
    "/api/diagnostics/export", "/api/diagnostics",
    "/api/config-export", "/api/export-profile", "/api/export-aiometadata",
    "/api/profile-recommendation", "/api/update-plan", "/api/updates", "/api/proxy-config",
    "/api/status", "/api/manifest-info", "/api/env", "/api/logs",
    "/api/templates", "/api/backup", "/api/resources", "/api/health-stats", "/api/engine-status",
    "/api/watchdog", "/api/zilean", "/api/zilean-stats",
    "/api/lumiere/stats", "/api/yomi/stats", "/api/bypassarr/stats", "/api/backups", "/api/activity",
    "/api/lumiere/search",
    "/api/flaresolverr", "/api/benchmark", "/api/clean-cache",
    "/api/aniskip", "/api/health-stream", "/api/player-preferences",
    "/api/cloudflare/status", "/api/reachability", "/api/player-users", "/api/people",
}

PORTAL_API_POST_PATHS = {
    "/api/updates/run", "/api/updates/enable", "/api/updates/disable", "/api/updates/rollback",
    "/api/webhook-test", "/api/setup", "/api/repush-config", "/api/aiometadata/apply-template",
    "/api/validate-provider", "/api/test-provider", "/api/smoke-test", "/api/test-playback",
    "/api/config-import", "/api/save-env",
    "/api/env", "/api/save", "/api/restart",
    "/api/clean-cache", "/api/watchdog", "/api/backup", "/api/backups/prune", "/api/backups/restore",
    "/api/lumiere/rebuild", "/api/bypassarr/probe", "/api/player-preferences",
    "/api/cloudflare/push-dns", "/api/cloudflare/tunnel", "/api/reachability", "/api/player-users", "/api/people",
    "/api/config-bundle-raw",
}

_TELEMETRY_CACHE = {"data": None, "timestamp": 0.0, "lock": threading.Lock()}

def get_cached_watchdog_telemetry(max_age=3.0):
    """Retrieve cached telemetry payload to prevent thundering herd on live SSE streams."""
    now = time.monotonic()
    with _TELEMETRY_CACHE["lock"]:
        if _TELEMETRY_CACHE["data"] is not None and (now - _TELEMETRY_CACHE["timestamp"]) < max_age:
            return _TELEMETRY_CACHE["data"]
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.watchdog as stack_watchdog
            wd = stack_watchdog.probe_all_services(auto_restart=False)
            res_stats = {}
            try:
                import tools.resources as stack_res
                res_stats = stack_res.get_stack_resources(filter_aio=True)
            except Exception:
                res_stats = {}
            wd_norm = {
                **(wd if isinstance(wd, dict) else {}),
                "overall": (wd or {}).get("overall") or (wd or {}).get("overall_status") or "unknown",
            }
            data = {
                "timestamp": wd_norm.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                "resources": res_stats,
                "watchdog": wd_norm,
                "zilean": wd_norm.get("zilean_stats") or {},
                "indexer_health": wd_norm.get("indexer_health") or {},
            }
            _TELEMETRY_CACHE["data"] = data
            _TELEMETRY_CACHE["timestamp"] = now
            return data
        except Exception as e:
            if _TELEMETRY_CACHE["data"] is not None:
                return _TELEMETRY_CACHE["data"]
            # No probe data at all: report "unknown", not 0/0 healthy —
            # an empty result must not read as "everything failed" or
            # "everything fine".
            return {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "resources": {},
                "watchdog": {"healthy_count": 0, "total_probed": 0, "services": [], "overall": "unknown", "error": "Watchdog telemetry unavailable"},
                "zilean": {},
                "indexer_health": {},
            }

PREFERENCES_FILE = os.path.join(WEB_ROOT, "data/player_preferences.json")
_PLAYER_PREFS_MEMORY_CACHE = None

def get_player_preferences():
    global _PLAYER_PREFS_MEMORY_CACHE
    if _PLAYER_PREFS_MEMORY_CACHE is not None:
        return dict(_PLAYER_PREFS_MEMORY_CACHE)
    data = {}
    if os.path.isfile(PREFERENCES_FILE):
        try:
            with open(PREFERENCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass
    audio = data.get("audioLanguage") or data.get("audio_language") or "eng"
    audio_fb = data.get("audioFallback") or data.get("audio_fallback") or "jpn"
    sub_mode = data.get("subtitleMode") or data.get("subtitle_mode") or "forced"
    sub_lang = data.get("subtitleLanguage") or data.get("subtitle_language") or "eng"
    font_scale = data.get("fontScale") or data.get("font_scale") or 100

    normalized = {
        "audioLanguage": audio,
        "audio_language": audio,
        "audioFallback": audio_fb,
        "audio_fallback": audio_fb,
        "subtitleMode": sub_mode,
        "subtitle_mode": sub_mode,
        "subtitleLanguage": sub_lang,
        "subtitle_language": sub_lang,
        "fontScale": font_scale,
        "font_scale": font_scale,
    }
    _PLAYER_PREFS_MEMORY_CACHE = normalized
    return dict(normalized)

def save_player_preferences(prefs):
    global _PLAYER_PREFS_MEMORY_CACHE
    audio = prefs.get("audioLanguage") or prefs.get("audio_language") or "eng"
    audio_fb = prefs.get("audioFallback") or prefs.get("audio_fallback") or "jpn"
    sub_mode = prefs.get("subtitleMode") or prefs.get("subtitle_mode") or "forced"
    sub_lang = prefs.get("subtitleLanguage") or prefs.get("subtitle_language") or "eng"
    font_scale = prefs.get("fontScale") or prefs.get("font_scale") or 100

    normalized = {
        "audioLanguage": audio,
        "audio_language": audio,
        "audioFallback": audio_fb,
        "audio_fallback": audio_fb,
        "subtitleMode": sub_mode,
        "subtitle_mode": sub_mode,
        "subtitleLanguage": sub_lang,
        "subtitle_language": sub_lang,
        "fontScale": font_scale,
        "font_scale": font_scale,
    }
    try:
        os.makedirs(os.path.dirname(PREFERENCES_FILE), exist_ok=True)
        with open(PREFERENCES_FILE, "w", encoding="utf-8") as f:
            json.dump(normalized, f, indent=2)
        _PLAYER_PREFS_MEMORY_CACHE = normalized
    except OSError:
        pass

    return dict(normalized)


_AIOSTREAMS_LANG_MAP = {
    "english": "English", "eng": "English", "en": "English",
    "japanese": "Japanese", "jpn": "Japanese", "ja": "Japanese",
    "chinese": "Chinese", "chi": "Chinese", "zho": "Chinese", "zh": "Chinese",
    "russian": "Russian", "rus": "Russian", "ru": "Russian",
    "arabic": "Arabic", "ara": "Arabic", "ar": "Arabic",
    "portuguese": "Portuguese", "por": "Portuguese", "pt": "Portuguese",
    "portuguese (brazil)": "Portuguese (Brazil)", "pt-br": "Portuguese (Brazil)",
    "spanish": "Spanish", "spa": "Spanish", "es": "Spanish",
    "french": "French", "fre": "French", "fra": "French", "fr": "French",
    "german": "German", "ger": "German", "deu": "German", "de": "German",
    "italian": "Italian", "ita": "Italian", "it": "Italian",
    "korean": "Korean", "kor": "Korean", "ko": "Korean",
    "hindi": "Hindi", "hin": "Hindi", "hi": "Hindi",
    "bengali": "Bengali", "ben": "Bengali", "bn": "Bengali",
    "punjabi": "Punjabi", "pan": "Punjabi", "pa": "Punjabi",
    "marathi": "Marathi", "mar": "Marathi", "mr": "Marathi",
    "gujarati": "Gujarati", "guj": "Gujarati", "gu": "Gujarati",
    "tamil": "Tamil", "tam": "Tamil", "ta": "Tamil",
    "telugu": "Telugu", "tel": "Telugu", "te": "Telugu",
    "kannada": "Kannada", "kan": "Kannada", "kn": "Kannada",
    "malayalam": "Malayalam", "mal": "Malayalam", "ml": "Malayalam",
    "thai": "Thai", "tha": "Thai", "th": "Thai",
    "vietnamese": "Vietnamese", "vie": "Vietnamese", "vi": "Vietnamese",
    "indonesian": "Indonesian", "ind": "Indonesian", "id": "Indonesian",
    "turkish": "Turkish", "tur": "Turkish", "tr": "Turkish",
    "hebrew": "Hebrew", "heb": "Hebrew", "he": "Hebrew",
    "persian": "Persian", "fas": "Persian", "per": "Persian", "fa": "Persian",
    "ukrainian": "Ukrainian", "ukr": "Ukrainian", "uk": "Ukrainian",
    "greek": "Greek", "gre": "Greek", "ell": "Greek", "el": "Greek",
    "lithuanian": "Lithuanian", "lit": "Lithuanian", "lt": "Lithuanian",
    "latvian": "Latvian", "lav": "Latvian", "lv": "Latvian",
    "estonian": "Estonian", "est": "Estonian", "et": "Estonian",
    "polish": "Polish", "pol": "Polish", "pl": "Polish",
    "czech": "Czech", "ces": "Czech", "cze": "Czech", "cs": "Czech",
    "slovak": "Slovak", "slk": "Slovak", "slo": "Slovak", "sk": "Slovak",
    "hungarian": "Hungarian", "hun": "Hungarian", "hu": "Hungarian",
    "romanian": "Romanian", "ron": "Romanian", "rum": "Romanian", "ro": "Romanian",
    "bulgarian": "Bulgarian", "bul": "Bulgarian", "bg": "Bulgarian",
    "serbian": "Serbian", "srp": "Serbian", "sr": "Serbian",
    "croatian": "Croatian", "hrv": "Croatian", "hr": "Croatian",
    "slovenian": "Slovenian", "slv": "Slovenian", "sl": "Slovenian",
    "dutch": "Dutch", "dut": "Dutch", "nld": "Dutch", "nl": "Dutch",
    "danish": "Danish", "dan": "Danish", "da": "Danish",
    "finnish": "Finnish", "fin": "Finnish", "fi": "Finnish",
    "swedish": "Swedish", "swe": "Swedish", "sv": "Swedish",
    "norwegian": "Norwegian", "nor": "Norwegian", "no": "Norwegian",
    "malay": "Malay", "msa": "Malay", "may": "Malay", "ms": "Malay",
    "latino": "Latino", "dual audio": "Dual Audio", "dubbed": "Dubbed",
    "multi": "Multi", "original": "Original", "unknown": "Unknown",
}


class PlayerPrefsSyncError(RuntimeError):
    """Raised when syncing player preferences to AIOStreams fails."""

    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def _aiostreams_user_request(uuid, password, path, payload=None):
    """Call AIOStreams /api/v1/user with Basic auth and fallback URL support."""
    aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
    endpoints = [aio_url]
    fallback = get_service_fallback_url(aio_url)
    if fallback and fallback not in endpoints:
        endpoints.append(fallback)
    auth = base64.b64encode(f"{uuid}:{password}".encode("utf-8")).decode("ascii")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    method = "PUT" if payload is not None else "GET"

    last_exc = None
    for base in endpoints:
        req = urllib.request.Request(
            f"{base}{path}",
            data=body,
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                result = json.load(resp)
            if not isinstance(result, dict) or result.get("success") is not True:
                raise PlayerPrefsSyncError("AIOStreams did not accept the player preferences update.", 502)
            return result.get("data") or {}
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise PlayerPrefsSyncError(
                    "AIOStreams rejected the saved credentials. Apply your stack password in setup first.", 409
                ) from None
            if exc.code == 429:
                raise PlayerPrefsSyncError(
                    "AIOStreams is rate-limiting requests. Wait a moment and try again.", 429
                ) from None
            detail = ""
            try:
                err_body = json.loads(exc.read().decode("utf-8", "ignore"))
                if isinstance(err_body, dict):
                    detail = str(err_body.get("detail") or err_body.get("message") or "").strip()
            except Exception:
                pass
            if exc.code == 400 and detail:
                raise PlayerPrefsSyncError(f"AIOStreams rejected the configuration update: {detail}", 400) from None
            raise PlayerPrefsSyncError(
                f"AIOStreams returned HTTP {exc.code} while syncing player preferences.", 502
            ) from None
        except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
            last_exc = exc
            continue
    raise PlayerPrefsSyncError("Could not reach AIOStreams to sync player preferences.", 503) from last_exc


def merge_player_preferences_into_config(config, prefs):
    """Merge portal player preferences into an AIOStreams userData config dict."""
    updated = copy.deepcopy(config)
    user_audio = prefs.get("audioLanguage") or prefs.get("audio_language")
    if isinstance(user_audio, str):
        matched_audio = _AIOSTREAMS_LANG_MAP.get(user_audio.strip().lower())
        if matched_audio:
            updated["preferredLanguages"] = [matched_audio]
    # NOTE: AIOStreams v2.39.x has no subtitle-language field in userData
    # (verified live: unknown keys are stripped by its schema validator on
    # PUT), so subtitle/font prefs deliberately stay portal-local. Only
    # the audio language merges (preferredLanguages).
    return updated


def sync_player_preferences_to_aiostreams(prefs, uuid=None, password=None):
    """Fetch AIOStreams user config (?raw=true), merge player prefs, and PUT back."""
    if not uuid or not password:
        return False
    data = _aiostreams_user_request(uuid, password, "/api/v1/user?raw=true")
    user_data = data.get("userData") if isinstance(data, dict) else None
    if not isinstance(user_data, dict):
        raise PlayerPrefsSyncError("AIOStreams returned no saved configuration.", 502)
    updated = merge_player_preferences_into_config(user_data, prefs)
    updated["accessKey"] = password
    _aiostreams_user_request(uuid, password, "/api/v1/user", {"config": updated})
    return True


PEOPLE_SHORT_RE = re.compile(r"^/u/([a-z0-9][a-z0-9-]{0,31})(/.*)?$")
PEOPLE_BARE_RE = re.compile(r"^/([a-z0-9][a-z0-9-]{0,31})$")
PORTAL_RESERVED_SEGMENTS = frozenset({
    "api", "assets", "templates", "jellyfin", "stremio", "service-proxy",
    "watch", "u", "dashboard", "admin", "index.html", "favicon.ico",
    "app.webmanifest", "healthz", "ready", "version", "manifest-ready",
})
STREMIO_SHORT_LEAVES = frozenset({
    "manifest.json", "configure", "catalog", "stream", "meta", "subtitles",
})


def people_short_target(path):
    """Map a short people URL to its native AIOStreams target.

    /u/{username}/web/... and player API calls go to the jellyfin
    mount; manifest/catalog/stream/meta/subtitles/configure go to the
    stremio mount. Returns ("redirect"|"proxy", target) or None.
    """
    match = PEOPLE_SHORT_RE.match(path or "")
    if not match:
        return None
    alias, rest = match.group(1), match.group(2) or ""
    if rest in ("", "/"):
        return ("redirect", f"/u/{alias}/web/")
    leaf = rest.lstrip("/").split("/", 1)[0]
    if leaf in STREMIO_SHORT_LEAVES:
        return ("proxy", f"/stremio/u/{alias}{rest}")
    return ("proxy", f"/jellyfin/u/{alias}{rest}")


def redact_log_path(path):
    """Mask credential-bearing segments of profile URLs for access logs.

    /stremio/{uuid}/{encryptedPassword}/... and the /jellyfin/ twin embed
    a bearer credential; the base handler would log both segments.
    """
    return re.sub(r'/(stremio|jellyfin)/[^/\s]+/[^/\s]+', r'/\1/[REDACTED]', path)


class AppliancePortalHandler(http.server.SimpleHTTPRequestHandler):
    server_version = "AIO-Portal"
    sys_version = ""

    def version_string(self):
        return "AIO-Portal"

    def log_message(self, fmt, *args):
        # The base handler logs the full request line, and query strings can
        # carry access keys and other credentials (proxied service admin
        # redirects). Log the method and path only, with the query stripped
        # and any credential-bearing profile segments masked.
        try:
            peer = self.client_address[0]
        except Exception:
            peer = '-'
        sys.stderr.write('%s - - [%s] "%s %s"\n' % (
            peer, self.log_date_time_string(), self.command, redact_log_path(self.path.split('?', 1)[0])))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_ROOT, **kwargs)

    def _resolve_proxy_origin(self, env_vars=None):
        """Return configured separate proxy origin (PORTAL_PROXY_ORIGIN or derived from PORT_PORTAL_PROXY / PORTAL_PROXY_PORT)."""
        env = env_vars if isinstance(env_vars, dict) else {}
        explicit = (env.get("PORTAL_PROXY_ORIGIN") or os.environ.get("PORTAL_PROXY_ORIGIN") or "").strip()
        if explicit:
            try:
                return normalize_base_url(explicit)
            except ValueError:
                return None
        internal_proxy_port = _parse_proxy_port(env.get("PORTAL_PROXY_PORT") or os.environ.get("PORTAL_PROXY_PORT") or PROXY_PORT)
        if not internal_proxy_port:
            return None
        public_proxy_port = _parse_proxy_port(env.get("PORT_PORTAL_PROXY") or os.environ.get("PORT_PORTAL_PROXY") or internal_proxy_port)
        scheme = "https" if (self._is_trusted_proxy() and (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https") else "http"
        host = self._safe_request_host()
        return f"{scheme}://{host}:{public_proxy_port}"

    def _allowed_frame_ancestors(self):
        """Return CSP frame-ancestors value for proxied views."""
        if getattr(self, "_proxy_only_listener", False):
            # Allow framing by the main portal origin on the same host (honoring PORT_PORTAL host mapping).
            scheme = "https" if (self._is_trusted_proxy() and (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https") else "http"
            host = self._safe_request_host()
            raw_host_port = (os.environ.get("PORT_PORTAL") or "").strip()
            ports = [str(PORT)]
            try:
                hp = int(raw_host_port)
                if 1 <= hp <= 65535 and str(hp) not in ports:
                    ports.insert(0, str(hp))
            except (ValueError, TypeError):
                pass
            origins = " ".join(f"{scheme}://{host}:{p}" for p in ports)
            return f"'self' {origins}"
        return "'self'"

    def end_headers(self):
        if getattr(self, "_is_proxy_response", False):
            super().end_headers()
            return
        raw_path = urllib.parse.urlsplit(self.path).path if hasattr(self, "path") else ""
        norm_path = _normalize_request_path(raw_path) if raw_path else ""
        if norm_path in ("/", "/index.html", "/dashboard", "/admin", "/dashboard.html"):
            self.send_header("Set-Cookie", f"active_service_proxy=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; HttpOnly; SameSite=Lax{self._cookie_secure_suffix()}")
        if norm_path.startswith("/assets/") or "/assets/" in norm_path:
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        else:
            self.send_header("Cache-Control", "no-store")
        allow_frame = norm_path.startswith(("/service-proxy", "/watch", "/jellyfin", "/stremio", "/u/"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if allow_frame else "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        frame_ancestors = self._allowed_frame_ancestors() if allow_frame else "'none'"
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; media-src 'self' blob: http: https:; connect-src 'self'; frame-src 'self' http: https: about:; worker-src 'none'; manifest-src 'self'; form-action 'self'; frame-ancestors {frame_ancestors}; object-src 'none'; base-uri 'self'")
        super().end_headers()

    def read_json_body(self, max_size=65536):
        """Safely read and parse JSON request body with strict boundary limits."""
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len or 0)
        except (ValueError, TypeError):
            raise ValueError("Invalid Content-Length header")
        if length < 0:
            raise ValueError("Content-Length cannot be negative")
        if length > max_size:
            try:
                drain = min(length, 1024 * 1024)
                while drain > 0:
                    chunk = self.rfile.read(min(drain, 65536))
                    if not chunk:
                        break
                    drain -= len(chunk)
            except Exception:
                pass
            raise ValueError("Request body is too large")
        if length == 0:
            return {}
        try:
            body = self.rfile.read(length)
        except (OSError, ConnectionError) as e:
            raise ValueError("Failed to read request body") from e
        if not body or not body.strip():
            return {}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("Request body must be valid JSON") from e
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
        return payload

    def _is_trusted_proxy(self):
        return _is_trusted_proxy_ip(self.client_address[0])

    def _cookie_secure_suffix(self):
        """'; Secure' when this portal is reached over HTTPS, else ''.

        Fires when a trusted proxy asserts X-Forwarded-Proto: https, or
        when the saved BASE_URL is https and names this very host — the
        host match keeps a public https BASE_URL from forcing Secure
        onto a loopback http request, whose cookie browsers would then
        refuse to send back over plain http.
        """
        if self._is_trusted_proxy():
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            if proto == "https":
                return "; Secure"
        base_url = (os.environ.get("BASE_URL") or read_saved_env().get("BASE_URL", "") or "").strip()
        if base_url.lower().startswith("https://"):
            try:
                base_host = urllib.parse.urlsplit(base_url).hostname
            except ValueError:
                base_host = None
            if base_host and base_host.lower() == self._safe_request_host().strip("[]").lower():
                return "; Secure"
        return ""

    def _auth_client_key(self):
        peer = self.client_address[0]
        if self._is_trusted_proxy():
            raw_xff = self.headers.get("X-Forwarded-For", "")
            hops = [hop.strip() for hop in raw_xff.split(",") if hop.strip()]
            for hop in reversed(hops):
                if not _is_trusted_proxy_ip(hop):
                    return f"{peer}:{hop}"
        return peer

    def _safe_request_host(self):
        host_hdr = (self.headers.get("Host") or "localhost").strip()
        try:
            normalized = normalize_base_url(f"http://{host_hdr}")
            parsed = urllib.parse.urlsplit(normalized)
            if parsed.path or not parsed.hostname:
                return "localhost"
            host = parsed.hostname
            return f"[{host}]" if ":" in host else host
        except ValueError:
            return "localhost"

    def _origin_matches_target(self, url_value):
        try:
            parsed = urllib.parse.urlsplit(url_value)
            scheme = (parsed.scheme or "").lower()
            if scheme not in ("http", "https") or parsed.username or parsed.password:
                return False
            origin_host = (parsed.hostname or "").lower().rstrip(".")
            if not origin_host:
                return False
            origin_port = parsed.port
            if (scheme == "http" and origin_port == 443) or (scheme == "https" and origin_port == 80):
                return False
            effective_origin_port = origin_port if origin_port is not None else (443 if scheme == "https" else 80)
        except ValueError:
            return False

        raw_host = ""
        if self._is_trusted_proxy() and self.headers.get("X-Forwarded-Host"):
            raw_host = self.headers.get("X-Forwarded-Host", "").split(",")[0].strip()
        if not raw_host:
            raw_host = (self.headers.get("Host") or "").strip()
        if not raw_host:
            return False
        try:
            host_split = urllib.parse.urlsplit("//" + raw_host)
            if host_split.username or host_split.password or host_split.path or host_split.query or host_split.fragment:
                return False
            target_host = (host_split.hostname or "").lower().rstrip(".")
            if not target_host:
                return False
            target_port = host_split.port
        except ValueError:
            return False

        if origin_host != target_host:
            return False

        xfp = self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() if self._is_trusted_proxy() else ""
        if xfp in ("http", "https") and scheme != xfp:
            return False

        if target_port is not None:
            if (scheme == "http" and target_port == 443) or (scheme == "https" and target_port == 80):
                return False
            return effective_origin_port == target_port

        expected_port = 443 if scheme == "https" else 80
        return effective_origin_port == expected_port

    def _host_header_is_allowed(self):
        raw_host = (self.headers.get("Host") or "").strip()
        if not raw_host or any(c.isspace() for c in raw_host):
            return False
        try:
            host_split = urllib.parse.urlsplit("//" + raw_host)
            if host_split.username or host_split.password or host_split.path or host_split.query or host_split.fragment:
                return False
            _ = host_split.port
            host = (host_split.hostname or "").lower().rstrip(".")
        except ValueError:
            return False
        if not host:
            return False
        if host == "localhost" or host.endswith(".localhost"):
            return True
        try:
            ip = ipaddress.ip_address(host.split("%", 1)[0])
            if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
                return False
            return ip.is_loopback or ip.is_private
        except ValueError:
            pass
        saved = read_saved_env()
        base_url = saved.get("BASE_URL") or os.environ.get("BASE_URL") or ""
        if base_url:
            try:
                base_host = (urllib.parse.urlsplit(base_url).hostname or "").lower().rstrip(".")
                if base_host and host == base_host:
                    return True
            except ValueError:
                pass
        return False

    def request_origin_is_local(self):
        if not self._host_header_is_allowed():
            return False
        origin = self.headers.get("Origin")
        if origin:
            return self._origin_matches_target(origin)
        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
            return False
        referer = self.headers.get("Referer")
        if referer:
            return self._origin_matches_target(referer)
        if sec_fetch_site in ("same-origin", "none"):
            return True
        has_cookie = bool((self.headers.get("Cookie") or "").strip())
        ua = (self.headers.get("User-Agent") or "").lower()
        is_browser_ua = any(tok in ua for tok in ("mozilla/", "chrome/", "safari/", "firefox/", "edg/", "applewebkit/"))
        has_browser_sec_hdr = any(self.headers.get(h) for h in ("Sec-Fetch-Mode", "Sec-Fetch-Dest", "Sec-Fetch-User", "Sec-CH-UA"))
        if has_cookie or is_browser_ua or has_browser_sec_hdr:
            return False
        return True

    def authorize(self):
        raw_auth = os.environ.get("PORTAL_AUTH_REQUIRED") or read_saved_env().get("PORTAL_AUTH_REQUIRED", "true")
        # Fail closed: only an explicit opt-out ("false", "0", "no", "off")
        # disables auth. Typos, whitespace, and unrecognized values must
        # never leave the admin surface open.
        auth_required = raw_auth.strip().lower() not in ("false", "0", "no", "off")
        if not auth_required:
            return True
        password = read_saved_env().get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD")
        if not password:
             # If auth is required but no password is set, fail.
             self.send_error(401, "No authentication password configured.")
             return False
        client = self._auth_client_key()
        expected = "Basic " + base64.b64encode(
            ("admin:" + password).encode()
        ).decode()
        auth_header = self.headers.get("Authorization", "")
        with AUTH_LOCK:
            now = time.monotonic()
            if len(AUTH_FAILURES) > 100:
                for ip in list(AUTH_FAILURES.keys()):
                    stamps = [s for s in AUTH_FAILURES[ip] if now - s < AUTH_FAILURE_WINDOW]
                    if stamps:
                        AUTH_FAILURES[ip] = stamps
                    else:
                        AUTH_FAILURES.pop(ip, None)
            recent = [stamp for stamp in AUTH_FAILURES.get(client, []) if now - stamp < AUTH_FAILURE_WINDOW]
            if len(recent) >= AUTH_FAILURE_LIMIT:
                rate_limited = True
                authorized = False
            else:
                rate_limited = False
                authorized = hmac.compare_digest(auth_header.encode(), expected.encode())
                if authorized:
                    AUTH_FAILURES.pop(client, None)
                else:
                    recent.append(now)
                    AUTH_FAILURES[client] = recent
                    if len(AUTH_FAILURES) > 1024:
                        overflow = len(AUTH_FAILURES) - 1024
                        oldest = sorted(AUTH_FAILURES.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[:overflow]
                        for old_ip, _ in oldest:
                            AUTH_FAILURES.pop(old_ip, None)
        if rate_limited:
            self.send_error(429, "Too many authentication attempts")
            return False
        if authorized:
            return True
        if self.command == "POST":
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
                if 0 < length <= 65536:
                    self.rfile.read(length)
                elif length > 65536:
                    self.rfile.read(65536)
            except Exception:
                pass
        self.close_connection = True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="AIOStreams Portal"')
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()
        return False

    def send_head(self):
        # SimpleHTTPRequestHandler otherwise exposes .env, databases and .git,
        # including through HEAD requests, encoded paths and symbolic links.
        try:
            clean_path = urllib.parse.unquote(self.path.split("?", 1)[0].split("#", 1)[0])
            if "\x00" in clean_path or any(ord(c) < 32 for c in clean_path):
                self.send_error(404)
                return None
            target = pathlib.Path(self.translate_path(self.path)).resolve()
            root = pathlib.Path(WEB_ROOT).resolve()
            relative = target.relative_to(root)
        except (ValueError, OSError):
            self.send_error(404)
            return None
        allowed = (relative.as_posix() in ("index.html", "dashboard.html")
                   or (relative.parts and relative.parts[0] in ("assets", "templates")
                       and target.suffix.lower() in (".json", ".png", ".jpg", ".jpeg", ".svg", ".webp", ".css", ".js")))
        if not allowed or not target.is_file() or any(p.startswith(".") for p in relative.parts):
            url_parts = urllib.parse.urlsplit(self.path)
            if self.check_proxy_referer_fallback(url_parts.path, url_parts.query):
                return None
            self.send_error(404)
            return None
        if (relative.as_posix() in ("index.html", "dashboard.html")
                or (relative.parts and relative.parts[0] == "templates")) and not self.authorize():
            return None
        return super().send_head()

    def proxy_to_service(self, service, subpath, query="", is_alias=False, watch_base=None):
        # Every dispatch path, including cookie/referer fallbacks, shares this gate.
        if not self.authorize():
            return
        if self.command not in ("GET", "HEAD", "OPTIONS") and not self.request_origin_is_local():
            self._drain_small_body()
            self.json_response({"error": "Cross-origin proxy request rejected"}, 403)
            return
        if service not in INTERNAL_SERVICE_TARGETS:
            self.send_error(404, f"Service '{service}' not found")
            return

        container, internal_port, default_host_port = INTERNAL_SERVICE_TARGETS[service]
        env_vars = read_saved_env()
        custom_port_var = f"PORT_{service.upper().replace('-', '_')}"
        host_port = _safe_port(env_vars.get(custom_port_var) or os.environ.get(custom_port_var), default_host_port)

        candidates = []
        for c in (f"http://{container}:{internal_port}", f"http://127.0.0.1:{host_port}"):
            if c not in candidates:
                candidates.append(c)

        normalized_subpath = "/" + subpath.lstrip("/") if subpath else "/"
        query_str = f"?{query}" if query else ""
        rel_url = f"{normalized_subpath}{query_str}"

        try:
            content_length = int(self.headers.get("Content-Length") or 0)
        except (ValueError, TypeError):
            self.send_error(400, "Invalid Content-Length")
            return
        if content_length < 0:
            self.send_error(400, "Invalid Content-Length")
            return
        if content_length > 32 * 1024 * 1024:
            self.send_error(413, "Request body too large")
            return
        body = self.rfile.read(content_length) if content_length > 0 else None

        hop_by_hop = {
            "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
            "te", "trailers", "transfer-encoding", "upgrade", "host",
            "authorization",
        }
        forward_headers = {k: v for k, v in self.headers.items() if k.lower() not in hop_by_hop}
        forward_headers["X-Forwarded-For"] = self.client_address[0]
        xfp = self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() if self._is_trusted_proxy() else ""
        forward_headers["X-Forwarded-Proto"] = xfp if xfp in ("http", "https") else "http"
        forward_headers["X-Forwarded-Host"] = self.headers.get("Host", "localhost")
        forward_headers["Accept-Encoding"] = "identity"

        if service == "prowlarr":
            if "x-api-key" not in [k.lower() for k in forward_headers]:
                prowlarr_key = env_vars.get("PROWLARR_API_KEY") or os.environ.get("PROWLARR_API_KEY") or ""
                forward_headers["X-Api-Key"] = prowlarr_key
        elif service == "aiostreams" and normalized_subpath.startswith("/api/v1/user"):
            addon_pw = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            install_info = _read_aiostreams_install_info([
                os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
                os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
                "/data/aiostreams/aiostreams_install.json",
                "/data/aiostreams_install.json",
            ])
            aio_uuid = str(install_info.get("uuid") or env_vars.get("DEFAULT_AIO_UUID") or "").strip()
            if aio_uuid and addon_pw and aio_uuid not in ("null", "None"):
                creds = base64.b64encode(f"{aio_uuid}:{addon_pw}".encode("utf-8")).decode("ascii")
                forward_headers["Authorization"] = f"Basic {creds}"
        elif service == "aiometadata" and self.command == "POST" and normalized_subpath.startswith("/api/config/load/"):
            addon_pw = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            if addon_pw:
                try:
                    parsed_body = json.loads(body.decode("utf-8")) if body else {}
                    if isinstance(parsed_body, dict) and not parsed_body.get("password"):
                        parsed_body["password"] = addon_pw
                        parsed_body["addonPassword"] = addon_pw
                        body = json.dumps(parsed_body).encode("utf-8")
                        forward_headers["Content-Type"] = "application/json"
                        forward_headers["Content-Length"] = str(len(body))
                except Exception:
                    pass

        def _rewrite_proxy_location(loc_header, code):
            if loc_header and code in (301, 302, 303, 307, 308):
                parsed_loc = urllib.parse.urlsplit(loc_header)
                if not parsed_loc.netloc or parsed_loc.netloc in (f"{container}:{internal_port}", f"127.0.0.1:{host_port}", f"localhost:{host_port}"):
                    loc_path = parsed_loc.path or "/"
                    if is_alias:
                        if loc_path.startswith("/jellyfin") or loc_path.startswith("/stremio/"):
                            new_loc = loc_path
                        else:
                            new_loc = "/jellyfin" + ("/" + loc_path.lstrip("/") if loc_path else "/")
                    elif service == "prowlarr" and loc_path.startswith("/service-proxy/prowlarr"):
                        # Prowlarr already includes its urlBase in Location headers; pass through as-is.
                        new_loc = loc_path
                    else:
                        new_loc = f"/service-proxy/{service}" + ("/" + loc_path.lstrip("/") if loc_path else "/")
                    if parsed_loc.query:
                        new_loc += f"?{parsed_loc.query}"
                    return new_loc
            return loc_header

        def _emit_proxy_headers(code, headers_obj, location_val=None, cookies=(), content_len=None, close_conn=False):
            self.send_response(code)
            scope_path = "/" if (is_alias or self.path.startswith("/stremio/")) else f"/service-proxy/{service}/"
            has_csp_frame_ancestors = False
            for k, v in headers_obj.items():
                k_lower = k.lower()
                if k_lower in ("transfer-encoding", "content-length", "connection", "accept-ranges"):
                    continue
                if k_lower == "x-frame-options":
                    if not getattr(self, "_proxy_only_listener", False):
                        self.send_header("X-Frame-Options", "SAMEORIGIN")
                    continue
                if k_lower == "content-security-policy":
                    ancestors = self._allowed_frame_ancestors()
                    if re.search(r"frame-ancestors\s+", v, flags=re.I):
                        v = re.sub(r"frame-ancestors\s+[^;]+;?", f"frame-ancestors {ancestors};", v, flags=re.I)
                    else:
                        v = f"{v.rstrip('; ')}; frame-ancestors {ancestors};"
                    has_csp_frame_ancestors = True
                    self.send_header(k, v)
                    continue
                if k_lower == "referrer-policy":
                    self.send_header("Referrer-Policy", "same-origin")
                    continue
                if k_lower == "location" and location_val:
                    self.send_header("Location", location_val)
                    continue
                if k_lower == "set-cookie":
                    parts = [p.strip() for p in v.split(";") if p.strip()]
                    if parts:
                        kept = [parts[0]]
                        has_samesite = False
                        has_secure = False
                        for attr in parts[1:]:
                            attr_l = attr.lower()
                            if attr_l.startswith("path=") or attr_l.startswith("domain="):
                                continue
                            if attr_l.startswith("samesite="):
                                has_samesite = True
                            if attr_l == "secure":
                                has_secure = True
                            kept.append(attr)
                        kept.append(f"Path={scope_path}")
                        if not has_samesite:
                            kept.append("SameSite=Lax")
                        if not has_secure and self._cookie_secure_suffix():
                            kept.append("Secure")
                        self.send_header("Set-Cookie", "; ".join(kept))
                    continue
                self.send_header(k, v)

            for raw_sc in cookies:
                parts = [p.strip() for p in raw_sc.split(";") if p.strip()]
                if parts:
                    kept = [parts[0]]
                    has_samesite = False
                    for attr in parts[1:]:
                        attr_l = attr.lower()
                        if attr_l.startswith("path=") or attr_l.startswith("domain=") or attr_l == "secure":
                            continue
                        if attr_l.startswith("samesite="):
                            has_samesite = True
                        kept.append(attr)
                    kept.append(f"Path={scope_path}")
                    if not has_samesite:
                        kept.append("SameSite=Lax")
                    if self._cookie_secure_suffix():
                        kept.append("Secure")
                    self.send_header("Set-Cookie", "; ".join(kept))

            self.send_header("Set-Cookie", f"active_service_proxy={service}; Path=/; HttpOnly; SameSite=Lax{self._cookie_secure_suffix()}")

            if getattr(self, "_proxy_only_listener", False):
                if not has_csp_frame_ancestors:
                    self.send_header("Content-Security-Policy", f"frame-ancestors {self._allowed_frame_ancestors()};")
            elif "x-frame-options" not in [k.lower() for k in headers_obj.keys()]:
                self.send_header("X-Frame-Options", "SAMEORIGIN")

            if content_len is not None:
                self.send_header("Content-Length", str(content_len))
            if close_conn:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()

        def _stream_oversized_response(upstream_resp, code, headers_obj, initial_chunk=None, known_cl=None):
            self._is_proxy_response = True
            try:
                loc_val = _rewrite_proxy_location(headers_obj.get("Location"), code)
                _emit_proxy_headers(
                    code,
                    headers_obj,
                    location_val=loc_val,
                    cookies=extra_set_cookies,
                    content_len=known_cl,
                    close_conn=(known_cl is None),
                )
                if self.command != "HEAD":
                    if initial_chunk:
                        self.wfile.write(initial_chunk)
                    while True:
                        piece = upstream_resp.read(65536)
                        if not piece:
                            break
                        self.wfile.write(piece)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                self._is_proxy_response = False

        def _consume_upstream(upstream_resp, code, headers_obj):
            if code in (204, 304) or (100 <= code < 200):
                return b"", False
            raw_cl = headers_obj.get("Content-Length")
            if raw_cl is not None:
                try:
                    cl_val = int(raw_cl)
                except (ValueError, TypeError):
                    cl_val = -1
                if cl_val > _MAX_PROXY_BUFFER_BYTES:
                    _stream_oversized_response(upstream_resp, code, headers_obj, known_cl=cl_val)
                    return None, True
            chunk = upstream_resp.read(_MAX_PROXY_BUFFER_BYTES + 1)
            if len(chunk) > _MAX_PROXY_BUFFER_BYTES:
                _stream_oversized_response(upstream_resp, code, headers_obj, initial_chunk=chunk, known_cl=None)
                return None, True
            return chunk, False

        status_code = None
        resp_headers = None
        response_data = None
        last_error = None
        active_base = None
        extra_set_cookies = []

        for base in candidates:
            target_url = f"{base}{rel_url}"
            try:
                req = urllib.request.Request(
                    target_url,
                    data=body,
                    headers=forward_headers,
                    method=self.command
                )
                try:
                    with _PROXY_OPENER.open(req, timeout=10) as resp:
                        status_code = resp.status
                        resp_headers = resp.headers
                        response_data, streamed = _consume_upstream(resp, status_code, resp_headers)
                        active_base = base
                        if streamed:
                            return
                        break
                except urllib.error.HTTPError as e:
                    status_code = e.code
                    resp_headers = e.headers
                    response_data, streamed = _consume_upstream(e, status_code, resp_headers)
                    active_base = base
                    if streamed:
                        return
                    break
            except Exception as e:
                last_error = e
                continue

        if (service in ("bttrsubs", "aiostreams") and active_base
                and status_code in (301, 302, 303, 307, 308)
                and "/login" in (resp_headers.get("Location") or "")):
            addon_pw = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            if addon_pw:
                try:
                    if service == "bttrsubs":
                        login_body = urllib.parse.urlencode({"password": addon_pw, "next": normalized_subpath}).encode("utf-8")
                        login_req = urllib.request.Request(
                            f"{active_base}/login",
                            data=login_body,
                            headers={"Content-Type": "application/x-www-form-urlencoded"},
                            method="POST",
                        )
                    else:
                        login_body = json.dumps({"username": "admin", "password": addon_pw}).encode("utf-8")
                        login_req = urllib.request.Request(
                            f"{active_base}/api/v1/auth/login",
                            data=login_body,
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                    login_headers = None
                    try:
                        with _PROXY_OPENER.open(login_req, timeout=5) as lresp:
                            login_headers = lresp.headers
                    except urllib.error.HTTPError as le:
                        if le.code in (301, 302, 303, 307, 308):
                            login_headers = le.headers
                    if login_headers:
                        raw_cookies = login_headers.get_all("Set-Cookie") or []
                        cookie_pairs = [c.split(";", 1)[0].strip() for c in raw_cookies if "=" in c.split(";", 1)[0]]
                        if cookie_pairs:
                            extra_set_cookies = raw_cookies
                            existing_cookie = forward_headers.get("Cookie", "").strip()
                            merged = "; ".join([p for p in [existing_cookie] + cookie_pairs if p])
                            forward_headers["Cookie"] = merged
                            retry_req = urllib.request.Request(
                                f"{active_base}{rel_url}",
                                data=body,
                                headers=forward_headers,
                                method=self.command,
                            )
                            try:
                                with _PROXY_OPENER.open(retry_req, timeout=10) as rresp:
                                    status_code = rresp.status
                                    resp_headers = rresp.headers
                                    response_data, streamed = _consume_upstream(rresp, status_code, resp_headers)
                                    if streamed:
                                        return
                            except urllib.error.HTTPError as re_err:
                                status_code = re_err.code
                                resp_headers = re_err.headers
                                response_data, streamed = _consume_upstream(re_err, status_code, resp_headers)
                                if streamed:
                                    return
                except Exception:
                    pass

        if status_code is None:
            self._is_proxy_response = True
            try:
                self.send_response(502)
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                accept = self.headers.get("Accept", "")
                if "application/json" in accept and "text/html" not in accept:
                    self.send_header("Content-Type", "application/json")
                    err_bytes = json.dumps({
                        "error": "Bad Gateway",
                        "service": service,
                        "detail": f"Could not connect to {service} internally: {type(last_error).__name__}"
                    }).encode()
                    self.send_header("Content-Length", str(len(err_bytes)))
                    self.end_headers()
                    self.wfile.write(err_bytes)
                else:
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    html_msg = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(service)} Initializing</title>
<style>
body {{ background: #0b0f19; color: #e2e8f0; font-family: system-ui, -apple-system, sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }}
.card {{ background: #131b2e; border: 1px solid #1e293b; border-radius: 12px; padding: 32px; max-width: 440px; text-align: center; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }}
h2 {{ margin-top: 0; color: #38bdf8; font-size: 1.25rem; font-weight: 700; }}
p {{ color: #94a3b8; font-size: 0.9rem; line-height: 1.5; }}
.spinner {{ width: 32px; height: 32px; border: 3px solid #334155; border-top-color: #38bdf8; border-radius: 50%; animation: spin 1s linear infinite; margin: 0 auto 16px; }}
@keyframes spin {{ to {{ transform: rotate(360deg); }} }}
button {{ background: #0284c7; color: #fff; border: none; padding: 10px 20px; border-radius: 6px; cursor: pointer; font-weight: 600; margin-top: 14px; }}
button:hover {{ background: #0369a1; }}
</style></head>
<body><div class="card"><div class="spinner"></div><h2>Connecting to {html.escape(service)}</h2><p>The container is currently initializing on the internal Docker network. Please wait a moment and retry.</p><button onclick="location.reload()">Retry Connection</button></div></body></html>"""
                    err_bytes = html_msg.encode("utf-8")
                    self.send_header("Content-Length", str(len(err_bytes)))
                    self.end_headers()
                    self.wfile.write(err_bytes)
            finally:
                self._is_proxy_response = False
            return

        location = _rewrite_proxy_location(resp_headers.get("Location"), status_code)

        no_body = status_code in (204, 304) or (100 <= status_code < 200)
        content_encoding = (resp_headers.get("Content-Encoding") or "").strip().lower()
        is_encoded = bool(content_encoding and content_encoding != "identity")
        content_type = resp_headers.get("Content-Type", "")
        if not no_body and not is_encoded and response_data and "text/html" in content_type.lower():
            try:
                encoding = "utf-8"
                match = re.search(r"charset=([a-zA-Z0-9_-]+)", content_type, re.I)
                if match:
                    encoding = match.group(1)
                html_text = response_data.decode(encoding, errors="replace")
                is_root_stremio = self.path.startswith("/stremio/")
                if is_alias:
                    if watch_base:
                        base_href = watch_base
                    else:
                        mount_match = re.match(r"^(/jellyfin/([^/]+)/([^/]+))(/web(?:/|$)|/|$)", normalized_subpath)
                        if mount_match and mount_match.group(2).lower() != "web":
                            base_href = mount_match.group(1) + ("/web/" if mount_match.group(4).startswith("/web") else "/")
                        else:
                            base_href = "/jellyfin/web/" if "/web" in normalized_subpath else "/jellyfin/"
                elif is_root_stremio:
                    base_href = "/"
                else:
                    base_href = f"/service-proxy/{service}/"

                if service == "prowlarr":
                    html_text = re.sub(r"(urlBase:\s*['\"])(['\"])", r"\1/service-proxy/prowlarr\2", html_text)
                    html_text = re.sub(r'((?:href|src)=["\'])/(Content/|index-[^"\']+)', r'\1/service-proxy/prowlarr/\2', html_text)
                if not is_alias and not is_root_stremio:
                    # Root-absolute asset URLs (/ui/..., /assets/...) in service
                    # pages would otherwise resolve against the portal origin.
                    html_text = rewrite_root_absolute_urls(html_text, service, "html")
                    html_text = re.sub(
                        r'<meta\s+name=["\']referrer["\']\s+content=["\']no-referrer["\']\s*/?>',
                        '<meta name="referrer" content="same-origin">',
                        html_text,
                        flags=re.I,
                    )

                if is_alias and getattr(self, "_proxy_only_listener", False) and "</body" in html_text.lower():
                    html_text = re.sub(r"(</body>)", r'<script src="/__aio_hud.js" defer></script>\1', html_text, count=1, flags=re.I)
                if "<base" not in html_text.lower():
                    base_tag = f'<base href="{base_href}">'
                    if "<head" in html_text.lower():
                        html_text = re.sub(r"(<head[^>]*>)", r"\1" + base_tag, html_text, count=1, flags=re.I)
                    elif "<html" in html_text.lower():
                        html_text = re.sub(r"(<html[^>]*>)", r"\1<head>" + base_tag + "</head>", html_text, count=1, flags=re.I)
                    else:
                        html_text = base_tag + html_text
                response_data = html_text.encode(encoding)
            except Exception:
                pass
        elif not no_body and not is_encoded and response_data and not is_alias and "text/css" in content_type.lower():
            try:
                encoding = "utf-8"
                match = re.search(r"charset=([a-zA-Z0-9_-]+)", content_type, re.I)
                if match:
                    encoding = match.group(1)
                css_text = response_data.decode(encoding, errors="replace")
                response_data = rewrite_root_absolute_urls(css_text, service, "css").encode(encoding)
            except Exception:
                pass

        if not no_body and not is_encoded and response_data and service == "prowlarr" and (normalized_subpath == "/initialize.json" or normalized_subpath.startswith("/initialize.json")):
            try:
                init_data = json.loads(response_data.decode("utf-8"))
                if isinstance(init_data, dict):
                    if not init_data.get("urlBase"):
                        init_data["urlBase"] = "/service-proxy/prowlarr"
                    if not init_data.get("apiRoot", "").startswith("/service-proxy/prowlarr"):
                        init_data["apiRoot"] = "/service-proxy/prowlarr/api/v1"
                    response_data = json.dumps(init_data).encode("utf-8")
            except Exception:
                pass

        self._is_proxy_response = True
        try:
            _emit_proxy_headers(
                status_code,
                resp_headers,
                location_val=location,
                cookies=extra_set_cookies,
                content_len=(None if no_body or response_data is None else len(response_data)),
            )
            if not no_body and self.command != "HEAD" and response_data:
                self.wfile.write(response_data)
        finally:
            self._is_proxy_response = False

    def handle_people_short_route(self, path, query=""):
        target = people_short_target(path)
        if target is None:
            return False
        kind, destination = target
        if kind == "redirect":
            self.send_response(302)
            self.send_header("Location", destination + (f"?{query}" if query else ""))
            self.end_headers()
            return True
        self.proxy_to_service("aiostreams", destination, query, is_alias=True)
        return True

    def _people_bare_alias(self, path):
        match = PEOPLE_BARE_RE.match(path or "")
        if not match or match.group(1) in PORTAL_RESERVED_SEGMENTS:
            return False
        try:
            from tools.people import known_aliases
            return match.group(1) in known_aliases()
        except Exception:
            return False

    def handle_proxy_route(self, path, query=""):
        if path.startswith("/u/"):
            if not self.handle_people_short_route(path, query):
                self.send_error(404, "Not Found")
            return
        if path in ("/service-proxy", "/service-proxy/"):
            self.send_error(404, "Specify a service: /service-proxy/<service>/")
            return
        if path.startswith("/service-proxy/"):
            rest = path[len("/service-proxy/"):]
            service, sep, subpath = rest.partition("/")
            if not sep:
                if any(ord(c) < 32 or ord(c) == 127 for c in service + query):
                    self.send_error(400, "Invalid redirect target")
                    return
                if service not in INTERNAL_SERVICE_TARGETS:
                    self.send_error(404, "Service not found")
                    return
                qs = f"?{query}" if query else ""
                self.send_response(302)
                self.send_header("Location", f"/service-proxy/{service}/{qs}")
                self.end_headers()
                return
            self.proxy_to_service(service, "/" + subpath, query, is_alias=False)
            return
        if path.startswith("/stremio/"):
            self.proxy_to_service("aiostreams", path, query, is_alias=False)
            return
        if path == "/jellyfin" or path.startswith("/jellyfin/"):
            self.proxy_to_service("aiostreams", path, query, is_alias=True)
            return

    def get_active_service_from_request(self):
        clean_path = _normalize_request_path(urllib.parse.urlsplit(self.path).path)
        is_portal_static = (
            (clean_path.startswith("/assets/") or clean_path.startswith("/templates/"))
            and os.path.isfile(os.path.join(WEB_ROOT, clean_path.lstrip("/")))
        )
        if (is_portal_static
                or clean_path in ("/", "/index.html", "/dashboard", "/admin", "/dashboard.html", "/app.webmanifest", "/favicon.ico")
                or clean_path in PORTAL_API_GET_PATHS or clean_path in PORTAL_API_POST_PATHS):
            return None, False
        referer = self.headers.get("Referer", "")
        if referer:
            try:
                ref_path = _normalize_request_path(urllib.parse.urlsplit(referer).path)
            except ValueError:
                ref_path = ""
            match = re.match(r"^/service-proxy/([a-zA-Z0-9_-]+)(?:/|$)", ref_path)
            if match and match.group(1) in INTERNAL_SERVICE_TARGETS:
                return match.group(1), False
            if (ref_path == "/jellyfin" or ref_path.startswith("/jellyfin/") or ref_path.startswith("/u/")) and "aiostreams" in INTERNAL_SERVICE_TARGETS:
                return "aiostreams", True
            if ref_path.startswith("/stremio/") and "aiostreams" in INTERNAL_SERVICE_TARGETS:
                return "aiostreams", False
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            match = re.search(r"(?:^|;\s*)active_service_proxy=([a-zA-Z0-9_-]+)", cookie_header)
            if match and match.group(1) in INTERNAL_SERVICE_TARGETS:
                return match.group(1), False
        return None, False

    def check_proxy_referer_fallback(self, path, query=""):
        service, is_alias = self.get_active_service_from_request()
        if service:
            self.proxy_to_service(service, path, query, is_alias=is_alias)
            return True
        return False

    def do_OPTIONS(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)
        if path.startswith("/service-proxy") or path == "/jellyfin" or path.startswith("/jellyfin/") or path.startswith("/u/") or path.startswith("/stremio/"):
            self.handle_proxy_route(path, url_parts.query)
            return
        if self.check_proxy_referer_fallback(path, url_parts.query):
            return
        if path == "/api/aniskip":
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            return
        if not self.request_origin_is_local():
            self.send_error(403, "Cross-origin requests are not allowed")
            return
        self.send_response(200)
        self.end_headers()

    def _get_jellyfin_credentials(self):
        """Return (uuid, encrypted_password) from install data or env, or (None, None)."""
        install_info = _read_aiostreams_install_info([
            os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
            os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
            "/data/aiostreams/aiostreams_install.json",
            "/data/aiostreams_install.json",
        ])
        env_vars = read_saved_env()
        raw_uuid = install_info.get("uuid") or env_vars.get("DEFAULT_AIO_UUID")
        raw_enc = (install_info.get("encrypted_password") or install_info.get("encryptedPassword")
                   or env_vars.get("DEFAULT_AIO_ENCRYPTED_PASSWORD"))
        uuid = str(raw_uuid).strip() if raw_uuid and str(raw_uuid).strip() not in ("null", "None", "") else None
        enc = str(raw_enc).strip() if raw_enc and str(raw_enc).strip() not in ("null", "None", "") else None
        return uuid, enc

    def handle_watch_route(self, subpath, query):
        """Launch the native player using the currently provisioned profile.

        The portal link stays stable, but the redirect opens AIOStreams' native
        player URL, which includes the profile identifier and encrypted token.
        """
        jellyfin_enabled = (
            read_saved_env().get("JELLYFIN_ENABLED") or
            os.environ.get("JELLYFIN_ENABLED", "true")
        ).lower() not in ("false", "0", "no")

        if not jellyfin_enabled:
            body = (
                b"<!DOCTYPE html><html lang=en><head><meta charset=utf-8>"
                b"<meta name=viewport content='width=device-width,initial-scale=1.0'>"
                b"<title>Media Player Offline</title><style>"
                b"body{background:#0b0f17;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:1.5rem;box-sizing:border-box;}"
                b".card{background:#151e2a;border:1px solid rgba(255,255,255,0.1);border-radius:12px;padding:2.5rem;max-width:480px;text-align:center;box-shadow:0 12px 32px rgba(0,0,0,0.5);}"
                b"h2{margin:0 0 1rem;color:#f8fafc;font-size:1.4rem;}"
                b"p{color:#94a3b8;font-size:0.95rem;line-height:1.5;margin:0 0 1.75rem;}"
                b"a.btn{display:inline-block;background:#3b82f6;color:#fff;padding:0.7rem 1.4rem;border-radius:8px;text-decoration:none;font-weight:500;font-size:0.95rem;transition:background 0.2s;}"
                b"a.btn:hover{background:#2563eb;}"
                b"</style></head><body><div class=card>"
                b"<h2>Media Player Disabled</h2>"
                b"<p>The integrated media player is currently disabled in your AIO stack settings. Enable Jellyfin in the portal settings to activate it.</p>"
                b"<a href='/' class=btn>Return to Portal &rarr;</a>"
                b"</div></body></html>"
            )
            self.send_response(503)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        uuid, encrypted_password = self._get_jellyfin_credentials()

        if not uuid or not encrypted_password:
            # Credentials not ready yet — stack may not be set up
            body = (
                b"<!DOCTYPE html><html lang=en><head><meta charset=utf-8>"
                b"<meta name=viewport content='width=device-width,initial-scale=1.0'>"
                b"<title>Media Player Setup Required</title><style>"
                b"body{background:#0b0f17;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:1.5rem;box-sizing:border-box;}"
                b".card{background:#151e2a;border:1px solid rgba(255,255,255,0.1);border-radius:12px;padding:2.5rem;max-width:480px;text-align:center;box-shadow:0 12px 32px rgba(0,0,0,0.5);}"
                b"h2{margin:0 0 1rem;color:#f8fafc;font-size:1.4rem;}"
                b"p{color:#94a3b8;font-size:0.95rem;line-height:1.5;margin:0 0 1.75rem;}"
                b"a.btn{display:inline-block;background:#3b82f6;color:#fff;padding:0.7rem 1.4rem;border-radius:8px;text-decoration:none;font-weight:500;font-size:0.95rem;transition:background 0.2s;}"
                b"a.btn:hover{background:#2563eb;}"
                b"</style></head><body><div class=card>"
                b"<h2>Stack Setup Not Complete</h2>"
                b"<p>Initial stack setup has not been finalized yet. Complete your setup in the AIO portal to provision your media credentials.</p>"
                b"<a href='/' class=btn>Open Setup Portal &rarr;</a>"
                b"</div></body></html>"
            )
            self.send_response(503)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Redirect /watch to native Jellyfin Web Player on the AIOStreams port (3001)
        env_vars = read_saved_env()
        base_url = env_vars.get("BASE_URL") or os.environ.get("BASE_URL")
        raw_host = self._safe_request_host()
        raw_port = env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", "3001")
        try:
            aio_port = int(raw_port)
            if not 1 <= aio_port <= 65535:
                aio_port = 3001
        except (TypeError, ValueError):
            aio_port = 3001
        xfp = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        proto = "https" if ((self._is_trusted_proxy() and xfp == "https") or (base_url and base_url.lower().startswith("https://"))) else "http"

        if base_url and not _is_default_internal_base_url(base_url):
            aio_base = normalize_base_url(base_url, aio_port).rstrip("/")
        else:
            aio_base = f"{proto}://{raw_host}:{aio_port}"

        qs = f"?{query}" if query else ""
        sub = subpath.lstrip("/")
        if not sub or sub == "web" or sub == "web/":
            target = f"{aio_base}/jellyfin/{uuid}/{encrypted_password}/web/{qs}"
        else:
            stripped = re.sub(r"^web(?=/|$)", "", sub).lstrip("/")
            target = f"{aio_base}/jellyfin/{uuid}/{encrypted_password}/web/{stripped}{qs}"
        if any(ord(c) < 32 for c in target):
            self.send_error(400, "Invalid redirect target")
            return

        self.send_response(302)
        self.send_header("Location", target)
        self.end_headers()
        return

    def handle_api_aniskip(self, query_str):
        query = urllib.parse.parse_qs(query_str)
        raw_id = (query.get("id") or [""])[0].strip()
        cors_headers = {"Access-Control-Allow-Origin": "*"}
        if len(raw_id) > 100 or not re.fullmatch(r"[a-zA-Z0-9:_.-]*", raw_id):
            self.json_response({"found": False, "reason": "No anime ID mapping"}, headers=cors_headers)
            return
        try:
            season = int((query.get("season") or ["1"])[0] or 1)
        except (ValueError, TypeError):
            season = 1
        season = max(1, min(season, 10000))
        try:
            episode = int((query.get("episode") or ["1"])[0] or 1)
        except (ValueError, TypeError):
            episode = 1
        episode = max(1, min(episode, 100000))
        try:
            duration = float((query.get("duration") or ["0"])[0] or 0)
            if math.isnan(duration) or math.isinf(duration) or duration < 0:
                duration = 0.0
        except (ValueError, TypeError):
            duration = 0.0
        duration = min(duration, 86400.0)

        if ":" in raw_id:
            parts = raw_id.split(":")
            if raw_id.startswith("kitsu:"):
                raw_id = f"kitsu:{parts[1]}"
                if len(parts) >= 3:
                    try:
                        episode = int(parts[2])
                    except ValueError:
                        pass
            else:
                raw_id = parts[0]
                if len(parts) >= 3:
                    try:
                        season = int(parts[1])
                        episode = int(parts[2])
                    except ValueError:
                        pass

        mal_id = resolve_mal_id(raw_id, season)
        if not mal_id:
            self.json_response({"found": False, "reason": "No anime ID mapping"}, headers=cors_headers)
            return

        resp = dict(get_aniskip_times(mal_id, episode, duration))
        resp["malId"] = mal_id
        self.json_response(resp, headers=cors_headers)

    def handle_app_webmanifest(self):
        manifest = {
            "name": "AIOStreams Local Appliance",
            "short_name": "AIOStreams",
            "description": "All-In-One Local Stremio & Media Engine Hub",
            "start_url": "/dashboard",
            "display": "standalone",
            "background_color": "#0b0f17",
            "theme_color": "#1e293b",
            "icons": [
                {
                    "src": "/assets/favicon.ico",
                    "sizes": "64x64 32x32 24x24 16x16",
                    "type": "image/x-icon"
                }
            ]
        }
        body = json.dumps(manifest, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _service_candidate_urls(self, url):
        endpoints = [url]
        fb = get_service_fallback_url(url)
        if fb and fb not in endpoints:
            endpoints.append(fb)
        return endpoints

    def handle_ready(self):
        try:
            base = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
            for ep in self._service_candidate_urls(base + "/api/v1/status"):
                try:
                    with urllib.request.urlopen(ep, timeout=2):
                        self.json_response({"status": "ready", "dependencies": {"aiostreams": "ready"}})
                        return
                except Exception:
                    pass
            raise OSError("aiostreams not ready")
        except (OSError, ValueError, urllib.error.URLError):
            self.json_response({"status": "starting", "dependencies": {"aiostreams": "unavailable"}}, 503)

    def _fetch_aiostreams_manifest(self, timeout=3, require_resources=False):
        base = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
        env = read_saved_env()
        install_info = _read_aiostreams_install_info([
            os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
            os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
            "/data/aiostreams/aiostreams_install.json",
            "/data/aiostreams_install.json",
        ])
        aio_uuid = str(install_info.get("uuid") or env.get("DEFAULT_AIO_UUID") or "").strip()
        aio_enc = str(install_info.get("encrypted_password") or install_info.get("encryptedPassword") or env.get("DEFAULT_AIO_ENCRYPTED_PASSWORD") or "").strip()
        paths = []
        if aio_uuid and aio_enc and aio_uuid not in ("null", "None") and aio_enc not in ("null", "None"):
            paths.append(f"/stremio/{aio_uuid}/{aio_enc}/manifest.json")
        paths.append("/stremio/u/local/manifest.json")
        for path in paths:
            for ep in self._service_candidate_urls(base + path):
                try:
                    with urllib.request.urlopen(ep, timeout=timeout) as response:
                        manifest = json.load(response)
                        if isinstance(manifest, dict) and manifest.get("id") and (not require_resources or manifest.get("resources")):
                            return manifest
                except Exception:
                    pass
        return None

    def handle_manifest_ready(self):
        try:
            manifest = self._fetch_aiostreams_manifest(timeout=3, require_resources=True)
            if not manifest:
                raise ValueError("Manifest is incomplete")
            self.json_response({"status": "ready", "manifest": manifest.get("id")})
        except (OSError, ValueError, TypeError, json.JSONDecodeError, urllib.error.URLError):
            self.json_response({"status": "starting", "manifest": "unavailable"}, 503)

    def handle_api_export_manifest(self):
        try:
            manifest = self._fetch_aiostreams_manifest(timeout=5, require_resources=False)
            if not manifest:
                raise ValueError("Manifest not ready")
            self.json_response(
                manifest,
                headers={"Content-Disposition": 'attachment; filename="aio-local-manifest.json"'},
                indent=2,
            )
        except Exception:
            self.json_response({"error": "The manifest is not ready. Complete setup first."}, 503)

    def handle_api_integrations(self):
        try:
            with ThreadPoolExecutor(max_workers=10) as pool:
                integrations = list(pool.map(probe_integration, INTEGRATIONS))
                infra = list(pool.map(probe_integration, INFRA_SERVICES))
            env = read_saved_env()
            request_host = self._safe_request_host()
            install_info = _read_aiostreams_install_info([
                os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
                os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
                "/data/aiostreams/aiostreams_install.json",
                "/data/aiostreams_install.json",
            ])
            for item, (_, service, _, _) in zip(integrations + infra, INTEGRATIONS + INFRA_SERVICES):
                if not item.get("enabled", True):
                    continue
                ui_url = service_ui_url(service, request_host, env, install_info=install_info if service == "aiostreams" else None)
                if ui_url:
                    item["uiUrl"] = ui_url
                if service == "aiostreams":
                    aio_uuid = str(install_info.get("uuid") or env.get("DEFAULT_AIO_UUID") or "").strip()
                    aio_enc = str(install_info.get("encrypted_password") or install_info.get("encryptedPassword") or env.get("DEFAULT_AIO_ENCRYPTED_PASSWORD") or "").strip()
                    if aio_uuid and aio_enc and aio_uuid not in ("null", "None") and aio_enc not in ("null", "None"):
                        item["proxyUrl"] = f"/stremio/{urllib.parse.quote(aio_uuid, safe='')}/{urllib.parse.quote(aio_enc, safe='')}/configure"
                    else:
                        item["proxyUrl"] = "/stremio/u/local/configure"
                else:
                    proxy_path = SERVICE_UI_PATHS.get(service)
                    if service == "aiometadata" and env.get("AIOMETADATA_PROFILE_UUID"):
                        aiom_uuid = str(env["AIOMETADATA_PROFILE_UUID"]).strip()
                        if aiom_uuid:
                            proxy_path = f"/stremio/{urllib.parse.quote(aiom_uuid, safe='')}/configure"
                    if proxy_path is not None:
                        item["proxyUrl"] = f"/service-proxy/{service}{proxy_path}"
            for item in infra:
                item["infra"] = True
            for item in integrations:
                if item.get("host") == "bttrsubs":
                    item["configured"] = bool(env.get("BTTRSUBS_MANIFEST_URL"))
            payload_out = {"integrations": integrations + infra}
            proxy_origin = self._resolve_proxy_origin(env)
            if proxy_origin:
                payload_out["proxyOrigin"] = proxy_origin
            self.json_response(payload_out)
        except Exception:
            self.json_response({"error": "Internal server error occurred while checking integrations."}, 500)

    def handle_api_diagnostics_export(self):
        body = generate_diagnostics_report().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="aio-diagnostics-report.txt"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_api_export_profile(self):
        try:
            self.json_response(
                optimized_profile_export(),
                headers={"Content-Disposition": 'attachment; filename="aio-local-optimized-profile.json"'},
                indent=2,
            )
        except (OSError, RuntimeError, TypeError, ValueError):
            self.json_response({"error": "The optimized profile is not available yet."}, 503)

    def handle_api_export_aiometadata(self):
        try:
            aiom_base = os.environ.get("AIOMETADATA_URL", "http://aiometadata:4005").rstrip("/")
            env_vars = read_saved_env()
            profile_uuid = env_vars.get("AIOMETADATA_PROFILE_UUID")
            addon_pw = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            config_data = None
            if profile_uuid:
                for target_url in self._service_candidate_urls(f"{aiom_base}/api/config/load/{profile_uuid}"):
                    try:
                        req = urllib.request.Request(
                            target_url,
                            data=json.dumps({"password": addon_pw, "addonPassword": addon_pw}).encode(),
                            headers={"Content-Type": "application/json"},
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            res = json.load(resp)
                            if isinstance(res, dict) and res.get("success") and isinstance(res.get("config"), dict):
                                config_data = res.get("config")
                                break
                    except Exception:
                        pass

            if not config_data:
                raw_tmpl = (env_vars.get("AIOMETADATA_TEMPLATE") or "tamtaro-aiometadata-with-anime.json").strip()
                tmpl_aliases = {
                    "with-anime": "tamtaro-aiometadata-with-anime.json",
                    "without-anime": "tamtaro-aiometadata-without-anime.json",
                    "grabberhawk": "grabberhawk-aiometadata-config.json",
                    "usenet-only": "tamtaro-aiometadata-without-anime.json",
                    "usenet-only.json": "tamtaro-aiometadata-without-anime.json",
                }
                raw_tmpl = tmpl_aliases.get(raw_tmpl.lower(), raw_tmpl)
                tmpl_name = os.path.basename(raw_tmpl)
                if not tmpl_name or tmpl_name.startswith(".") or ".." in tmpl_name:
                    tmpl_name = "tamtaro-aiometadata-with-anime.json"
                tmpl_dir = (Path(WEB_ROOT) / "templates" / "aiometadata-configs").resolve()
                tmpl_path = (tmpl_dir / tmpl_name).resolve()
                if not tmpl_path.is_file() or not tmpl_path.is_relative_to(tmpl_dir):
                    tmpl_path = (tmpl_dir / "tamtaro-aiometadata-with-anime.json").resolve()
                if not tmpl_path.is_file():
                    repo_dir = (Path(__file__).resolve().parents[2] / "templates" / "aiometadata-configs").resolve()
                    repo_candidate = (repo_dir / tmpl_name).resolve()
                    if not repo_candidate.is_file() or not repo_candidate.is_relative_to(repo_dir):
                        repo_candidate = (repo_dir / "tamtaro-aiometadata-with-anime.json").resolve()
                    if repo_candidate.is_file():
                        tmpl_path = repo_candidate
                if tmpl_path.is_file():
                    with open(tmpl_path, "r", encoding="utf-8") as f:
                        raw = json.load(f)
                        config_data = raw.get("config", raw)

            if not config_data:
                raise ValueError("AIOMetadata configuration not ready")

            self.json_response(
                config_data,
                headers={"Content-Disposition": 'attachment; filename="aio-local-aiometadata-profile.json"'},
                indent=2,
            )
        except Exception:
            self.json_response({"error": "AIOMetadata configuration export failed."}, 503)

    def handle_api_profile_recommendation(self):
        try:
            with open("/proc/meminfo", encoding="ascii") as meminfo:
                memory_kb = int(next(line.split()[1] for line in meminfo if line.startswith("MemTotal:")))
        except (OSError, StopIteration, ValueError):
            memory_kb = 0
        memory_gb = memory_kb / 1024 / 1024
        anime_replicas = "0" if memory_gb and memory_gb < 8 else "1"
        profile = "core" if anime_replicas == "0" else "core + anime"
        self.json_response({
            "recommendedProfile": profile,
            "recommendedAnimeReplicas": anime_replicas,
            "AIO_ANIME_REPLICAS": anime_replicas,
            "memoryGb": round(memory_gb, 1),
            "cpuCount": os.cpu_count() or 1,
        })

    def handle_api_proxy_config(self, query_str):
        query = urllib.parse.parse_qs(query_str)
        try:
            config = proxy_config(
                query.get("format", ["caddy"])[0],
                query.get("base_url", [""])[0],
                origin_url=query.get("origin_url", [None])[0],
            )
        except ValueError as error:
            self.json_response({"error": str(error)}, 400)
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(config.encode())
        except OSError:
            return

    def handle_root_manifest_redirect(self):
        env_vars = read_saved_env()
        base_url = env_vars.get("BASE_URL") or os.environ.get("BASE_URL")
        raw_port = env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", "3001")
        try:
            aio_port = int(raw_port)
            if not 1 <= aio_port <= 65535:
                aio_port = 3001
        except (TypeError, ValueError):
            aio_port = 3001
        if base_url and not _is_default_internal_base_url(base_url):
            target = f"{normalize_base_url(base_url, aio_port).rstrip('/')}/stremio/u/local/manifest.json"
        else:
            raw_host = self._safe_request_host()
            xfp = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            proto = "https" if (self._is_trusted_proxy() and xfp == "https") else "http"
            target = f"{proto}://{raw_host}:{aio_port}/stremio/u/local/manifest.json"
        self.redirect_response(target)

    def _handle_api_setup_status(self):
        try:
            self.json_response(redact_setup_snapshot(setup_snapshot()))
        except (OSError, ValueError):
            self.json_response({"error": "Compose controller is not available yet."}, 503)

    def _run_get_json_action(self, fn, error_message):
        try:
            self.json_response(fn())
        except Exception:
            self.json_response({"error": error_message}, 500)

    def do_GET(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)

        if path == "/watch":
            if not self.authorize():
                return
            qs = f"?{url_parts.query}" if url_parts.query else ""
            self.redirect_response(f"/watch/{qs}")
            return
        if path.startswith("/watch/"):
            if not self.authorize():
                return
            self.handle_watch_route(path[len("/watch"):] or "/", url_parts.query)
            return

        if self._is_proxy_path(path):
            if not self.authorize():
                return
            self.handle_proxy_route(path, url_parts.query)
            return

        if self._people_bare_alias(path):
            if not self.authorize():
                return
            self.redirect_response(f"/u/{path[1:]}/web/")
            return

        public_routes = {
            "/api/aniskip": lambda: self.handle_api_aniskip(url_parts.query),
            "/app.webmanifest": self.handle_app_webmanifest,
            "/healthz": lambda: self.json_response({"status": "ok", "service": "portal"}),
            "/ready": self.handle_ready,
        }
        if path in public_routes:
            public_routes[path]()
            return

        if path.startswith("/api/") and path not in PORTAL_API_GET_PATHS:
            if self.check_proxy_referer_fallback(path, url_parts.query):
                return

        protected_shell_paths = ("/", "/index.html", "/dashboard", "/admin", "/dashboard.html", "/version", "/manifest-ready")
        if (path.startswith("/api/") or path in protected_shell_paths) and not self.authorize():
            return

        if path in ("/", ""):
            self.path = "/index.html"
            return super().do_GET()
        if path in ("/dashboard", "/admin"):
            self.path = "/dashboard.html"
            return super().do_GET()

        get_routes = {
            "/version": lambda: self.json_response({"version": APP_VERSION, "service": "aio-local-portal"}),
            "/manifest-ready": self.handle_manifest_ready,
            "/manifest.json": self.handle_root_manifest_redirect,
            "/api/setup-status": self._handle_api_setup_status,
            "/api/export-manifest": self.handle_api_export_manifest,
            "/api/playback-readiness": lambda: self._run_get_json_action(playback_readiness, "Internal server error occurred while checking playback readiness."),
            "/api/integrations": self.handle_api_integrations,
            "/api/maintenance": lambda: self._run_get_json_action(maintenance_snapshot, "Internal server error occurred while retrieving maintenance snapshot."),
            "/api/diagnostics/export": self.handle_api_diagnostics_export,
            "/api/diagnostics": lambda: self._run_get_json_action(diagnostics_snapshot, "Internal server error occurred while retrieving diagnostics."),
            "/api/config-export": lambda: self._run_get_json_action(config_export, "Internal server error occurred while exporting config."),
            "/api/export-profile": self.handle_api_export_profile,
            "/api/export-aiometadata": self.handle_api_export_aiometadata,
            "/api/profile-recommendation": self.handle_api_profile_recommendation,
            "/api/updates": self.handle_api_updates,
            "/api/update-plan": lambda: self.json_response({
                "status": "manual-review",
                "commands": ["git stash push -m aio-update-rescue", "git pull origin main", "git stash pop", "docker compose pull", "docker compose build --pull", "docker compose up -d"],
                "backupFirst": True,
                "rollback": "Restore the latest backup and redeploy the previous image tags.",
            }),
            "/api/proxy-config": lambda: self.handle_api_proxy_config(url_parts.query),
            "/api/status": self.handle_api_status,
            "/api/manifest-info": self.handle_api_manifest_info,
            "/api/env": lambda: self.handle_api_status(env_only=True),
            "/api/logs": self.handle_api_logs,
            "/api/templates": self.handle_api_templates,
            "/api/backup": lambda: self.json_response({"error": "Method not allowed. Use POST /api/backup."}, 405),
            "/api/resources": self.handle_api_resources,
            "/api/health-stats": self.handle_api_health_stats,
            "/api/engine-status": self.handle_api_engine_status,
            "/api/watchdog": self.handle_api_watchdog,
            "/api/health-stream": self.handle_api_health_stream,
            "/api/player-preferences": self.handle_api_player_preferences_get,
            "/api/player-users": self.handle_api_player_users,
            "/api/people": self.handle_api_people,
            "/api/config-bundle-raw": lambda: self.json_response({"error": "Method not allowed. Use POST /api/config-bundle-raw."}, 405),
            "/api/zilean": self.handle_api_zilean_stats,
            "/api/zilean-stats": self.handle_api_zilean_stats,
            "/api/lumiere/stats": self.handle_api_lumiere_stats,
            "/api/yomi/stats": self.handle_api_yomi_stats,
            "/api/bypassarr/stats": self.handle_api_bypassarr_stats,
            "/api/lumiere/search": self.handle_api_lumiere_search,
            "/api/backups": self.handle_api_backups_list,
            "/api/activity": self.handle_api_activity,
            "/api/flaresolverr": self.handle_api_flaresolverr,
            "/api/benchmark": self.handle_api_benchmark,
            "/api/clean-cache": lambda: self.json_response({"error": "Use POST for cache cleanup."}, 405),
            "/api/cloudflare/status": self.handle_api_cloudflare_status,
            "/api/reachability": lambda: self.handle_api_reachability(query=url_parts.query),
        }
        if path in get_routes:
            get_routes[path]()
            return

        if path.startswith("/assets/") or path in ("/app.webmanifest", "/favicon.ico"):
            return super().do_GET()
        if path.startswith("/templates/") and not path.endswith("/"):
            # Shipped templates embed configured credentials; never serve
            # them without the portal login. Bare directory paths fall
            # through and stay blocked.
            if not self.authorize():
                return
            return super().do_GET()

        if self.check_proxy_referer_fallback(path, url_parts.query):
            return

        if path.startswith("/api/"):
            self.json_response({"error": "Endpoint not found"}, 404)
            return

        return super().do_GET()

    def handle_api_webhook_test(self):
        def _run(payload):
            url = payload.get("url") or read_saved_env().get("DISCORD_WEBHOOK_URL", "")
            if not url:
                self.json_response({"success": False, "error": "No webhook URL provided"}, 400)
                return
            success, msg = dispatch_webhook_notification(
                url,
                "Simulcast Alert Test",
                "Your AIO Local Simulcast Airing Alert webhook is active and verified! 🎉",
            )
            self.json_response({"success": success, "message": msg}, 200 if success else 400)

        self._run_json_post(_run, "Internal server error occurred while sending webhook notification.")

    def handle_api_setup(self):
        try:
            if launch_setup():
                self.json_response({"success": True}, 202)
            else:
                self.json_response({"success": False, "message": "Setup is already running."}, 409)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"setup launch failed: {type(exc).__name__} errno={getattr(exc, 'errno', None)}", file=sys.stderr, flush=True)
            self.json_response({"error": "Compose controller is unavailable. Check its container health."}, 503)

    def handle_api_aiometadata_apply_template(self):
        try:
            payload = self.read_json_body()
            raw_tmpl = str(payload.get("template") or "tamtaro-aiometadata-with-anime.json").strip()
            if not raw_tmpl or raw_tmpl.startswith(".") or ".." in raw_tmpl or "/" in raw_tmpl or "\\" in raw_tmpl or not re.fullmatch(r"[A-Za-z0-9_.-]+", raw_tmpl):
                self.json_response({"success": False, "error": "Invalid template filename"}, 400)
                return
            tmpl = os.path.basename(raw_tmpl)
            tmpl_dir = (pathlib.Path(WEB_ROOT) / "templates" / "aiometadata-configs").resolve()
            tmpl_path = (tmpl_dir / tmpl).resolve()
            if not tmpl_path.is_file() or not tmpl_path.is_relative_to(tmpl_dir):
                repo_dir = (pathlib.Path(__file__).resolve().parents[2] / "templates" / "aiometadata-configs").resolve()
                tmpl_path = (repo_dir / tmpl).resolve()
                if not tmpl_path.is_file() or not tmpl_path.is_relative_to(repo_dir):
                    self.json_response({"success": False, "error": f"Template {tmpl} not found"}, 404)
                    return

            with open(tmpl_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
                tmpl_cfg = raw.get("config", raw)

            env_vars = read_saved_env()
            addon_pw = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            existing_profile = env_vars.get("AIOMETADATA_PROFILE_UUID") or os.environ.get("AIOMETADATA_PROFILE_UUID")
            aiom_base = os.environ.get("AIOMETADATA_URL", "http://aiometadata:4005").rstrip("/")

            settings = {**os.environ, **env_vars, "ADDON_PASSWORD": addon_pw}
            credentials = {"password": addon_pw, "addonPassword": addon_pw}
            existing_cfg = {}
            if existing_profile:
                profile_path = urllib.parse.quote(existing_profile, safe="")
                loaded = request_metadata(f"{aiom_base}/api/config/load/{profile_path}", credentials)
                existing_cfg = loaded.get("config")
                if not isinstance(existing_cfg, dict):
                    raise MetadataRequestError(502)
            tmpl_cfg = prepare_metadata_template(tmpl_cfg, settings, existing_cfg)
            save_data = {"config": tmpl_cfg, **credentials}
            if existing_profile and existing_cfg.get("configVersion") is not None:
                save_data["baseVersion"] = existing_cfg["configVersion"]
            endpoint = f"{aiom_base}/api/config/update/{profile_path}" if existing_profile else f"{aiom_base}/api/config/save"
            aiom_res = request_metadata(endpoint, save_data, "PUT" if existing_profile else "POST")
            user_uuid = aiom_res.get("userUUID") or aiom_res.get("uuid")
            if not isinstance(user_uuid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", user_uuid):
                raise MetadataRequestError(502)
            if existing_profile and user_uuid != existing_profile:
                raise MetadataRequestError(502)
            updates = {"AIOMETADATA_TEMPLATE": tmpl, "AIOMETADATA_APPLIED_TEMPLATE": tmpl}
            if user_uuid:
                updates["AIOMETADATA_PROFILE_UUID"] = str(user_uuid)
            save_env_updates(updates)

            request_host = self.headers.get("Host", "localhost")
            aiom_host = dashboard_origin(
                env_vars.get("AIOMETADATA_HOST") or os.environ.get("AIOMETADATA_HOST"),
                request_host, env_vars.get("PORT_AIOMETADATA") or os.environ.get("PORT_AIOMETADATA"), 4005,
            )
            self.json_response({
                "success": True,
                "template": tmpl,
                "uuid": user_uuid,
                "configureUrl": f"{aiom_host}/stremio/{user_uuid}/configure" if user_uuid else f"{aiom_host}/configure",
                "manifestUrl": f"{aiom_host}/stremio/{user_uuid}/manifest.json" if user_uuid else f"{aiom_host}/manifest.json",
            })
        except MetadataRequestError as error:
            status = error.upstream_status
            response_status = status if status in (400, 409, 502, 504) else 422
            self.json_response({
                "success": False, "error": str(error),
                "errorCode": "AIOMETADATA_PRESET_FAILED", "upstreamStatus": status,
            }, response_status)
        except ValueError:
            self.json_response({
                "success": False, "error": "Invalid metadata preset or request.",
                "errorCode": "AIOMETADATA_PRESET_FAILED",
            }, 400)
        except Exception:
            self.json_response({
                "success": False, "error": "Could not apply or persist the metadata preset. Check portal logs.",
                "errorCode": "AIOMETADATA_PRESET_FAILED",
            }, 500)

    def handle_api_validate_provider(self):
        self._run_json_post(
            lambda payload: self.json_response(validate_provider(
                payload.get("provider"),
                payload.get("key"),
                payload.get("url"),
                payload.get("id") or payload.get("indexer_id"),
            )),
            "Internal server error during provider validation.",
            value_error_payload=lambda e: {"status": "invalid", "detail": str(e)},
            server_error_payload=lambda: {"status": "invalid", "detail": "Internal server error during provider validation."},
        )

    def handle_api_smoke_test(self):
        self._run_json_post(
            lambda payload: self.json_response(run_smoke_test(payload.get("kind"), payload.get("id"))),
            "Internal server error during smoke test.",
            value_error_payload=lambda e: {"status": "invalid", "detail": str(e)},
            server_error_payload=lambda: {"status": "invalid", "detail": "Internal server error during smoke test."},
        )

    def handle_api_test_playback(self):
        def _run(payload):
            readiness = playback_readiness()
            if not readiness["ready"]:
                self.json_response({"status": "not_ready", "message": readiness["message"], "readiness": readiness}, 409)
                return
            self.json_response(run_playback_test(payload.get("mode"), payload.get("content_id"), payload.get("kind")))

        self._run_json_post(
            _run,
            "Internal server error during playback test.",
            value_error_payload=lambda e: {"status": "invalid", "detail": str(e)},
            server_error_payload=lambda: {"status": "invalid", "detail": "Internal server error during playback test."},
        )

    def handle_api_config_import(self):
        allowed = {
            "BASE_URL", "AIOMETADATA_HOST", "AIOMETADATA_TEMPLATE",
            "AIO_ANIME_REPLICAS", "AIO_TUNNEL_REPLICAS", LEGACY_COMPOSE_PROFILES_KEY,
            "ENABLE_ANIME_SOURCES", "STREAMING_MODE", "BACKUP_SCHEDULE",
            "ENABLE_TORRENTIO", "TORRENTIO_URL", "ENABLE_DMM", "ZILEAN_ENABLE_SCRAPING",
            "ZILEAN_SCRAPE_SCHEDULE", "ZILEAN_BATCH_SIZE", "ZILEAN_THREADS", "ZILEAN_GC_SERVER", "TZ", "ENABLE_REMUXDB",
            "ZILEAN_CPU_LIMIT", "ZILEAN_CPU_SHARES", "ZILEAN_USE_LUCENE", "BUILTIN_DEFAULT_ZILEAN_TIMEOUT",
            "JELLYFIN_ENABLED", "JELLYFIN_PIN_SIGN_IN", "AIO_PRECACHE_NEXT_EPISODE",
            "AIO_AUTO_REMOVE_DOWNLOADS", "AIO_PRELOAD_STREAMS", "AIO_AUTOPLAY_METHOD",
            "TRANSCODER_HWACCEL", "TRANSCODER_PREFERRED_LANG", "TRANSCODER_MAX_BITRATE", "TRANSCODER_MAX_HEIGHT", "TRANSCODER_CACHE_MB",
            "AIO_ARE_YOU_STILL_THERE", "AIO_AYST_EPISODES", "AIO_AYST_COOLDOWN_MINUTES",
            "AIO_RESULT_LIMIT_GLOBAL", "AIO_RESULT_LIMIT_RESOLUTION", "AIO_PREFERRED_RESOLUTION",
            "AIO_PROWLARR_FALLBACK_THRESHOLD",
            "AIO_PRECACHE_FAILOVER",
            "AIO_LIVE_TV_ENABLED", "AIO_LIVE_TV_M3U_URL", "AIO_LIVE_TV_XMLTV_URL",
            "AIO_LIVE_TV_XTREAM_SERVER", "AIO_LIVE_TV_XTREAM_USERNAME", "AIO_LIVE_TV_XTREAM_PASSWORD",
            "USENET_PAR2_REBUILD",
            "DISCORD_WEBHOOK_URL",
            "TMDB_API_KEY", "TVDB_API_KEY", "FANART_API_KEY", "MDBLIST_API_KEY", "GEMINI_API_KEY", "RPDB_API_KEY",
            "REALDEBRID_API_KEY", "TORBOX_API_KEY", "PREMIUMIZE_API_KEY", "ALLDEBRID_API_KEY",
            "DEBRIDLINK_API_KEY", "EASYDEBRID_API_KEY", "OFFCLOUD_API_KEY", "SEEDR_API_KEY",
            "EASYNEWS_USER",
            "TRAKT_CLIENT_ID", "TRAKT_CLIENT_SECRET", "SIMKL_CLIENT_ID", "SIMKL_CLIENT_SECRET",
            "ANILIST_CLIENT_ID", "ANILIST_CLIENT_SECRET", "ANILIST_TOKEN",
            "SUBDL_API_KEY", "SUBSOURCE_API_KEY", "WYZIE_API_KEY", "OPENSUBTITLES_API_KEY",
            "MEDIA_INFO_PROBE", "MEDIA_INFO_PROBE_ON", "BTTRSUBS_PUBLIC_URL", "CACHE_WARMUP_ON_STARTUP",
            "STREAM_CACHE_TTL", "PIPELINE_CACHE_TTL", "PICTORIUM_QUALITY_SOURCE", "LUMIERE_SUGGEST_ENABLED",
            "PORT_PICTORIUM", "SCRAPER_TIMEOUT_MS", "AIO_ROOT_REDIRECT_TO_PLAYER",
            "LUMIERE_SEARCH_RESULT_LIMIT", "LUMIERE_SEARCH_TIMEOUT_MS", "LUMIERE_SEARCH_TTL_SECONDS", "LUMIERE_SUGGEST_TIMEOUT_MS",
            "ETL_POLL_INTERVAL", "ETL_REBUILD_WINDOW", "BACKUP_KEEP_LAST", "WATCHDOG_INTERVAL",
            "PROWLARR_EXTRA_INDEXERS", "FLARESOLVERR_LOG_LEVEL", "JIKAN_API_BASE",
            "YOMI_INDEXER_ENABLED", "YOMI_PUBLIC_URL", "YOMI_ADMIN_TOKEN", "YOMI_TMDB_TOKEN",
            "PORT_YOMI", "PORT_ANIME_META",
            "BYPASSARR_HTTP_PROBE_FIRST", "PORT_FLARESOLVERR",
            "ZILEAN_MEM_LIMIT", "FLARESOLVERR_MEM_LIMIT", "AIOMETADATA_MEM_LIMIT",
            "AIOSTREAMS_MEM_LIMIT", "POSTGRES_MEM_LIMIT", "PICTORIUM_MEM_LIMIT",
            "PROWLARR_MEM_LIMIT", "BTTRSUBS_MEM_LIMIT", "YOMI_MEM_LIMIT",
            "LUMIERE_MEM_LIMIT", "REDIS_MEM_LIMIT",
            "USENET_ENABLED", "USENET_HOST", "USENET_PORT", "USENET_USER",
            "USENET_CONNECTIONS", "USENET_SSL", "USENET_PRIORITY", "NZB_INDEXER_URL", "NZB_INDEXER_API_KEY",
        }
        try:
            payload = self.read_json_body()
            if payload.get("format") != "aio-local-config-v1" or not isinstance(payload.get("values"), dict):
                self.json_response({"error": "Use an aio-local-config-v1 export and provide values."}, 400)
                return
            supplied = payload["values"]
            unknown = sorted(key for key in supplied if key not in allowed)
            if unknown:
                self.json_response({"error": f"Unsupported configuration keys: {', '.join(unknown)}"}, 400)
                return
            if not supplied or any(
                not isinstance(value, str) or any(c in value for c in "\r\n\x00$'\"")
                for value in supplied.values()
            ):
                self.json_response({"error": "Configuration values must be single-line strings without quotes or interpolation."}, 400)
                return
            if "BASE_URL" in supplied:
                supplied["BASE_URL"] = normalize_base_url(supplied["BASE_URL"])
            validate_env_field_updates(supplied, require_http_nzb=True)
            saved_env = read_saved_env()
            supplied = _normalize_replica_updates(supplied, saved=saved_env)
            updates = form_updates(supplied, saved_env)
            validate_env_field_updates(updates, require_http_nzb=True)
            save_env_updates(updates)
            self.json_response({"success": True, "updated": sorted(updates)})
        except OSError:
            self.json_response({"error": "Failed to save imported configuration."}, 500)
        except (json.JSONDecodeError, TypeError, ValueError):
            self.json_response({"error": "Configuration import failed validation."}, 400)

    def handle_api_lumiere_rebuild(self):
        if not self.authorize():
            return
        try:
            # The Compose controller owns all Docker access, including
            # finding this project's LumiereDB container and running the
            # one fixed rebuild command inside it.
            if not os.environ.get("COMPOSE_CONTROL_SOCKET"):
                self.json_response({"success": False, "error": "Rebuilding LumiereDB requires the Compose controller. Restart LumiereDB with Docker Compose and use its rebuild API."}, 503)
                return
            status, payload = control_request("POST", "/rebuild-lumiere")
            if status == 200 and isinstance(payload, dict) and payload.get("success"):
                self.json_response({"success": True, "output": "Rebuild request accepted. Completion has not been verified."})
                return
            error = payload.get("error") if isinstance(payload, dict) else None
            self.json_response({"success": False, "error": error or "Lumiere rebuild failed."},
                               status if status in (400, 409, 502, 503) else 503)
        except Exception:
            self.json_response({"success": False, "error": "The Compose controller is unreachable. Retry when setup is not running."}, 503)

    def handle_api_updates(self, action=None):
        if action:
            self._drain_small_body()
        try:
            if not os.environ.get("COMPOSE_CONTROL_SOCKET"):
                raise OSError()
            status, payload = (control_request("POST", "/updates/" + action) if action
                               else control_request("GET", "/updates"))
            if status == 409:
                self.json_response({"error": "Controller busy or no rollback available."}, 409)
                return
            if status not in (200, 202) or not isinstance(payload, dict):
                raise ValueError()
            fields = ("running", "next", "last", "results", "rollback")
            self.json_response({key: payload.get(key) for key in fields}, status)
        except (OSError, ValueError, http.client.HTTPException):
            self.json_response({"error": "Update controller unavailable. Check the controller version and health."}, 503)

    def _drain_small_body(self, limit=65536):
        """Consume a small unread request body before closing to avoid TCP RST."""
        if (self.headers.get("Expect") or "").strip().lower() == "100-continue":
            return
        try:
            cl = int(self.headers.get("Content-Length", 0) or 0)
            if cl > 0:
                self.rfile.read(min(cl, limit))
        except Exception:
            pass

    def do_POST(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)
        if self._is_proxy_path(path):
            if not self.authorize():
                self._drain_small_body()
                return
            self.handle_proxy_route(path, url_parts.query)
            return
        if path.startswith("/api/") and path not in PORTAL_API_POST_PATHS:
            if self.check_proxy_referer_fallback(path, url_parts.query):
                return
        if os.environ.get("AIO_STARTUP_ONLY") == "true":
            self._drain_small_body()
            self.json_response({"error": "Appliance is still starting. Wait for the setup portal before saving settings."}, 503)
            return
        if not self.authorize():
            self._drain_small_body()
            return
        # Defense-in-depth: block admin /api/* mutations whose Referer points
        # inside a proxied third-party UI even in single-port mode.
        if path in PORTAL_API_POST_PATHS:
            ref_hdr = self.headers.get("Referer", "")
            if ref_hdr:
                try:
                    ref_path = _normalize_request_path(urllib.parse.urlsplit(ref_hdr).path)
                except ValueError:
                    ref_path = ""
                if ref_path.startswith("/service-proxy/"):
                    self._drain_small_body()
                    self.send_error(403, "Proxied service frames cannot modify portal settings")
                    return
        if not self.request_origin_is_local():
            self._drain_small_body()
            self.send_error(403, "Cross-origin configuration changes are not allowed")
            return

        post_routes = {
            "/api/updates/run": lambda: self.handle_api_updates("run"),
            "/api/updates/enable": lambda: self.handle_api_updates("enable"),
            "/api/updates/disable": lambda: self.handle_api_updates("disable"),
            "/api/updates/rollback": lambda: self.handle_api_updates("rollback"),
            "/api/config-bundle-raw": self.handle_api_config_bundle_raw,
            "/api/player-users": lambda: self.handle_api_player_users(mutate=True),
            "/api/people": lambda: self.handle_api_people(mutate=True),
            "/api/webhook-test": self.handle_api_webhook_test,
            "/api/setup": self.handle_api_setup,
            "/api/repush-config": self.handle_api_repush_config,
            "/api/aiometadata/apply-template": self.handle_api_aiometadata_apply_template,
            "/api/validate-provider": self.handle_api_validate_provider,
            "/api/test-provider": self.handle_api_validate_provider,
            "/api/smoke-test": self.handle_api_smoke_test,
            "/api/test-playback": self.handle_api_test_playback,
            "/api/config-import": self.handle_api_config_import,
            "/api/save-env": self.handle_api_save_env,
            "/api/env": self.handle_api_save_env,
            "/api/save": self.handle_api_save_env,
            "/api/restart": self.handle_api_restart,
            "/api/clean-cache": self.handle_api_clean_cache,
            "/api/watchdog": lambda: self.handle_api_watchdog(run_probe=True),
            "/api/player-preferences": self.handle_api_player_preferences_post,
            "/api/backup": self.handle_api_backup,
            "/api/backups/prune": self.handle_api_backups_prune,
            "/api/backups/restore": self.handle_api_backups_restore,
            "/api/cloudflare/push-dns": self.handle_api_cloudflare_push_dns,
            "/api/cloudflare/tunnel": self.handle_api_cloudflare_tunnel_action,
            "/api/reachability": lambda: self.handle_api_reachability(is_post=True),
            "/api/lumiere/rebuild": self.handle_api_lumiere_rebuild,
            "/api/bypassarr/probe": self.handle_api_bypassarr_probe,
        }
        if path in post_routes:
            post_routes[path]()
            return

        if self.check_proxy_referer_fallback(path, url_parts.query):
            return

        self.json_response({"error": "Endpoint not found"}, 404)

    def do_HEAD(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)
        if self._is_proxy_path(path):
            if not self.authorize():
                return
            self.handle_proxy_route(path, url_parts.query)
            return
        if path.startswith("/templates/") and not path.endswith("/"):
            if not self.authorize():
                return
            return super().do_HEAD()
        if self.check_proxy_referer_fallback(path, url_parts.query):
            return
        return super().do_HEAD()

    @staticmethod
    def _is_proxy_path(path):
        return (
            path.startswith("/service-proxy")
            or path == "/jellyfin"
            or path.startswith("/jellyfin/")
            or path.startswith("/u/")
            or path.startswith("/stremio/")
        )

    def _handle_proxy_write(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)
        if self._is_proxy_path(path):
            if not self.authorize():
                self._drain_small_body()
                return
            if not self.request_origin_is_local():
                self._drain_small_body()
                self.send_error(403, "Cross-origin requests are not allowed")
                return
            self.handle_proxy_route(path, url_parts.query)
            return
        if self.check_proxy_referer_fallback(path, url_parts.query):
            return
        self.send_error(405, "Method Not Allowed")

    def do_PUT(self):
        self._handle_proxy_write()

    def do_DELETE(self):
        self._handle_proxy_write()

    def do_PATCH(self):
        self._handle_proxy_write()

    def redirect_response(self, location, status=302):
        try:
            self.send_response(status)
            self.send_header("Location", location)
            self.end_headers()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):
            pass

    def json_response(self, data, status=200, headers=None, indent=None):
        try:
            body = json.dumps(data, indent=indent).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if headers:
                for key, value in headers.items():
                    self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):
            pass

    def _run_json_post(self, handler_fn, error_message, max_size=65536, value_error_payload=None, server_error_payload=None):
        """Read a JSON object body, invoke handler_fn(payload), and map common errors."""
        try:
            payload = self.read_json_body(max_size=max_size)
            handler_fn(payload)
        except ValueError as e:
            body = value_error_payload(e) if value_error_payload else {"success": False, "error": redact_log_text(str(e))}
            self.json_response(body, 400)
        except Exception:
            body = server_error_payload() if server_error_payload else {"success": False, "error": error_message}
            self.json_response(body, 500)

    def handle_api_status(self, env_only=False):
        # Local import follows this file's convention for tools/* helpers.
        from tools.env_secrets import parse_env_text

        try:
            env_vars = {}
            if os.path.isfile(ENV_PATH):
                with open(ENV_PATH, "r", encoding="utf-8", errors="ignore") as f:
                    env_vars = parse_env_text(f)
            elif os.path.isfile(ENV_EXAMPLE_PATH):
                with open(ENV_EXAMPLE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                    env_vars = parse_env_text(f)

            now = time.monotonic()
            if not env_only and (now - _STATUS_PROBE_CACHE["timestamp"] < 5.0):
                docker_ready = _STATUS_PROBE_CACHE["docker_ready"]
                aggregator_ready = _STATUS_PROBE_CACHE["aggregator_ready"]
            else:
                docker_ready = False
                try:
                    if not env_only:
                        # Docker availability comes from the Compose
                        # controller; the portal container has no Docker
                        # socket of its own.
                        if os.environ.get("COMPOSE_CONTROL_SOCKET"):
                            try:
                                probe_status, probe_payload = control_request("GET", "/docker-ready")
                                docker_ready = bool(probe_status == 200 and probe_payload.get("ready"))
                            except Exception:
                                docker_ready = False
                except Exception:
                    docker_ready = False

                aggregator_ready = False
                if not env_only:
                    # Fallback: check if aiostreams aggregator is reachable
                    import urllib.request
                    aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
                    endpoints = [aio_url + "/api/v1/status"]
                    fb = get_service_fallback_url(endpoints[0])
                    if fb and fb not in endpoints:
                        endpoints.append(fb)
                    for endpoint in endpoints:
                        try:
                            with urllib.request.urlopen(endpoint, timeout=1) as resp_check:
                                if resp_check.status in (200, 301, 302):
                                    aggregator_ready = True
                                    break
                        except Exception:
                            pass
                if not env_only:
                    _STATUS_PROBE_CACHE["docker_ready"] = docker_ready
                    _STATUS_PROBE_CACHE["aggregator_ready"] = aggregator_ready
                    _STATUS_PROBE_CACHE["timestamp"] = now

            # Send only saved-key indicators, never stored credential values.
            try:
                base_val = normalize_base_url(env_vars.get("BASE_URL") or os.environ.get("BASE_URL"), env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", 3001))
            except Exception:
                base_val = "http://localhost:3001"
            aiom_val = env_vars.get("AIOMETADATA_HOST") or os.environ.get("AIOMETADATA_HOST") or derive_aiometadata_host(base_val)
            mode_val = env_vars.get("STREAMING_MODE")
            if not mode_val:
                usenet_explicit_off = str(env_vars.get("USENET_ENABLED") or "").strip().lower() in ("false", "0", "no")
                has_usenet = (not usenet_explicit_off and (
                    str(env_vars.get("USENET_ENABLED") or "").strip().lower() in ("true", "1", "yes")
                    or bool(env_vars.get("USENET_HOST") and (env_vars.get("USENET_USER") or env_vars.get("USENET_USER_B64")))
                    or bool(extra_sources(env_vars, "USENET_EXTRA_SERVERS"))
                )) or bool(env_vars.get("EASYNEWS_USER") and env_vars.get("EASYNEWS_PASSWORD"))
                debrid_keys = ("REALDEBRID_API_KEY", "PREMIUMIZE_API_KEY", "TORBOX_API_KEY", "ALLDEBRID_API_KEY", "DEBRIDLINK_API_KEY", "EASYDEBRID_API_KEY")
                has_debrid = any(env_vars.get(k) for k in debrid_keys)
                if has_usenet and not has_debrid:
                    mode_val = "usenet"
                elif has_usenet and has_debrid:
                    mode_val = "hybrid"
                else:
                    mode_val = "debrid"
            cf_token = env_vars.get("CLOUDFLARE_TUNNEL_TOKEN") or ""
            cf_meta = {}
            if cf_token:
                try:
                    from tools.cloudflare_helper import parse_tunnel_token
                    cf_meta = parse_tunnel_token(cf_token)
                except Exception:
                    cf_meta = {}

            aiostreams_version = get_aiostreams_version(cache_only=env_only)
            aiostreams_latest = get_aiostreams_latest_version(cache_only=env_only)
            aiostreams_update = bool(
                aiostreams_latest
                and _version_tuple(aiostreams_latest) > _version_tuple(aiostreams_version)
            )

            resp_env = {
                **public_settings(env_vars),
                "AIOSTREAMS_VERSION": aiostreams_version,
                "AIOSTREAMS_LATEST_VERSION": aiostreams_latest,
                "AIOSTREAMS_UPDATE_AVAILABLE": aiostreams_update,
                "STREAMING_MODE": mode_val,
                "ENABLE_TORRENTIO": env_vars.get("ENABLE_TORRENTIO", "true"),
                "TORRENTIO_URL_SAVED": bool(env_vars.get("TORRENTIO_URL")),
                "DISCORD_WEBHOOK_URL_SAVED": bool(env_vars.get("DISCORD_WEBHOOK_URL")),
                "ENABLE_DMM": env_vars.get("ENABLE_DMM", "true"),
                "ZILEAN_ENABLE_SCRAPING": 'false' if str(env_vars.get('ZILEAN_ENABLE_SCRAPING') or env_vars.get('ENABLE_DMM') or 'true').lower() in ('false', '0') else 'true',
                "ZILEAN_SCRAPE_SCHEDULE": env_vars.get("ZILEAN_SCRAPE_SCHEDULE") or "0 6 * * *",
                "ZILEAN_BATCH_SIZE": env_vars.get("ZILEAN_BATCH_SIZE") or "5000",
                "ZILEAN_THREADS": env_vars.get("ZILEAN_THREADS") or "2",
                "ZILEAN_GC_SERVER": env_vars.get("ZILEAN_GC_SERVER") or "0",
                "ZILEAN_CPU_LIMIT": env_vars.get("ZILEAN_CPU_LIMIT") or os.environ.get("ZILEAN_CPU_LIMIT") or "1.0",
                "ZILEAN_CPU_SHARES": env_vars.get("ZILEAN_CPU_SHARES") or os.environ.get("ZILEAN_CPU_SHARES") or "256",
                "ZILEAN_USE_LUCENE": env_vars.get("ZILEAN_USE_LUCENE") or os.environ.get("ZILEAN_USE_LUCENE") or "false",
                "BUILTIN_DEFAULT_ZILEAN_TIMEOUT": env_vars.get("BUILTIN_DEFAULT_ZILEAN_TIMEOUT") or os.environ.get("BUILTIN_DEFAULT_ZILEAN_TIMEOUT") or "5000",
                "TZ": env_vars.get("TZ") or "UTC",
                "ENABLE_REMUXDB": env_vars.get("ENABLE_REMUXDB", "true"),
                "JELLYFIN_ENABLED": env_vars.get("JELLYFIN_ENABLED", "true"),
                "AIO_PRECACHE_NEXT_EPISODE": env_vars.get("AIO_PRECACHE_NEXT_EPISODE") or os.environ.get("AIO_PRECACHE_NEXT_EPISODE") or "false",
                "AIO_AUTO_REMOVE_DOWNLOADS": env_vars.get("AIO_AUTO_REMOVE_DOWNLOADS") or os.environ.get("AIO_AUTO_REMOVE_DOWNLOADS") or "false",
                "AIO_PRELOAD_STREAMS": env_vars.get("AIO_PRELOAD_STREAMS") or os.environ.get("AIO_PRELOAD_STREAMS") or "false",
                "TRANSCODER_HWACCEL": env_vars.get("TRANSCODER_HWACCEL", os.environ.get("TRANSCODER_HWACCEL", "auto")),
                "TRANSCODER_PREFERRED_LANG": env_vars.get("TRANSCODER_PREFERRED_LANG", os.environ.get("TRANSCODER_PREFERRED_LANG", "eng,en")),
                "TRANSCODER_MAX_BITRATE": env_vars.get("TRANSCODER_MAX_BITRATE", os.environ.get("TRANSCODER_MAX_BITRATE", "")),
                "TRANSCODER_MAX_HEIGHT": env_vars.get("TRANSCODER_MAX_HEIGHT", os.environ.get("TRANSCODER_MAX_HEIGHT", "0")),
                "TRANSCODER_CACHE_MB": env_vars.get("TRANSCODER_CACHE_MB", os.environ.get("TRANSCODER_CACHE_MB", "1536")),
                "AIO_AUTOPLAY_METHOD": env_vars.get("AIO_AUTOPLAY_METHOD") or os.environ.get("AIO_AUTOPLAY_METHOD") or "matchingFile",
                "AIO_ARE_YOU_STILL_THERE": env_vars.get("AIO_ARE_YOU_STILL_THERE") or os.environ.get("AIO_ARE_YOU_STILL_THERE") or "false",
                "AIO_AYST_EPISODES": env_vars.get("AIO_AYST_EPISODES") or os.environ.get("AIO_AYST_EPISODES") or "3",
                "AIO_AYST_COOLDOWN_MINUTES": env_vars.get("AIO_AYST_COOLDOWN_MINUTES") or os.environ.get("AIO_AYST_COOLDOWN_MINUTES") or "60",
                "AIO_RESULT_LIMIT_GLOBAL": env_vars.get("AIO_RESULT_LIMIT_GLOBAL") or os.environ.get("AIO_RESULT_LIMIT_GLOBAL") or "",
                "AIO_RESULT_LIMIT_RESOLUTION": env_vars.get("AIO_RESULT_LIMIT_RESOLUTION") or os.environ.get("AIO_RESULT_LIMIT_RESOLUTION") or "",
                "AIO_PROWLARR_FALLBACK_THRESHOLD": env_vars.get("AIO_PROWLARR_FALLBACK_THRESHOLD") or os.environ.get("AIO_PROWLARR_FALLBACK_THRESHOLD") or "5",
                "AIO_PREFERRED_RESOLUTION": env_vars.get("AIO_PREFERRED_RESOLUTION") or os.environ.get("AIO_PREFERRED_RESOLUTION") or "2160p",
                "AIO_PRECACHE_FAILOVER": env_vars.get("AIO_PRECACHE_FAILOVER") or os.environ.get("AIO_PRECACHE_FAILOVER") or "false",
                "AIO_LIVE_TV_ENABLED": env_vars.get("AIO_LIVE_TV_ENABLED") or os.environ.get("AIO_LIVE_TV_ENABLED") or "false",
                "AIO_LIVE_TV_M3U_URL_SAVED": bool(env_vars.get("AIO_LIVE_TV_M3U_URL") or os.environ.get("AIO_LIVE_TV_M3U_URL")),
                "AIO_LIVE_TV_XMLTV_URL_SAVED": bool(env_vars.get("AIO_LIVE_TV_XMLTV_URL") or os.environ.get("AIO_LIVE_TV_XMLTV_URL")),
                "AIO_LIVE_TV_XTREAM_SERVER": env_vars.get("AIO_LIVE_TV_XTREAM_SERVER") or os.environ.get("AIO_LIVE_TV_XTREAM_SERVER") or "",
                "AIO_LIVE_TV_XTREAM_USERNAME_SAVED": bool(env_vars.get("AIO_LIVE_TV_XTREAM_USERNAME") or os.environ.get("AIO_LIVE_TV_XTREAM_USERNAME")),
                "AIO_LIVE_TV_XTREAM_PASSWORD_SAVED": bool(env_vars.get("AIO_LIVE_TV_XTREAM_PASSWORD")),
                "USENET_PAR2_REBUILD": env_vars.get("USENET_PAR2_REBUILD") or os.environ.get("USENET_PAR2_REBUILD") or "false",
                **derive_replica_flags({
                    key: (env_vars[key] if key in env_vars else os.environ.get(key, ""))
                    for key in ("AIO_ANIME_REPLICAS", "AIO_TUNNEL_REPLICAS", "CLOUDFLARE_TUNNEL_TOKEN", LEGACY_COMPOSE_PROFILES_KEY)
                }),
                "EASYNEWS_USER": env_vars.get("EASYNEWS_USER", ""),
                "EASYNEWS_PASSWORD_SAVED": bool(env_vars.get("EASYNEWS_PASSWORD")),
                "OPENSUBTITLES_API_KEY_SAVED": bool(env_vars.get("OPENSUBTITLES_API_KEY")),
                "SUBDL_API_KEY_SAVED": bool(env_vars.get("SUBDL_API_KEY")),
                "SUBSOURCE_API_KEY_SAVED": bool(env_vars.get("SUBSOURCE_API_KEY")),
                "WYZIE_API_KEY_SAVED": bool(env_vars.get("WYZIE_API_KEY")),
                "TRAKT_CLIENT_SECRET_SAVED": bool(env_vars.get("TRAKT_CLIENT_SECRET")),
                "SIMKL_CLIENT_SECRET_SAVED": bool(env_vars.get("SIMKL_CLIENT_SECRET")),
                "ANILIST_CLIENT_SECRET_SAVED": bool(env_vars.get("ANILIST_CLIENT_SECRET")),
                "ANILIST_TOKEN_SAVED": bool(env_vars.get("ANILIST_TOKEN")),
                "ENABLE_ANIME_SOURCES": env_vars.get("ENABLE_ANIME_SOURCES", "false"),
                "BASE_URL": base_val,
                "AIOMETADATA_HOST": aiom_val,
                "AIOMETADATA_TEMPLATE": env_vars.get("AIOMETADATA_TEMPLATE", "tamtaro-aiometadata-with-anime.json"),
                "AIOMETADATA_APPLIED_TEMPLATE": env_vars.get("AIOMETADATA_APPLIED_TEMPLATE", ""),
                "BACKUP_SCHEDULE": env_vars.get("BACKUP_SCHEDULE", "daily"),
                "BACKUP_KEEP_LAST": env_vars.get("BACKUP_KEEP_LAST") or os.environ.get("BACKUP_KEEP_LAST") or "7",
                "WATCHDOG_INTERVAL": env_vars.get("WATCHDOG_INTERVAL") or os.environ.get("WATCHDOG_INTERVAL") or "60",
                "CLOUDFLARE_TUNNEL_TOKEN_SAVED": bool(cf_token),
                "CLOUDFLARE_TUNNEL_METADATA": cf_meta,
                "CLOUDFLARE_ZONE_ID": env_vars.get("CLOUDFLARE_ZONE_ID", "") or os.environ.get("CLOUDFLARE_ZONE_ID", ""),
                "CLOUDFLARE_API_TOKEN_SAVED": bool(env_vars.get("CLOUDFLARE_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN")),
                "CLOUDFLARE_ORIGIN_URL": env_vars.get("CLOUDFLARE_ORIGIN_URL", "") or os.environ.get("CLOUDFLARE_ORIGIN_URL", ""),
                "JELLYFIN_PIN_SIGN_IN": env_vars.get("JELLYFIN_PIN_SIGN_IN", "true"),
                "MEDIA_INFO_PROBE": env_vars.get("MEDIA_INFO_PROBE") or os.environ.get("MEDIA_INFO_PROBE") or "false",
                "MEDIA_INFO_PROBE_ON": env_vars.get("MEDIA_INFO_PROBE_ON") or os.environ.get("MEDIA_INFO_PROBE_ON") or "stremio,jellyfin,library",
                "BTTRSUBS_PUBLIC_URL": env_vars.get("BTTRSUBS_PUBLIC_URL") or os.environ.get("BTTRSUBS_PUBLIC_URL") or "",
                "CACHE_WARMUP_ON_STARTUP": env_vars.get("CACHE_WARMUP_ON_STARTUP") or os.environ.get("CACHE_WARMUP_ON_STARTUP") or "false",
                "STREAM_CACHE_TTL": env_vars.get("STREAM_CACHE_TTL") or os.environ.get("STREAM_CACHE_TTL") or "1800",
                "PIPELINE_CACHE_TTL": env_vars.get("PIPELINE_CACHE_TTL") or os.environ.get("PIPELINE_CACHE_TTL") or "1800",
                "PICTORIUM_QUALITY_SOURCE": env_vars.get("PICTORIUM_QUALITY_SOURCE") or os.environ.get("PICTORIUM_QUALITY_SOURCE") or "justwatch",
                "PORT_PICTORIUM": env_vars.get("PORT_PICTORIUM") or os.environ.get("PORT_PICTORIUM") or "8090",
                "SCRAPER_TIMEOUT_MS": env_vars.get("SCRAPER_TIMEOUT_MS") or os.environ.get("SCRAPER_TIMEOUT_MS") or "3000",
                "AIO_ROOT_REDIRECT_TO_PLAYER": env_vars.get("AIO_ROOT_REDIRECT_TO_PLAYER") or os.environ.get("AIO_ROOT_REDIRECT_TO_PLAYER") or "true",
                "LUMIERE_SUGGEST_ENABLED": env_vars.get("LUMIERE_SUGGEST_ENABLED") or os.environ.get("LUMIERE_SUGGEST_ENABLED") or "false",
                "LUMIERE_SEARCH_RESULT_LIMIT": env_vars.get("LUMIERE_SEARCH_RESULT_LIMIT") or os.environ.get("LUMIERE_SEARCH_RESULT_LIMIT") or "12",
                "LUMIERE_SEARCH_TIMEOUT_MS": env_vars.get("LUMIERE_SEARCH_TIMEOUT_MS") or os.environ.get("LUMIERE_SEARCH_TIMEOUT_MS") or "5000",
                "LUMIERE_SEARCH_TTL_SECONDS": env_vars.get("LUMIERE_SEARCH_TTL_SECONDS") or os.environ.get("LUMIERE_SEARCH_TTL_SECONDS") or "86400",
                "LUMIERE_SUGGEST_TIMEOUT_MS": env_vars.get("LUMIERE_SUGGEST_TIMEOUT_MS") or os.environ.get("LUMIERE_SUGGEST_TIMEOUT_MS") or "1500",
                "ETL_POLL_INTERVAL": env_vars.get("ETL_POLL_INTERVAL") or os.environ.get("ETL_POLL_INTERVAL") or "12h",
                "ETL_REBUILD_WINDOW": env_vars.get("ETL_REBUILD_WINDOW") or os.environ.get("ETL_REBUILD_WINDOW") or "03:00-05:00",
                "PROWLARR_EXTRA_INDEXERS": env_vars.get("PROWLARR_EXTRA_INDEXERS") or os.environ.get("PROWLARR_EXTRA_INDEXERS") or "",
                "FLARESOLVERR_LOG_LEVEL": env_vars.get("FLARESOLVERR_LOG_LEVEL") or os.environ.get("FLARESOLVERR_LOG_LEVEL") or "warn",
                "BYPASSARR_HTTP_PROBE_FIRST": env_vars.get("BYPASSARR_HTTP_PROBE_FIRST") or os.environ.get("BYPASSARR_HTTP_PROBE_FIRST") or "false",
                "PORT_FLARESOLVERR": env_vars.get("PORT_FLARESOLVERR") or os.environ.get("PORT_FLARESOLVERR") or "8191",
                "JIKAN_API_BASE": env_vars.get("JIKAN_API_BASE") or os.environ.get("JIKAN_API_BASE") or "https://api.tenrai.org/v4",
                "YOMI_INDEXER_ENABLED": env_vars.get("YOMI_INDEXER_ENABLED") or os.environ.get("YOMI_INDEXER_ENABLED") or "false",
                "YOMI_PUBLIC_URL": env_vars.get("YOMI_PUBLIC_URL") or os.environ.get("YOMI_PUBLIC_URL") or "",
                "PORT_YOMI": env_vars.get("PORT_YOMI") or os.environ.get("PORT_YOMI") or "8001",
                "PORT_ANIME_META": env_vars.get("PORT_ANIME_META") or os.environ.get("PORT_ANIME_META") or "7006",
                "ZILEAN_MEM_LIMIT": env_vars.get("ZILEAN_MEM_LIMIT") or os.environ.get("ZILEAN_MEM_LIMIT") or "",
                "FLARESOLVERR_MEM_LIMIT": env_vars.get("FLARESOLVERR_MEM_LIMIT") or os.environ.get("FLARESOLVERR_MEM_LIMIT") or "",
                "AIOMETADATA_MEM_LIMIT": env_vars.get("AIOMETADATA_MEM_LIMIT") or os.environ.get("AIOMETADATA_MEM_LIMIT") or "",
                "AIOSTREAMS_MEM_LIMIT": env_vars.get("AIOSTREAMS_MEM_LIMIT") or os.environ.get("AIOSTREAMS_MEM_LIMIT") or "",
                "POSTGRES_MEM_LIMIT": env_vars.get("POSTGRES_MEM_LIMIT") or os.environ.get("POSTGRES_MEM_LIMIT") or "",
                "PICTORIUM_MEM_LIMIT": env_vars.get("PICTORIUM_MEM_LIMIT") or os.environ.get("PICTORIUM_MEM_LIMIT") or "",
                "PROWLARR_MEM_LIMIT": env_vars.get("PROWLARR_MEM_LIMIT") or os.environ.get("PROWLARR_MEM_LIMIT") or "",
                "BTTRSUBS_MEM_LIMIT": env_vars.get("BTTRSUBS_MEM_LIMIT") or os.environ.get("BTTRSUBS_MEM_LIMIT") or "",
                "YOMI_MEM_LIMIT": env_vars.get("YOMI_MEM_LIMIT") or os.environ.get("YOMI_MEM_LIMIT") or "",
                "LUMIERE_MEM_LIMIT": env_vars.get("LUMIERE_MEM_LIMIT") or os.environ.get("LUMIERE_MEM_LIMIT") or "",
                "REDIS_MEM_LIMIT": env_vars.get("REDIS_MEM_LIMIT") or os.environ.get("REDIS_MEM_LIMIT") or "",
                "TRAKT_CLIENT_ID_SAVED": bool(env_vars.get("TRAKT_CLIENT_ID")),
                "SIMKL_CLIENT_ID_SAVED": bool(env_vars.get("SIMKL_CLIENT_ID")),
                "ANILIST_CLIENT_ID_SAVED": bool(env_vars.get("ANILIST_CLIENT_ID")),
                "configuredKeys": sorted(key for key, value in env_vars.items()
                                         if value and re.search(r"KEY|PASSWORD|TOKEN|SECRET|CLIENT_ID|_ID|MANIFEST_URL", key))
            }

            def safe_port(val, default):
                try:
                    p = int(val)
                    return p if 1 <= p <= 65535 else default
                except (ValueError, TypeError):
                    return default

            ports = {
                "portal": safe_port(env_vars.get("PORT_PORTAL") or os.environ.get("PORT_PORTAL"), 8088),
                "aiostreams": safe_port(env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS"), 3001),
                "aiometadata": safe_port(env_vars.get("PORT_AIOMETADATA") or os.environ.get("PORT_AIOMETADATA"), 4005),
            }
            for port_key in ("PORT_PORTAL", "PORT_AIOSTREAMS", "PORT_AIOMETADATA"):
                val = env_vars.get(port_key) or os.environ.get(port_key)
                if val:
                    resp_env[port_key] = val
            resp_env["ports"] = ports
            resp_env["publicAddress"] = public_address_status(env_vars.get("BASE_URL") or os.environ.get("BASE_URL"), ports["aiostreams"])

            resp = {
                "appliance": True,
                "status": "online",
                "docker_ready": docker_ready,
                "aggregator_ready": aggregator_ready,
                "version": APP_VERSION,
                "aiostreams_version": aiostreams_version,
                "ports": ports,
                "env": resp_env
            }
            self.json_response(resp_env if env_only else resp)
        except Exception:
            self.json_response({"error": "Internal server error occurred while retrieving status."}, 500)

    def handle_api_repush_config(self):
        """Rebuild the AIOStreams default config and push it, without a full setup run.

        The optional JSON body may carry STREAMING_MODE, AIOMETADATA_TEMPLATE
        and/or ENABLE_ANIME_SOURCES; when present they are saved to .env first
        so the pushed config uses them (this is how the source-profile picker
        and the anime-sources toggle apply a change). With no body the current
        saved settings are re-pushed as-is.
        """
        try:
            body = self.read_json_body()
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
            return
        updates = {}
        if "STREAMING_MODE" in body:
            mode = body.get("STREAMING_MODE")
            if mode not in ("debrid", "usenet", "hybrid"):
                self.json_response({"success": False, "error": "Invalid streaming mode; must be debrid, usenet, or hybrid"}, 400)
                return
            updates["STREAMING_MODE"] = mode
        if "AIOMETADATA_TEMPLATE" in body:
            template = body.get("AIOMETADATA_TEMPLATE")
            if (not isinstance(template, str) or not template or ".." in template or "/" in template
                    or "\\" in template or not re.fullmatch(r"[A-Za-z0-9_.-]+", template)):
                self.json_response({"success": False, "error": "Invalid template filename"}, 400)
                return
            updates["AIOMETADATA_TEMPLATE"] = template
        if "ENABLE_ANIME_SOURCES" in body:
            anime = body.get("ENABLE_ANIME_SOURCES")
            if str(anime).lower() not in ("true", "false"):
                self.json_response({"success": False, "error": "Anime sources must be enabled or disabled"}, 400)
                return
            updates["ENABLE_ANIME_SOURCES"] = "true" if str(anime).lower() == "true" else "false"
        try:
            current_status = setup_snapshot().get("status")
        except Exception:
            with SETUP_LOCK:
                current_status = SETUP_JOB["status"]
        if current_status == "running":
            self.json_response({"success": False, "error": "Setup is already running."}, 409)
            return
        if updates:
            try:
                save_env_updates(updates)
            except ValueError as e:
                self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
                return
            except OSError:
                # A failed .env write used to escape this handler entirely
                # (dropped connection, no JSON error); surface it instead.
                self.json_response({"success": False, "error": "Could not save settings to .env."}, 500)
                return
        script = os.path.join(WEB_ROOT, "init", "bootstrap", "setup_stack.py")
        if not os.path.isfile(script):
            script = os.path.join(os.path.dirname(__file__), "..", "..", "init", "bootstrap", "setup_stack.py")
        if not os.path.isfile(script):
            self.json_response({"success": False, "error": "Profile builder is unavailable"}, 503)
            return
        # setup_stack only fills .env values that are missing from its
        # environment, and portal's os.environ may hold stale startup values
        # from before .env was edited, so overlay fresh saved .env values
        # first and apply the just-saved request updates on top.
        child_env = dict(os.environ)
        for source in (read_saved_env(), updates):
            for key, value in source.items():
                if not _is_protected_process_env(key):
                    child_env[key] = value
        try:
            result = subprocess.run(
                [sys.executable, "-u", script, "--push-config-only"],
                cwd=WEB_ROOT, env=child_env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            self.json_response({"success": False, "error": "Re-push timed out after 180s."}, 504)
            return
        except OSError:
            self.json_response({"success": False, "error": "Could not start the re-push."}, 503)
            return
        if result.returncode not in (0, 2):
            tail = "\n".join([line for line in (result.stdout or "").splitlines() if line.strip()][-3:])
            if tail:
                tail = self.redact_service_logs(tail)
            detail = f" Re-push output: {tail}" if tail else ""
            self.json_response({"success": False, "error": f"Re-push failed (exit {result.returncode}).{detail}"}, 500)
            return
        self.json_response({
            "success": True,
            "partial": result.returncode == 2,
            "message": "AIOStreams configuration re-pushed with warnings." if result.returncode == 2 else "AIOStreams configuration re-pushed.",
        })

    def handle_api_player_users(self, mutate=False):
        from tools.player_users import list_users, mutate_user, PlayerUsersError
        try:
            env = read_saved_env()
            uuid, _ = self._get_jellyfin_credentials()
            password = env.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD")
            base = dashboard_origin(env.get("BASE_URL") or os.environ.get("BASE_URL"),
                                    self.headers.get("Host", "localhost"),
                                    env.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS"), 3001)
            result = (mutate_user(uuid, password, base, self.read_json_body()) if mutate
                      else list_users(uuid, password, base))
            try:
                from tools.people import list_people
                result['people'] = list_people(base)
            except Exception:
                result['people'] = []
            self.json_response(result)
        except PlayerUsersError as error:
            self.json_response({"success": False, "error": str(error)}, error.status)
        except ValueError:
            self.json_response({"success": False, "error": "Invalid user request."}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Could not manage player users. Refresh before retrying."}, 500)

    def handle_api_people(self, mutate=False):
        from tools.people import create_person, delete_person, list_people, PeopleError
        from tools.player_users import PlayerUsersError
        try:
            env = read_saved_env()
            uuid, _ = self._get_jellyfin_credentials()
            password = env.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD")
            base = dashboard_origin(env.get("BASE_URL") or os.environ.get("BASE_URL"),
                                    self.headers.get("Host", "localhost"),
                                    env.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS"), 3001)
            if not mutate:
                result = {'success': True, 'people': list_people(base)}
            else:
                payload = self.read_json_body()
                action = payload.get('action')
                if action == 'create':
                    result = create_person(uuid, password, base, payload.get('name'),
                                           payload.get('tier') or 'locked', payload.get('fields'),
                                           aiometadata_profile_uuid=env.get('AIOMETADATA_PROFILE_UUID'))
                elif action == 'delete':
                    result = delete_person(uuid, password, base, payload.get('id'))
                else:
                    raise PeopleError('Unknown people action.')
            self.json_response(result)
        except (PeopleError, PlayerUsersError) as error:
            self.json_response({"success": False, "error": str(error)}, error.status)
        except ValueError:
            self.json_response({"success": False, "error": "Invalid people request."}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Could not manage people. Refresh before retrying."}, 500)

    def handle_api_manifest_info(self):
        try:
            install_info = _read_aiostreams_install_info([
                os.path.join(WEB_ROOT, "data", "aiostreams", "aiostreams_install.json"),
                os.path.join(WEB_ROOT, "data", "aiostreams_install.json"),
                "/data/aiostreams/aiostreams_install.json",
                "/data/aiostreams_install.json"
            ])

            # Local import follows this file's convention for tools/* helpers.
            from tools.env_secrets import parse_env_text

            env_vars = {}
            if os.path.isfile(ENV_PATH):
                with open(ENV_PATH, "r", encoding="utf-8", errors="ignore") as f:
                    env_vars = parse_env_text(f)

            request_host = self._safe_request_host()
            base_url = dashboard_origin(
                env_vars.get("BASE_URL") or os.environ.get("BASE_URL"),
                request_host, env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS"), 3001,
            )
            raw_uuid = install_info.get("uuid") or env_vars.get("DEFAULT_AIO_UUID")
            raw_enc = install_info.get("encrypted_password") or install_info.get("encryptedPassword") or env_vars.get("DEFAULT_AIO_ENCRYPTED_PASSWORD")

            uuid = str(raw_uuid).strip() if raw_uuid and str(raw_uuid).strip() not in ("null", "None", "") else None
            encrypted_password = str(raw_enc).strip() if raw_enc and str(raw_enc).strip() not in ("null", "None", "") else None
            quoted_uuid = urllib.parse.quote(uuid, safe="") if uuid else None
            quoted_enc = urllib.parse.quote(encrypted_password, safe="") if encrypted_password else None

            direct_manifest = f"{base_url}/stremio/{quoted_uuid}/{quoted_enc}/manifest.json" if quoted_uuid and quoted_enc else None
            alias_manifest = f"{base_url}/stremio/u/local/manifest.json"

            # AIOMetadata public subdomain and manifest
            aiom_profile = env_vars.get("AIOMETADATA_PROFILE_UUID") if "AIOMETADATA_PROFILE_UUID" in env_vars else os.environ.get("AIOMETADATA_PROFILE_UUID")
            configured_meta = env_vars.get("AIOMETADATA_HOST") or os.environ.get("AIOMETADATA_HOST")
            aiom_host = dashboard_origin(
                configured_meta, request_host,
                env_vars.get("PORT_AIOMETADATA") or os.environ.get("PORT_AIOMETADATA"), 4005,
                public_fallback=derive_aiometadata_host(base_url) if base_url.startswith("https://") else None,
            )
            aiom_path = f"/stremio/{urllib.parse.quote(aiom_profile, safe='')}" if aiom_profile else ""
            aiom_manifest = f"{aiom_host}{aiom_path}/manifest.json" if aiom_path else None

            jellyfin_enabled_val = (env_vars.get("JELLYFIN_ENABLED") or os.environ.get("JELLYFIN_ENABLED", "true")).lower() not in ("false", "0", "no")
            jellyfin_server = f"{base_url}/jellyfin/{quoted_uuid}/{quoted_enc}" if quoted_uuid and quoted_enc else f"{base_url}/jellyfin"
            jellyfin_web_player = f"{base_url}/jellyfin/{quoted_uuid}/{quoted_enc}/web/" if quoted_uuid and quoted_enc else f"{base_url}/jellyfin/web"
            jellyfin_web_player_proxy = f"/jellyfin/{quoted_uuid}/{quoted_enc}/web/" if quoted_uuid and quoted_enc else "/jellyfin/web/"
            jellyfin_server_proxy = f"/jellyfin/{quoted_uuid}/{quoted_enc}" if quoted_uuid and quoted_enc else "/jellyfin"
            aiostreams_admin = aiostreams_admin_url(
                base_url,
                env_vars.get("BASE_URL") or os.environ.get("BASE_URL"),
                request_host,
                env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", 3001),
            )
            resp = {
                "success": True,
                "uuid": uuid,
                "encryptedPassword": encrypted_password,
                "baseUrl": base_url,
                "publicAddress": public_address_status(
                    env_vars.get("BASE_URL") or os.environ.get("BASE_URL"),
                    env_vars.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", 3001),
                    install_info.get("base_url")),
                "directManifest": direct_manifest,
                "aliasManifest": alias_manifest,
                "aiostreamsConfigure": f"{base_url}/stremio/u/local/configure" if direct_manifest else f"{base_url}/configure",
                "aiostreamsDashboard": aiostreams_admin,
                "watchUrl": "/watch/",
                "jellyfinServer": jellyfin_server,
                "jellyfinWebPlayer": jellyfin_web_player,
                "jellyfinWebPlayerProxy": jellyfin_web_player_proxy,
                "jellyfinServerProxy": jellyfin_server_proxy,
                "jellyfinQuickConnect": f"{base_url}/jellyfin/quickconnect",
                "officialWebPlayer": "https://web.aiostreams.org",
                # Native player authentication uses a profile UUID/alias, not
                # the separate administrator account. UUID avoids stale aliases.
                "jellyfinUser": uuid,
                "remuxDbEnabled": env_vars.get("ENABLE_REMUXDB", "true").lower() not in ("false", "0", "no"),
                "mediaInfoProbeEnabled": True,
                "jellyfinEnabled": jellyfin_enabled_val,
                "aiometadataHost": aiom_host,
                "aiometadataConfigure": f"{aiom_host}{aiom_path}/configure",
                "aiometadataManifest": aiom_manifest,
                "aiometadataProfileUuid": aiom_profile or None,
                "aiometadataTemplate": env_vars.get("AIOMETADATA_TEMPLATE") or os.environ.get("AIOMETADATA_TEMPLATE") or "tamtaro-aiometadata-with-anime.json",
                "aiometadataAppliedTemplate": env_vars.get("AIOMETADATA_APPLIED_TEMPLATE") or os.environ.get("AIOMETADATA_APPLIED_TEMPLATE") or "",
            }
            proxy_origin = self._resolve_proxy_origin(env_vars)
            if proxy_origin:
                resp["proxyOrigin"] = proxy_origin
            self.json_response(resp)
        except Exception:
            self.json_response({"error": "Internal server error occurred while retrieving manifest info."}, 500)

    def redact_service_logs(self, output):
        return redact_log_text(output)

    def handle_api_logs(self):
        url_parts = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url_parts.query)
        container = (query.get("container") or [""])[0].strip()

        safe_containers = {
            "aiostreams", "portal", "controller", "flaresolverr",
            "prowlarr", "zilean", "shared-postgres", "shared-redis",
            "pictorium", "anime-meta", "bttrsubs",
            "aiometadata", "lumiere-db", "setup",
            "yomi", "cloudflared"
        }

        if container:
            if container not in safe_containers:
                self.json_response({"error": "Unknown or unsupported container name."}, 400)
                return
            if container == "setup":
                snap = setup_snapshot()
                logs_text = "\n".join(snap.get("logs", [])) or "No setup logs recorded yet."
                self.json_response({
                    "container": "setup",
                    "logs": self.redact_service_logs(logs_text),
                    "status": snap.get("status", "idle"),
                    "step": snap.get("step", "")
                })
                return

            try:
                tail = int((query.get("tail") or ["60"])[0] or 60)
            except (ValueError, TypeError):
                tail = 60
            tail = max(1, min(tail, 500))

            # The Compose controller owns all Docker access; the portal
            # container has no Docker socket of its own. Fall through to the
            # /var/log files when the controller is unavailable.
            if os.environ.get("COMPOSE_CONTROL_SOCKET"):
                try:
                    status, payload = control_request(
                        "GET", f"/logs?container={urllib.parse.quote(container)}&tail={tail}")
                    if status == 200 and isinstance(payload, dict) and payload.get("logs") is not None:
                        self.json_response({"container": container,
                                            "logs": self.redact_service_logs(payload["logs"])})
                        return
                except Exception:
                    pass

            # 2. Try log files in /var/log/
            log_path = f"/var/log/{container}.log"
            if not os.path.isfile(log_path):
                log_path = f"/var/log/aio/{container}.log"
            if os.path.isfile(log_path):
                try:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.readlines()
                        self.json_response({"container": container, "logs": self.redact_service_logs("".join(lines[-tail:])[-65536:].strip())})
                        return
                except Exception:
                    pass

            self.json_response({"error": f"No logs are available for {container}. Check that the service has started."}, 404)
            return

        logs = {}
        for name, path in [("dockerd", "/var/log/dockerd.log"), ("portal", "/var/log/portal_server.log")]:
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.readlines()
                        logs[name] = self.redact_service_logs("".join(lines[-100:]))
                except Exception:
                    logs[name] = "Error reading log."
            else:
                logs[name] = "Log file not found."

        self.json_response(logs)

    def handle_api_flaresolverr(self):
        flaresolverr_url = os.environ.get("FLARESOLVERR_URL", "http://flaresolverr:8191").rstrip("/")
        endpoints = [f"{flaresolverr_url}/health"]
        fb = get_service_fallback_url(endpoints[0])
        if fb and fb not in endpoints:
            endpoints.append(fb)
        resp_bytes = None
        for ep in endpoints:
            try:
                req = urllib.request.Request(ep, headers={"User-Agent": "AIO-Local-Stack/1.0"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    resp_bytes = resp.read()
                    break
            except Exception:
                pass
        if resp_bytes is not None:
            version = "v3.3+"
            try:
                data = json.loads(resp_bytes.decode("utf-8", errors="ignore"))
                if isinstance(data, dict):
                    version = data.get("version") or data.get("msg") or "v3.3+"
            except Exception:
                pass
            self.json_response({
                "status": "online",
                "reachable": True,
                "version": version,
                "url": flaresolverr_url,
                "message": f"Antibot Proxy ({version}) is active and ready to bypass Cloudflare challenges for scrapers."
            })
            return
        self.json_response({
            "status": "offline",
            "reachable": False,
            "url": flaresolverr_url,
            "message": f"Antibot proxy is not responding at {flaresolverr_url}."
        }, 503)

    def handle_api_benchmark(self):
        results = {}
        targets = [
            ("aiostreams", os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/") + "/manifest.json"),
            ("aiometadata", os.environ.get("AIOMETADATA_URL", "http://aiometadata:4005").rstrip("/") + "/manifest.json"),
            ("flaresolverr", os.environ.get("FLARESOLVERR_URL", "http://flaresolverr:8191").rstrip("/") + "/health"),
            ("yomi", os.environ.get("YOMI_URL", "http://yomi:8080").rstrip("/") + "/health"),
            ("zilean", os.environ.get("ZILEAN_URL", "http://zilean:8181").rstrip("/") + "/dmm/filtered?query=Inception"),
            ("prowlarr", os.environ.get("PROWLARR_URL", "http://prowlarr:9696").rstrip("/") + "/ping")
        ]
        for name, url in targets:
            t0 = time.monotonic()
            candidate_urls = [url]
            fb = get_service_fallback_url(url)
            if fb and fb not in candidate_urls:
                candidate_urls.append(fb)
            success = False
            last_err = None
            for candidate in candidate_urls:
                try:
                    req = urllib.request.Request(candidate, headers={"User-Agent": "AIO-Benchmark/1.0"})
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        resp.read(256)
                        ms = round((time.monotonic() - t0) * 1000, 1)
                        results[name] = {"status": "ok", "latency_ms": ms}
                        success = True
                        break
                except Exception as e:
                    last_err = e
            if not success:
                results[name] = {"status": "unreachable", "error": type(last_err).__name__ if last_err else "Error"}

        env = read_saved_env()
        debrid_results = {}
        for prov in ("realdebrid", "torbox", "premiumize"):
            env_key = PROVIDER_VALIDATORS[prov][0]
            if env.get(env_key):
                t0 = time.monotonic()
                try:
                    res = validate_provider(prov, env[env_key])
                    ms = round((time.monotonic() - t0) * 1000, 1)
                    debrid_results[prov] = {"status": res.get("status"), "latency_ms": ms}
                except Exception as e:
                    debrid_results[prov] = {"status": "error", "error": redact_log_text(str(e))}

        self.json_response({
            "success": True,
            "internal_latencies": results,
            "debrid_latencies": debrid_results,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")
        })

    def handle_api_save_env(self):
        try:
            data = self.read_json_body()
            if {"AIO_PASSWORD_PREVIOUS", "AIO_PORTAL_MANAGED_PASSWORD", "AIOMETADATA_APPLIED_TEMPLATE"} & data.keys():
                raise ValueError("Password migration and applied metadata preset settings are managed by the stack")
            unknown = sorted(key for key in data if key not in ALLOWED_SAVE_ENV_KEYS)
            if unknown:
                raise ValueError(f"Unsupported environment variable(s): {', '.join(unknown)}")
            if "ADDON_PASSWORD" in data:
                password = data["ADDON_PASSWORD"]
                if not isinstance(password, str) or not re.fullmatch(r"[A-Za-z0-9_.!@%+~=-]{12,64}", password):
                    raise ValueError("Use 12–64 characters: letters, numbers, or _ . ! @ % + ~ = -")
                if password.isdigit():
                    raise ValueError("Use letters or symbols in addition to numbers.")
                if password.lower() in COMMON_PASSWORDS:
                    raise ValueError("That password is too common. Add words or numbers and try again.")

            for cf_key in ("CLOUDFLARE_TUNNEL_TOKEN", "CLOUDFLARE_ZONE_ID", "CLOUDFLARE_API_TOKEN"):
                if cf_key in data and isinstance(data[cf_key], str):
                    val = data[cf_key].strip()
                    if cf_key == "CLOUDFLARE_TUNNEL_TOKEN":
                        token_match = re.search(r'(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["\']?)([^"\'\s]+)\1', val, re.IGNORECASE)
                        if token_match:
                            val = token_match.group(2)
                        else:
                            val = val.strip("\"'")
                            words = val.split()
                            if len(words) > 1:
                                longest = max(words, key=len)
                                if len(longest) >= 20:
                                    val = longest
                    else:
                        val = val.strip("\"'")
                    data[cf_key] = val.strip()

            saved_env = read_saved_env()
            data = form_updates(data, saved_env)
            # NZB URL is masked in /api/env (secret query params stripped): an
            # unchanged masked value must not overwrite the stored URL.
            _stored_nzb = saved_env.get("NZB_INDEXER_URL") or ""
            _incoming_nzb = data.get("NZB_INDEXER_URL")
            if _stored_nzb and isinstance(_incoming_nzb, str) and _incoming_nzb.strip():
                if _public_nzb_url(saved_env) == _incoming_nzb.strip():
                    data["NZB_INDEXER_URL"] = _stored_nzb
            for key, value in data.items():
                if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
                    raise ValueError("Invalid environment variable name")
                if value is not None and (not isinstance(value, (str, int, float, bool))
                        or any(c in str(value) for c in "\r\n\x00$'\"")):
                    raise ValueError("Values must be single-line scalars without quotes or dollar interpolation")

            keys_to_update = {
                str(k): ("true" if v else "false") if isinstance(v, bool) else str(v).strip()
                for k, v in data.items() if v is not None
            }
            keys_to_update = _normalize_replica_updates(keys_to_update, saved=saved_env)
            validate_env_field_updates(keys_to_update, require_http_nzb=True)
            if "BASE_URL" in keys_to_update:
                keys_to_update["BASE_URL"] = normalize_base_url(
                    keys_to_update["BASE_URL"],
                    keys_to_update.get("PORT_AIOSTREAMS") or saved_env.get("PORT_AIOSTREAMS") or os.environ.get("PORT_AIOSTREAMS", 3001))
                existing = dict(saved_env)
                old_urls = {}
                try:
                    old_urls = public_service_urls(normalize_base_url(existing.get("BASE_URL")))
                except (ValueError, TypeError):
                    old_urls = {}
                for key, url in public_service_urls(keys_to_update["BASE_URL"]).items():
                    current = existing.get(key, "")
                    current_host = urllib.parse.urlsplit(current).hostname
                    if key not in keys_to_update and (not current or current == old_urls.get(key) or current_host in ("localhost", "127.0.0.1")):
                        keys_to_update[key] = url

            save_env_updates(keys_to_update)
            self.json_response({
                "success": True,
                "applied": False,
                "message": "Configuration saved. Choose Connect my stack to apply it.",
            })
        except (ValueError, UnicodeError) as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while saving configuration."}, 500)

    def handle_api_restart(self):
        try:
            service = None
            apply_settings = False
            body = self.read_json_body(max_size=4096)
            if body:
                if "apply" in body and not isinstance(body["apply"], bool):
                    self.json_response({"success": False, "error": "Invalid restart request"}, 400)
                    return
                apply_settings = body.get("apply", False)
                if body.get("service"):
                    candidate = str(body["service"]).strip()
                    allowed_services = {
                        "aiostreams", "zilean", "prowlarr", "aiometadata",
                        "bttrsubs", "cloudflared", "shared-postgres", "shared-redis",
                        "lumiere-db",
                        "pictorium", "flaresolverr", "yomi", "anime-meta",
                    }
                    if candidate not in allowed_services:
                        self.json_response({"success": False, "error": f"Unknown or unsupported service: {candidate}"}, 400)
                        return
                    service = candidate
            if os.environ.get("COMPOSE_CONTROL_SOCKET"):
                path = "/restart/" + service if service and not apply_settings else "/apply"
                status, resp = control_request("POST", path)
                self.json_response(resp, status if status in (200, 202, 409) else 503)
                return
            if apply_settings:
                self.json_response({"success": False, "error": "Applying saved settings requires the Compose controller. Recreate the affected services with Docker Compose."}, 503)
                return
            self.json_response({"success": False, "error": "Restarting services requires the Compose controller. Run docker compose restart <service> on the host instead."}, 503)
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while restarting stack."}, 500)

    def handle_api_templates(self):
        try:
            templates_dir = os.path.join(WEB_ROOT, "templates")
            result = []
            if os.path.isdir(templates_dir):
                for root, dirs, files in os.walk(templates_dir):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    for file in files:
                        if file.endswith(".json") and not file.startswith("."):
                            rel_path = os.path.relpath(os.path.join(root, file), WEB_ROOT).replace("\\", "/")
                            result.append({"name": file, "path": rel_path})

            self.json_response({"templates": result})
        except Exception:
            self.json_response({"templates": []})

    def handle_api_backup(self):
        try:
            backup_dir = Path(WEB_ROOT) / "backups"
            if backup_dir.is_symlink():
                raise ValueError("Unsafe backup location")
            backup_dir.mkdir(parents=True, exist_ok=True)
            sys.path.insert(0, str(WEB_ROOT))
            import tools.backup as stack_backup
            with BACKUP_LOCK:
                archive = stack_backup.create_backup(backup_dir, Path(WEB_ROOT), label="manual")
            if not archive.resolve().is_relative_to(backup_dir.resolve()):
                raise ValueError("Unsafe backup path")
            try:
                import tools.activity as stack_activity
                stack_activity.record("backup-created", archive.name)
            except Exception:
                pass

            size = archive.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Disposition", f'attachment; filename="{archive.name}"')
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(archive, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
        except Exception:
            self.json_response({"error": "Backup creation failed"}, 500)

    def handle_api_health_stats(self):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.resources as stack_res
            import tools.backup as stack_backup
            import tools.watchdog as stack_watchdog

            res_stats = stack_res.get_stack_resources(filter_aio=True)
            bk_stats = stack_backup.get_backup_telemetry(Path(WEB_ROOT) / "backups", Path(WEB_ROOT))
            wd_telemetry = stack_watchdog.get_watchdog_telemetry()

            # Ensure we have active probe results for the dashboard
            if not wd_telemetry.get("last_probe"):
                wd_summary = stack_watchdog.probe_all_services(auto_restart=False)
                wd_telemetry = stack_watchdog.get_watchdog_telemetry()
                services_probed = wd_summary.get("services", [])
            else:
                services_probed = []

            zilean_stats = wd_telemetry.get("zilean_stats") or stack_watchdog.get_zilean_stats()
            indexer_health = wd_telemetry.get("indexer_health") or stack_watchdog.check_prowlarr_indexers()
            payload = {
                "success": True,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "resources": res_stats,
                "backup": bk_stats,
                "watchdog": wd_telemetry,
                "zilean": zilean_stats,
                "indexer_health": indexer_health,
                "services": services_probed
            }
            self.json_response(payload)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving health statistics."}, 500)

    def handle_api_watchdog(self, run_probe=False):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.watchdog as stack_watchdog
            if run_probe:
                summary = stack_watchdog.probe_all_services(auto_restart=False)
                self.json_response(summary)
            else:
                telemetry = stack_watchdog.get_watchdog_telemetry()
                self.json_response(telemetry)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while querying watchdog."}, 500)

    def handle_api_health_stream(self):
        """Server-Sent Events endpoint streaming live health telemetry and per-service latencies."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        try:
            for _ in range(30):
                try:
                    data = get_cached_watchdog_telemetry(max_age=3.0)
                    payload = f"event: telemetry\ndata: {json.dumps(data)}\n\n".encode("utf-8")
                    self.wfile.write(payload)
                    self.wfile.flush()
                    time.sleep(3.0)
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break
                except Exception:
                    break
        finally:
            self.close_connection = True

    def handle_api_player_preferences_get(self):
        self.json_response(get_player_preferences())

    def handle_api_player_preferences_post(self):
        try:
            body = self.read_json_body()
            if not isinstance(body, dict):
                self.json_response({"error": "Invalid JSON body"}, 400)
                return
            saved = save_player_preferences(body)
            uuid, _ = self._get_jellyfin_credentials()
            env_vars = read_saved_env()
            password = env_vars.get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD") or ""
            synced = sync_player_preferences_to_aiostreams(saved, uuid=uuid, password=password)
            self.json_response({
                "success": True,
                "preferences": saved,
                "synced": synced,
                "sync_detail": {
                    "audioLanguage": "merged" if synced else "not-configured",
                    "subtitleLanguage": "portal-local",
                    "note": "AIOStreams has no subtitle-language setting; subtitle/font presets stay portal-local.",
                },
            })
        except PlayerPrefsSyncError as e:
            safe_err = redact_log_text(str(e))
            self.json_response({"success": False, "error": safe_err, "detail": safe_err, "preferences": saved}, e.status)
        except ValueError as e:
            self.json_response({"error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"error": "Internal server error occurred while saving preferences."}, 500)

    def handle_api_config_bundle_raw(self):
        if not self.authorize():
            return
        # Host-generated infrastructure secrets are regenerated by
        # env-init on the target install; never export them in a bundle
        # (the UI encrypts the download client-side, but the endpoint
        # itself should not hand out keys no restore needs).
        bundle_exclude = {
            "SECRET_KEY", "POSTGRES_PASSWORD", "PROWLARR_API_KEY",
            "PICTORIUM_ADMIN_TOKEN", "BTTRSUBS_CONFIG_SECRET",
            "YOMI_ADMIN_TOKEN",
            "AIO_CONTROL_TOKEN", "AIO_PASSWORD_PREVIOUS",
            "REDIS_PASSWORD", "ZILEAN_DB_PASSWORD", "AIOMETADATA_DB_PASSWORD",
        }
        env_vars = {k: v for k, v in read_saved_env().items() if k not in bundle_exclude}
        prefs = get_player_preferences()
        self.json_response({
            "env": env_vars,
            "player_preferences": prefs,
            "version": "aio-bundle-v2",
            "exported_at": datetime.now(timezone.utc).isoformat()
        })

    def handle_api_engine_status(self):
        aio_url = os.environ.get("AIOSTREAMS_URL", "http://aiostreams:3000").rstrip("/")
        password = read_saved_env().get("ADDON_PASSWORD") or os.environ.get("ADDON_PASSWORD", "")
        if not password:
            self.json_response({"available": False})
            return
        endpoints = [aio_url + "/api/v1/dashboard/engine/status"]
        fallback = get_service_fallback_url(endpoints[0])
        if fallback and fallback not in endpoints:
            endpoints.append(fallback)
        for endpoint in endpoints:
            base = endpoint[: -len("/api/v1/dashboard/engine/status")]
            try:
                cookie = _aiostreams_admin_cookie(base, password)
                if not cookie:
                    continue
                payload = _fetch_engine_status(endpoint, cookie)
                if payload is None:
                    # Session expired or rotated upstream — re-login once.
                    cookie = _aiostreams_admin_cookie(base, password, force=True)
                    if not cookie:
                        continue
                    payload = _fetch_engine_status(endpoint, cookie)
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    self.json_response(_engine_status_dto(data))
                    return
            except Exception:
                continue
        self.json_response({"available": False})

    def handle_api_zilean_stats(self):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.watchdog as stack_watchdog
            stats = stack_watchdog.get_zilean_stats()
            self.json_response({"success": True, "stats": stats})
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving Zilean statistics."}, 500)

    def handle_api_lumiere_stats(self):
        try:
            endpoints = ["http://lumiere-db:8000/etl/status", "http://127.0.0.1:8000/etl/status"]
            data = None
            for ep in endpoints:
                try:
                    req = urllib.request.Request(ep, headers={"User-Agent": "AIO-Portal"})
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            candidate = json.loads(resp.read().decode("utf-8"))
                            if isinstance(candidate, dict):
                                data = candidate
                                break
                except Exception:
                    continue

            manifest_info = {}
            lumiere_dir = Path(WEB_ROOT) / "data" / "lumiere-db"
            if lumiere_dir.is_dir():
                manifest_files = list(lumiere_dir.glob("search/*/manifest.json"))
                if manifest_files:
                    manifest_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                    try:
                        candidate = json.loads(manifest_files[0].read_text(encoding="utf-8"))
                        if isinstance(candidate, dict):
                            manifest_info = candidate
                    except Exception:
                        pass

            if data is None and not manifest_info:
                self.json_response({"success": False, "error": "LumiereDB is unreachable or not initialized yet."}, 503)
                return

            online = data is not None
            index = (data or {}).get("index")
            index = index if isinstance(index, dict) else {}
            result = {
                "success": True,
                "online": online,
                "phase": data.get("phase") if online else "offline",
                "ready": online and index.get("ready") is True,
                "generationId": index.get("generationId", "") if online else manifest_info.get("indexVersion", ""),
                "datasetDate": manifest_info.get("datasetDate", ""),
                "docs": manifest_info.get("docs"),
                "episodes": manifest_info.get("episodes"),
                "people": manifest_info.get("people"),
                "names": manifest_info.get("names"),
                "builtAt": manifest_info.get("builtAt", ""),
                "lastPollAt": data.get("lastPollAt") if data else None,
                "nextPollAt": data.get("nextPollAt") if data else None,
            }
            self.json_response(result)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving Lumiere statistics."}, 500)

    def handle_api_yomi_stats(self):
        try:
            base = os.environ.get("YOMI_URL", "http://yomi:8080").rstrip("/")
            endpoints = self._service_candidate_urls(base + "/health")
            for ep in endpoints:
                try:
                    req = urllib.request.Request(ep, headers={"User-Agent": "AIO-Portal"})
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            data = json.loads(resp.read().decode("utf-8"))
                            if isinstance(data, dict):
                                self.json_response({"success": True, **data})
                                return
                except Exception:
                    continue
            self.json_response({"success": False, "error": "Yomi is unreachable or not enabled."}, 503)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving Yomi statistics."}, 500)

    def handle_api_bypassarr_stats(self):
        try:
            base = os.environ.get("FLARESOLVERR_URL", "http://flaresolverr:8191").rstrip("/")
            endpoints = self._service_candidate_urls(base + "/stats?format=json")
            for ep in endpoints:
                try:
                    req = urllib.request.Request(ep, headers={"User-Agent": "AIO-Portal"})
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            data = json.loads(resp.read().decode("utf-8"))
                            if isinstance(data, dict):
                                self.json_response({"success": True, **data})
                                return
                except Exception:
                    continue
            self.json_response({"success": False, "error": "Bypassarr is unreachable or not started."}, 503)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving Bypassarr statistics."}, 500)

    @staticmethod
    def _validate_public_probe_url(raw_url):
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise ValueError("Provide a valid public http(s) URL to probe.")
        candidate = raw_url.strip()
        if any(ord(c) <= 32 or ord(c) == 127 for c in candidate):
            raise ValueError("Provide a valid public http(s) URL to probe.")
        parsed = urllib.parse.urlsplit(candidate)
        host = (parsed.hostname or "").strip()
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Provide a valid public http(s) URL to probe.") from exc
        if parsed.scheme not in ("http", "https") or not host or parsed.username is not None or parsed.password is not None:
            raise ValueError("Provide a valid public http(s) URL to probe.")
        if port is not None and not (1 <= port <= 65535):
            raise ValueError("Provide a valid public http(s) URL to probe.")
        try:
            validate_external_host(host, port or (443 if parsed.scheme == "https" else 80), require_fqdn=True, allow_private=False)
        except ValueError as exc:
            raise ValueError("Provide a valid public http(s) URL to probe.") from exc
        return candidate

    def handle_api_bypassarr_probe(self):
        try:
            payload = self.read_json_body()
            raw_url = payload.get("url")
            if raw_url is None or raw_url == "":
                raw_url = "https://www.scrapingcourse.com/cloudflare-challenge"
            probe_url = self._validate_public_probe_url(raw_url)
            base = os.environ.get("FLARESOLVERR_URL", "http://flaresolverr:8191").rstrip("/")
            req_body = json.dumps({"cmd": "request.get", "url": probe_url, "maxTimeout": 15000}).encode("utf-8")
            for ep in self._service_candidate_urls(base + "/v1"):
                try:
                    t0 = time.monotonic()
                    req = urllib.request.Request(ep, data=req_body, headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        ms = round((time.monotonic() - t0) * 1000, 1)
                        sol = data.get("solution") if isinstance(data, dict) else {}
                        self.json_response({
                            "success": data.get("status") == "ok",
                            "status": data.get("status"),
                            "message": data.get("message", ""),
                            "httpStatus": sol.get("status") if isinstance(sol, dict) else None,
                            "elapsedMs": ms,
                        })
                        return
                except Exception:
                    continue
            self.json_response({"success": False, "error": "Bypassarr probe failed or timed out."}, 502)
        except ValueError as e:
            self.json_response({"success": False, "error": str(e)}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while probing Bypassarr."}, 500)

    def handle_api_lumiere_search(self):
        try:
            url_parts = urllib.parse.urlsplit(self.path)
            query_params = urllib.parse.parse_qs(url_parts.query)
            q = (query_params.get("q") or query_params.get("query") or [""])[0].strip()
            if not q:
                self.json_response({"success": True, "query": "", "latencyMs": 0, "count": 0, "items": []})
                return

            try:
                limit = min(max(int((query_params.get("limit") or ["10"])[0] or 10), 1), 50)
            except (ValueError, TypeError):
                limit = 10
            encoded_query = urllib.parse.quote(q, safe="")
            endpoints = [
                f"http://lumiere-db:8000/search?query={encoded_query}&limit={limit}",
                f"http://127.0.0.1:8000/search?query={encoded_query}&limit={limit}"
            ]
            data = None
            t0 = time.perf_counter()
            for ep in endpoints:
                try:
                    req = urllib.request.Request(ep, headers={"User-Agent": "AIO-Portal"})
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        if resp.status == 200:
                            data = json.loads(resp.read().decode("utf-8"))
                            break
                except Exception:
                    continue
            t1 = time.perf_counter()
            latency_ms = round((t1 - t0) * 1000, 1)

            if data is None:
                self.json_response({"success": False, "error": "LumiereDB is unreachable or not responding."}, 503)
                return

            raw_items = data.get("items", []) if isinstance(data, dict) else []
            items = []
            for item in raw_items:
                if isinstance(item, dict) and item.get("tconst"):
                    items.append({
                        "imdbId": item.get("tconst"),
                        "title": item.get("primaryTitle") or item.get("originalTitle") or "Untitled",
                        "year": item.get("startYear"),
                        "type": item.get("titleType") or "movie",
                        "popularity": item.get("popularity", 0),
                    })

            self.json_response({
                "success": True,
                "query": q,
                "latencyMs": latency_ms,
                "count": len(items),
                "items": items
            })
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while searching Lumiere database."}, 500)

    def handle_api_activity(self):
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                limit = int((query.get("limit") or ["50"])[0])
            except (ValueError, TypeError):
                limit = 50
            sys.path.insert(0, str(WEB_ROOT))
            import tools.activity as stack_activity
            self.json_response({"entries": stack_activity.read_recent(limit)})
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving activity."}, 500)

    def handle_api_backups_list(self):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.backup as stack_backup
            telemetry = stack_backup.get_backup_telemetry(Path(WEB_ROOT) / "backups", Path(WEB_ROOT))
            telemetry["schedule"] = backup_schedule()
            self.json_response(telemetry)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving backups list."}, 500)

    def handle_api_backups_prune(self):
        try:
            payload = self.read_json_body()
            sys.path.insert(0, str(WEB_ROOT))
            import tools.backup as stack_backup
            try:
                raw_keep = payload.get("keep_last")
                keep_last = stack_backup.default_keep_last(Path(WEB_ROOT)) if raw_keep is None else int(raw_keep)
                if keep_last < 1:
                    keep_last = 1
                elif keep_last > 100:
                    keep_last = 100
            except (ValueError, TypeError):
                self.json_response({"success": False, "error": "keep_last must be a positive integer."}, 400)
                return
            with BACKUP_LOCK:
                res = stack_backup.prune_backups(Path(WEB_ROOT) / "backups", keep_last=keep_last, root=Path(WEB_ROOT))
            try:
                import tools.activity as stack_activity
                stack_activity.record("backups-pruned", f"kept last {keep_last}; pruned {len(res.get('pruned', []))}")
            except Exception:
                pass
            self.json_response(res)
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while pruning backups."}, 500)

    def handle_api_backups_restore(self):
        global _PLAYER_PREFS_MEMORY_CACHE
        try:
            payload = self.read_json_body()
            filename = payload.get("filename")
            if not isinstance(filename, str) or not filename.strip():
                self.json_response({"success": False, "error": "Backup filename is required."}, 400)
                return
            filename = filename.strip()
            if (
                "/" in filename
                or "\\" in filename
                or ".." in filename
                or "\x00" in filename
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.tar\.gz", filename)
            ):
                self.json_response({"success": False, "error": "Invalid backup filename."}, 400)
                return
            backup_dir = Path(WEB_ROOT) / "backups"
            if backup_dir.is_symlink():
                self.json_response({"success": False, "error": "Backups directory cannot be a symbolic link."}, 400)
                return
            resolved_dir = backup_dir.resolve()
            candidate = backup_dir / filename
            if candidate.is_symlink():
                self.json_response({"success": False, "error": "Symbolic link backups are not allowed."}, 400)
                return
            resolved_target = candidate.resolve()
            if resolved_target.parent != resolved_dir or not resolved_target.is_relative_to(resolved_dir):
                self.json_response({"success": False, "error": "Backup path must stay inside backups directory."}, 400)
                return
            if not resolved_target.is_file():
                self.json_response({"success": False, "error": "Backup archive not found."}, 404)
                return
            try:
                job = setup_snapshot()
            except (OSError, ValueError, http.client.HTTPException):
                self.json_response({"success": False, "error": "Cannot confirm controller status. Retry later."}, 503)
                return
            if job.get("updating") or job.get("status") == "running":
                self.json_response({"success": False, "error": "Wait for setup or updates to finish before restoring."}, 409)
                return
            sys.path.insert(0, str(WEB_ROOT))
            import tools.backup as stack_backup
            # Preflight: refuse doomed restores before anything is overwritten.
            preflight = stack_backup.preflight_restore(resolved_target)
            if not preflight.get("ok"):
                try:
                    import tools.activity as stack_activity
                    stack_activity.record("backup-restore-refused", f"{filename}: {'; '.join(preflight.get('errors', []))}")
                except Exception:
                    pass
                self.json_response({
                    "success": False,
                    "filename": filename,
                    "error": "Backup failed preflight checks: " + "; ".join(preflight.get("errors", ["unknown error"])),
                    "preflight": preflight,
                }, 400)
                return
            with BACKUP_LOCK, ENV_LOCK:
                if not resolved_target.is_file():
                    self.json_response({"error": "Selected archive is no longer available."}, 404)
                    return
                if Path(ENV_PATH).is_file():
                    stack_backup.create_backup(backup_dir, Path(WEB_ROOT), configuration_only=True,
                                               keep_last=0, label="pre-restore")
                ok = stack_backup.restore_backup(resolved_target, Path(WEB_ROOT))
                _ENV_CACHE.update(data={}, mtime=0.0, source="")
                _PLAYER_PREFS_MEMORY_CACHE = None
            try:
                import tools.activity as stack_activity
                stack_activity.record("backup-restored" if ok else "backup-restore-failed", filename)
            except Exception:
                pass
            if not ok:
                self.json_response({
                    "success": False,
                    "filename": filename,
                    "error": "Backup restore failed. Check archive integrity or database status."
                }, 500)
                return
            self.json_response({
                "success": True,
                "filename": filename,
                "message": f"Backup restored from {filename}. Restart the stack to apply restored data."
            })
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while restoring backup."}, 500)

    def handle_api_resources(self):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            import tools.resources as stack_res
            stats = stack_res.get_stack_resources(filter_aio=True)
            self.json_response(stats)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while retrieving resources."}, 500)

    def handle_api_clean_cache(self):
        try:
            payload = self.read_json_body()
            dry_run = payload.get("dry_run", False)
            include_poster_cache = payload.get("include_poster_cache", False)
            if not isinstance(dry_run, bool) or not isinstance(include_poster_cache, bool):
                self.json_response({"success": False, "error": "dry_run and include_poster_cache must be booleans."}, 400)
                return
            sys.path.insert(0, str(WEB_ROOT))
            import tools.clean_cache as stack_cleaner
            res = stack_cleaner.clean_stack_cache(
                Path(WEB_ROOT),
                include_poster_cache=include_poster_cache,
                dry_run=dry_run,
            )
            self.json_response(res)
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while cleaning cache."}, 500)

    def handle_api_cloudflare_status(self):
        try:
            sys.path.insert(0, str(WEB_ROOT))
            from tools.cloudflare_helper import (
                check_cloudflare_containers,
                parse_tunnel_token,
                recommend_cloudflare_origin,
            )
            containers = check_cloudflare_containers()
            env_vars = read_saved_env()
            topology = recommend_cloudflare_origin(containers, env_vars=env_vars)
            token = env_vars.get("CLOUDFLARE_TUNNEL_TOKEN") or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") or ""
            meta = parse_tunnel_token(token) if token else {"valid": False}
            base_url = env_vars.get("BASE_URL") or os.environ.get("BASE_URL") or ""
            parsed_host = ""
            if base_url:
                try:
                    parsed_host = urllib.parse.urlsplit(base_url).netloc.split(":")[0]
                except Exception:
                    pass

            self.json_response({
                "success": True,
                "available": containers.get("available", False),
                "local_tunnel": containers.get("local_tunnel"),
                "external_connectors": containers.get("external_connectors", []),
                "has_external": containers.get("has_external", False),
                "token_configured": bool(token),
                "api_token_configured": bool(env_vars.get("CLOUDFLARE_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN")),
                "zone_id": env_vars.get("CLOUDFLARE_ZONE_ID") or os.environ.get("CLOUDFLARE_ZONE_ID") or "",
                "is_run_token": meta.get("is_run_token", False),
                "tunnel_metadata": meta,
                "current_host": parsed_host,
                **topology,
            })
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while checking Cloudflare status."}, 500)

    @staticmethod
    def _str_field(payload, key):
        val = payload.get(key)
        if val is None:
            return ""
        if not isinstance(val, str):
            raise ValueError(f"{key} must be a string.")
        return val.strip()

    @staticmethod
    def _bool_field(payload, key, default=False):
        if key not in payload:
            return default
        val = payload[key]
        if not isinstance(val, bool):
            raise ValueError(f"{key} must be a boolean.")
        return val

    def _resolve_cloudflare_tunnel_params(self, payload, env_vars, parse_tunnel_token):
        req_tunnel_token = self._str_field(payload, "tunnel_token")
        saved_tunnel_token = (env_vars.get("CLOUDFLARE_TUNNEL_TOKEN") or os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") or "").strip()
        tunnel_token = req_tunnel_token or saved_tunnel_token
        meta = parse_tunnel_token(tunnel_token) if tunnel_token else {"valid": False}
        cname_target = self._str_field(payload, "cname_target")
        if not cname_target and meta.get("valid"):
            cname_target = meta.get("cname_target") or ""
        if not cname_target and saved_tunnel_token:
            saved_meta = parse_tunnel_token(saved_tunnel_token)
            if saved_meta.get("valid"):
                cname_target = saved_meta.get("cname_target") or ""
                if not meta.get("valid"):
                    meta = saved_meta

        account_id = self._str_field(payload, "account_id") or meta.get("account_id")
        tunnel_id = self._str_field(payload, "tunnel_id") or meta.get("tunnel_id")
        if not tunnel_id and cname_target:
            target_meta = parse_tunnel_token(cname_target)
            if target_meta.get("valid"):
                tunnel_id = target_meta.get("tunnel_id")
                if not account_id:
                    account_id = target_meta.get("account_id")
        return req_tunnel_token, meta, cname_target, account_id, tunnel_id

    @staticmethod
    def _sync_base_url_after_dns_push(res, hostname, aiometadata_hostname, curr_env, sync_base_url):
        pushed_host = (res.get("hostname") or hostname or "").strip().lower()
        recommended_base_url = normalize_base_url(f"https://{pushed_host}")
        raw_current_base = (curr_env.get("BASE_URL") or os.environ.get("BASE_URL") or "").strip()
        if raw_current_base:
            try:
                current_base_url = normalize_base_url(raw_current_base)
            except ValueError:
                current_base_url = raw_current_base
        else:
            current_base_url = ""
        base_url_mismatch = current_base_url.rstrip("/").lower() != recommended_base_url.rstrip("/").lower()
        res["current_base_url"] = current_base_url
        res["recommended_base_url"] = recommended_base_url
        res["base_url_mismatch"] = base_url_mismatch
        res["base_url_synced"] = False

        if not (sync_base_url and base_url_mismatch):
            return
        if any(c in recommended_base_url for c in "\r\n\x00$'\""):
            raise ValueError("Recommended BASE_URL contains invalid scalar characters.")
        base_updates = {"BASE_URL": recommended_base_url}
        try:
            old_urls = public_service_urls(current_base_url) if current_base_url else {}
        except ValueError:
            old_urls = {}
        for svc_key, svc_url in public_service_urls(recommended_base_url).items():
            existing_val = (curr_env.get(svc_key) or "").strip()
            existing_host = urllib.parse.urlsplit(existing_val).hostname
            if not existing_val or existing_val == old_urls.get(svc_key) or existing_host in ("localhost", "127.0.0.1"):
                base_updates[svc_key] = svc_url
        if aiometadata_hostname:
            clean_aiom = normalize_base_url(f"https://{aiometadata_hostname.strip().lower()}")
            if not any(c in clean_aiom for c in "\r\n\x00$'\""):
                base_updates["AIOMETADATA_HOST"] = clean_aiom
        save_env_updates(base_updates)
        res["base_url_synced"] = True
        res["base_url_mismatch"] = False
        res["current_base_url"] = recommended_base_url
        res["BASE_URL"] = recommended_base_url
        res["message"] += f" Synced BASE_URL to {recommended_base_url}. Apply/restart the stack so AIOStreams picks up the updated public URL."

    def handle_api_cloudflare_push_dns(self):
        if not self.authorize():
            return
        try:
            sys.path.insert(0, str(WEB_ROOT))
            from tools.cloudflare_helper import (
                check_cloudflare_containers,
                fetch_cloudflare_tunnel_token,
                manage_local_tunnel,
                normalize_tunnel_token,
                parse_tunnel_token,
                push_cloudflare_dns,
                recommend_cloudflare_origin,
            )
            payload = self.read_json_body()
            sync_base_url = self._bool_field(payload, "sync_base_url", False)
            env_vars = read_saved_env()
            api_token = (self._str_field(payload, "api_token") or env_vars.get("CLOUDFLARE_API_TOKEN") or os.environ.get("CLOUDFLARE_API_TOKEN") or "").strip()
            if not api_token:
                self.json_response({"success": False, "error": "Cloudflare API Token is required. Generate one in Cloudflare Dashboard -> My Profile -> API Tokens."}, 400)
                return

            hostname = self._str_field(payload, "hostname")
            if not hostname:
                base_url = env_vars.get("BASE_URL") or os.environ.get("BASE_URL") or ""
                if base_url:
                    hostname = urllib.parse.urlsplit(base_url).netloc.split(":")[0]
            if not hostname:
                self.json_response({"success": False, "error": "Enter a hostname or set your external Base URL first."}, 400)
                return

            raw_service_url = self._str_field(payload, "service_url")
            service_url = _validate_origin_url(raw_service_url) if raw_service_url else None
            aiometadata_hostname = self._str_field(payload, "aiometadata_hostname") or None
            req_tunnel_token, meta, cname_target, account_id, tunnel_id = self._resolve_cloudflare_tunnel_params(
                payload, env_vars, parse_tunnel_token
            )
            zone_id = self._str_field(payload, "zone_id") or env_vars.get("CLOUDFLARE_ZONE_ID") or os.environ.get("CLOUDFLARE_ZONE_ID") or None
            if not cname_target:
                self.json_response({"success": False, "error": "CNAME target could not be resolved. Provide a Cloudflare Tunnel Token or CNAME target."}, 400)
                return

            containers = check_cloudflare_containers()
            if not service_url:
                service_url = recommend_cloudflare_origin(containers, env_vars=env_vars)["recommended_origin"]

            env_updates = {k: v for k, v in (
                ("CLOUDFLARE_API_TOKEN", api_token),
                ("CLOUDFLARE_ZONE_ID", zone_id),
                ("CLOUDFLARE_ORIGIN_URL", service_url),
            ) if v}
            if req_tunnel_token and meta.get("is_run_token"):
                env_updates["CLOUDFLARE_TUNNEL_TOKEN"] = normalize_tunnel_token(req_tunnel_token)
            elif account_id and tunnel_id and api_token and not meta.get("is_run_token"):
                try:
                    tok_res = fetch_cloudflare_tunnel_token(api_token, account_id, tunnel_id)
                    if tok_res.get("success") and tok_res.get("token"):
                        env_updates["CLOUDFLARE_TUNNEL_TOKEN"] = tok_res["token"]
                except Exception:
                    pass
            if env_updates:
                save_env_updates(env_updates)

            push_kwargs = {
                "api_token": api_token,
                "hostname": hostname,
                "cname_target": cname_target,
                "account_id": account_id,
                "tunnel_id": tunnel_id,
                "zone_id": zone_id,
                "service_url": service_url,
            }
            if aiometadata_hostname:
                push_kwargs["aiometadata_hostname"] = aiometadata_hostname
            res = push_cloudflare_dns(**push_kwargs)

            if res.get("success"):
                resolved_acc = res.get("account_id") or account_id
                resolved_tun = res.get("tunnel_id") or tunnel_id
                curr_env = read_saved_env()
                curr_token = curr_env.get("CLOUDFLARE_TUNNEL_TOKEN") or ""
                if curr_token and resolved_tun and parse_tunnel_token(curr_token).get("tunnel_id") != resolved_tun:
                    curr_token = ""
                if not curr_token and resolved_acc and resolved_tun and api_token:
                    try:
                        fetch_res = fetch_cloudflare_tunnel_token(api_token, resolved_acc, resolved_tun)
                        if fetch_res.get("success") and fetch_res.get("token"):
                            save_env_updates({"CLOUDFLARE_TUNNEL_TOKEN": fetch_res["token"]})
                            curr_token = fetch_res["token"]
                    except Exception:
                        pass

                has_external = bool(containers.get("has_external"))
                local_state = str((containers.get("local_tunnel") or {}).get("state") or "").lower()
                local_running = local_state in ("running", "restarting")
                if has_external and not local_running:
                    res["tunnel_started"] = False
                    res["external_connector_active"] = True
                    res["message"] += f" External Cloudflare connector detected — routing via {res.get('service_url') or service_url}."
                elif curr_token:
                    t_start = manage_local_tunnel("start", cwd=WEB_ROOT, token=curr_token)
                    if t_start.get("success"):
                        res["tunnel_started"] = True
                        res["message"] += " Local tunnel container started. Remote connectivity has not been verified."
                    else:
                        res["tunnel_started"] = False
                        res["tunnel_error"] = t_start.get("error")
                        res["message"] += f" Note: Local tunnel container could not start automatically ({t_start.get('error')})."
                else:
                    res["tunnel_started"] = False
                    res["message"] += " Note: Cloudflare DNS is active, but the local tunnel connector is not running. Paste your Cloudflare Tunnel Token (eyJh...) and click 'Start Local Tunnel' to route traffic and resolve 502 Bad Gateway."

                self._sync_base_url_after_dns_push(res, hostname, aiometadata_hostname, curr_env, sync_base_url)

            self.json_response(res, 200 if res.get("success") else 400)
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while pushing Cloudflare DNS."}, 500)

    def handle_api_reachability(self, query="", is_post=False):
        if not self.authorize():
            return
        try:
            sys.path.insert(0, str(WEB_ROOT))
            from tools.reachability import run_reachability_checks

            origin_url = None
            include_remote = True
            include_streaming = True
            if is_post:
                payload = self.read_json_body()
                raw_origin = self._str_field(payload, "origin_url") or self._str_field(payload, "service_url")
                if raw_origin:
                    origin_url = _validate_origin_url(raw_origin)
                include_remote = self._bool_field(payload, "include_remote", True)
                include_streaming = self._bool_field(payload, "include_streaming", True)
            elif query:
                params = urllib.parse.parse_qs(query)
                raw_origin = (params.get("origin_url") or params.get("service_url") or [""])[0].strip()
                if raw_origin:
                    origin_url = _validate_origin_url(raw_origin)
                if "include_remote" in params:
                    include_remote = params["include_remote"][0].strip().lower() not in ("false", "0", "no")
                if "include_streaming" in params:
                    include_streaming = params["include_streaming"][0].strip().lower() not in ("false", "0", "no")

            env_vars = read_saved_env()
            report = run_reachability_checks(
                env_vars=env_vars,
                origin_url=origin_url,
                portal_base_url=f"http://127.0.0.1:{PORT}",
                include_remote=include_remote,
                include_streaming=include_streaming,
            )
            self.json_response(report, 200)
        except ValueError as e:
            self.json_response({"success": False, "ok": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "ok": False, "error": "Internal server error occurred while running reachability checks."}, 500)

    def handle_api_cloudflare_tunnel_action(self):
        if not self.authorize():
            return
        try:
            sys.path.insert(0, str(WEB_ROOT))
            from tools.cloudflare_helper import manage_local_tunnel, fetch_cloudflare_tunnel_token, normalize_tunnel_token
            payload = self.read_json_body()
            action = str(payload.get("action", "status")).strip().lower()
            curr_token = None

            if action in ("start", "restart"):
                token_arg = normalize_tunnel_token(payload.get("token") or "")
                if token_arg:
                    save_env_updates({"CLOUDFLARE_TUNNEL_TOKEN": token_arg})
                    curr_token = token_arg
                else:
                    env_vars = read_saved_env()
                    curr_token = env_vars.get("CLOUDFLARE_TUNNEL_TOKEN") or ""
                    api_tok = env_vars.get("CLOUDFLARE_API_TOKEN") or ""
                    if not curr_token and api_tok:
                        acc_id = payload.get("account_id") or ""
                        tun_id = payload.get("tunnel_id") or ""
                        if acc_id and tun_id:
                            fres = fetch_cloudflare_tunnel_token(api_tok, acc_id, tun_id)
                            if fres.get("success") and fres.get("token"):
                                save_env_updates({"CLOUDFLARE_TUNNEL_TOKEN": fres["token"]})
                                curr_token = fres["token"]

            res = manage_local_tunnel(action, cwd=WEB_ROOT, token=curr_token)
            self.json_response(res, 200 if res.get("success") else 400)
        except ValueError as e:
            self.json_response({"success": False, "error": redact_log_text(str(e))}, 400)
        except Exception:
            self.json_response({"success": False, "error": "Internal server error occurred while managing Cloudflare tunnel."}, 500)

class ProxyOnlyPortalHandler(AppliancePortalHandler):
    """Dedicated proxy-only listener for separate-origin iframe isolation.

    Serves ONLY /healthz, /__aio_hud.js, and proxied service routes
    (/service-proxy/*, /jellyfin*, /stremio/*, /u/*, plus Referer-based
    subresource XHRs). Strictly rejects all portal UI and /api/* admin routes.
    """
    _proxy_only_listener = True

    def _serve_hud_bridge(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(_HUD_BRIDGE_JS)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(_HUD_BRIDGE_JS)

    def _dispatch_proxy_only(self):
        url_parts = urllib.parse.urlsplit(self.path)
        path = _normalize_request_path(url_parts.path)
        if path == "/healthz" and self.command == "GET":
            self.json_response({"status": "ok", "mode": "proxy-only"})
            return
        if path == "/__aio_hud.js" and self.command == "GET":
            self._serve_hud_bridge()
            return
        if self._is_proxy_path(path):
            if not self.authorize():
                return
            self.handle_proxy_route(path, url_parts.query)
            return
        if self.check_proxy_referer_fallback(path, url_parts.query):
            return
        self.send_error(404, "Not available on proxy-only listener")

    def do_GET(self):
        self._dispatch_proxy_only()

    def do_HEAD(self):
        self._dispatch_proxy_only()

    def do_POST(self):
        self._dispatch_proxy_only()

    def do_PUT(self):
        self._dispatch_proxy_only()

    def do_DELETE(self):
        self._dispatch_proxy_only()

    def do_PATCH(self):
        self._dispatch_proxy_only()

    def do_OPTIONS(self):
        self._dispatch_proxy_only()


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

def run():
    server_address = ("0.0.0.0", PORT)
    httpd = ThreadingHTTPServer(server_address, AppliancePortalHandler)
    if os.environ.get("AIO_STARTUP_ONLY") != "true":
        threading.Thread(target=backup_scheduler, name="backup-scheduler", daemon=True).start()
    print(f"[PORTAL] Serving AIOStreams Appliance Portal on 0.0.0.0:{PORT} from {WEB_ROOT}...", flush=True)
    servers = [httpd]
    proxy_httpd = None
    if PROXY_PORT:
        proxy_httpd = ThreadingHTTPServer(("0.0.0.0", PROXY_PORT), ProxyOnlyPortalHandler)
        servers.append(proxy_httpd)
        threading.Thread(target=proxy_httpd.serve_forever, daemon=True).start()
        print(f"[PORTAL] Serving proxy-only iframe origin on 0.0.0.0:{PROXY_PORT}...", flush=True)

    def shutdown_handler(signum, frame):
        print(f"[PORTAL] Caught signal {signum}, initiating graceful shutdown...", flush=True)
        for srv in servers:
            threading.Thread(target=srv.shutdown, daemon=True).start()

    try:
        import signal
        signal.signal(signal.SIGTERM, shutdown_handler)
        signal.signal(signal.SIGINT, shutdown_handler)
    except Exception:
        pass

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for srv in servers:
            srv.server_close()

if __name__ == "__main__":
    run()
