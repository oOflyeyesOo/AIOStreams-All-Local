#!/usr/bin/env python3
"""
AIOStreams All-Local Unified Stack Bootstrapper & Auto-Provisioner
Automates zero-touch configuration across all stack services upon launch:
1. Prowlarr: Registers FlareSolverr Cloudflare bypass and auto-seeds top public torrent trackers.
2. Usenet: Synchronizes native Usenet provider credentials with AIOStreams.
3. AIOStreams: Automatically compiles and registers our ready-to-stream 'All-Local Self-Hosted'
   template (Prowlarr, Knaben, Torrentio, AIOMetadata, BttrSubs,
   and the native Library) with Debrid & Usenet credentials, mapped to alias '/stremio/u/local/manifest.json'.
4. Diagnostic Verification: Tests manifest and stream resolution on the internal Stremio engine.
"""
import os
import sys
import time
import json
import hashlib
import base64
import builtins
import re
import urllib.request
import urllib.error
import urllib.parse
import http.cookiejar
import tempfile
import copy
import socket
import ipaddress
from pathlib import Path

# Source Compose mounts the checkout at /app and the entry script at /init.
# The packaged bootstrap places the shared module beside the entry script.
for parent in (*Path(__file__).resolve().parents, Path('/app')):
    if (parent / 'tools' / 'usenet_config.py').is_file():
        sys.path.insert(0, str(parent))
        break
from tools.usenet_config import EXTRA_SOURCES, newznab_indexers, newznab_endpoint, credential, extra_sources, server_priority
from tools.env_secrets import parse_env_line
try:
    from init.service_inventory import SERVICE_PORT_MAP
except ImportError:
    # Packaged bootstrap image flattens init/ beside this script (/init),
    # so there is no `init` package there; the module sits next to us.
    from service_inventory import SERVICE_PORT_MAP

def load_env_file():
    if os.environ.get("AIO_SKIP_ENV_FILE") == "true":
        return
    for candidate in [
        os.path.join(os.getcwd(), ".env"),
        "/app/.env",
        os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
    ]:
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        parsed = parse_env_line(line)
                        if parsed is None:
                            continue
                        k, v = parsed
                        if k not in os.environ or not os.environ[k]:
                            try:
                                os.environ[k] = v
                            except ValueError:
                                # A bad line (e.g. an embedded null byte)
                                # must not kill the rest of the file.
                                continue
            except Exception as e:
                # A bad first candidate (unreadable, failing mid-read) no
                # longer stops the search: try the next location instead.
                print(f"[Setup] Note: could not read {candidate} ({e}); trying the next .env location.", flush=True)
                continue
            break

if __name__ == "__main__":
    load_env_file()


_SECRET_KEY_PARTS = (
    "KEY",
    "PASSWORD",
    "TOKEN",
    "SECRET",
    "ENCRYPTED",
    "MANIFEST_URL",
    "USENET_PASS",
    "USENET_USER",
    "CREDENTIAL",
    "WEBHOOK",
    "APIKEY",
)


def _collect_secret_values():
    """Collect configured secret strings (including decoded _B64 values) for log redaction."""
    secrets = set()
    for name, value in os.environ.items():
        if not isinstance(value, str) or not value:
            continue
        upper_name = name.upper()
        if not any(part in upper_name for part in _SECRET_KEY_PARTS):
            continue
        if len(value) >= 4:
            secrets.add(value)
        if upper_name.endswith("_B64"):
            try:
                decoded = base64.b64decode(value, validate=True).decode("utf-8", errors="ignore")
            except (ValueError, TypeError):
                decoded = ""
            if len(decoded) >= 4:
                secrets.add(decoded)

    for usenet_key in ("USENET_PASS", "USENET_USER"):
        try:
            decoded = credential(os.environ, usenet_key)
        except (ValueError, TypeError):
            decoded = ""
        if isinstance(decoded, str) and len(decoded) >= 4:
            secrets.add(decoded)

    try:
        for field, secret_field in EXTRA_SOURCES.items():
            for row in extra_sources(os.environ, field):
                sec_val = row.get(secret_field, "")
                if isinstance(sec_val, str) and len(sec_val) >= 4:
                    secrets.add(sec_val)
    except (ValueError, TypeError):
        pass

    addon_pw = globals().get("ADDON_PASSWORD", "")
    if isinstance(addon_pw, str) and addon_pw != "admin" and len(addon_pw) >= 4:
        secrets.add(addon_pw)
    return secrets


def redact_secrets(message):
    """Mask configured secrets, decoded _B64 values, and URL-encoded forms from text."""
    text = str(message)
    for secret in sorted(_collect_secret_values(), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
        for encoded in (urllib.parse.quote(secret, safe=""), urllib.parse.quote_plus(secret)):
            if len(encoded) >= 4 and encoded != secret:
                text = text.replace(encoded, "[REDACTED]")
    text = re.sub(r"(/stremio/)[^/\s]+/[^/\s]+", r"\1[REDACTED]", text)
    text = re.sub(
        r"([?&](?:api[_-]?key|access[_-]?key|apikey|token|password|pass|pwd|secret|key|auth|webhook)=)[^&\s]+",
        r"\1[REDACTED]",
        text,
        flags=re.IGNORECASE,
    )
    return text


def print(*values, **kwargs):
    """Keep provider keys and install tokens out of bootstrap container logs."""
    message = redact_secrets(kwargs.pop("sep", " ").join(str(value) for value in values))
    # Encode safely when stdout uses a narrow codec (e.g. cp1252 on Windows).
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        message.encode(enc)
    except (UnicodeEncodeError, LookupError):
        message = message.encode(enc, errors="replace").decode(enc, errors="replace")
    builtins.print(message, **kwargs)

def update_env_file(key, value, candidates=None):
    str_value = "" if value is None else str(value)
    if any(ch in str_value for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"Unsafe control character in env value for {key}")
    value = str_value
    candidates = candidates or [
        "/app/.env",
        os.path.join(os.getcwd(), ".env"),
        os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".env")),
        "/data/.env"
    ]
    for index, target in enumerate(candidates):
        target = os.path.realpath(target)
        temporary = None
        try:
            target_dir = os.path.dirname(target)
            if target_dir and not os.path.isdir(target_dir):
                continue
            lines = []
            if os.path.isfile(target):
                with open(target, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
            updated = []
            found = False
            for line in lines:
                stripped = line.strip()
                if stripped.startswith(f"{key}=") or stripped.startswith(f"#{key}=") or stripped.startswith(f"# {key}="):
                    if not found:
                        updated.append(f"{key}={value}\n")
                        found = True
                else:
                    updated.append(line)
            if not found:
                updated.append(f"{key}={value}\n")
            descriptor, temporary = tempfile.mkstemp(prefix=".env-", dir=target_dir or ".")
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.writelines(updated)
            os.replace(temporary, target)
            temporary = None
            os.environ[key] = value
            print(f"[Setup] ✓ Persisted {key} to {target}", flush=True)
            return True
        except PermissionError as error:
            if index == 0:
                # The first candidate is the shared env file every other
                # service reads. Losing access to it must fail loudly
                # instead of silently persisting into a fallback
                # location that dies with this container, unseen by the
                # services that needed the value.
                message = f"could not persist {key} to the intended shared env file {target} ({type(error).__name__}, errno={error.errno}); refusing container-local fallback"
                print(f"[Setup] ERROR: {message}.", flush=True)
                raise PermissionError(message) from error
            continue
        except (OSError, UnicodeError):
            continue
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
    return False

def resolve_path(relative_path, default_path):
    for candidate in [
        default_path,
        os.path.join(os.getcwd(), relative_path),
        os.path.join("/app", relative_path),
        os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", relative_path))
    ]:
        if os.path.exists(candidate):
            return candidate
    return default_path

def is_dns_error(exc):
    """Check if exception is a DNS / getaddrinfo resolution failure."""
    if isinstance(exc, socket.gaierror):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, socket.gaierror):
        return True
    msg = str(reason if reason is not None else exc).lower()
    return any(ind in msg for ind in (
        "name has no usable address",
        "name or service not known",
        "getaddrinfo failed",
        "nodename nor servname provided",
        "errno -5",
        "errno -2",
        "errno 11001",
        "eai_noname",
        "eai_again",
        "eai_nodata",
        "eai_addrfamily",
        "gaierror",
    ))

def get_service_fallback_url(url):
    """
    If url targets a known container name, generate the mapped localhost fallback URL.
    E.g. http://pictorium:8080/... -> http://127.0.0.1:8090/...
         http://aiometadata:4005/... -> http://127.0.0.1:4005/...
    """
    if not url:
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return None
        if host in SERVICE_PORT_MAP:
            _, default_host_port, env_port_var = SERVICE_PORT_MAP[host]
            host_port = int(os.environ.get(env_port_var) or default_host_port)
            netloc = f"127.0.0.1:{host_port}"
            return urllib.parse.urlunsplit((parsed.scheme or "http", netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return None

PROWLARR_URL = (os.environ.get("PROWLARR_URL") or "http://prowlarr:9696").rstrip("/")
ZILEAN_URL = (os.environ.get("ZILEAN_URL") or "http://zilean:8181").rstrip("/")
PROWLARR_API_KEY = os.environ.get("PROWLARR_API_KEY", "")
FLARESOLVERR_URL = (os.environ.get("FLARESOLVERR_URL") or "http://flaresolverr:8191").rstrip("/")
AIOSTREAMS_URL = (os.environ.get("AIOSTREAMS_URL") or "http://aiostreams:3000").rstrip("/")
AIOMETADATA_URL = (os.environ.get("AIOMETADATA_URL") or "http://aiometadata:4005").rstrip("/")
PICTORIUM_URL = (os.environ.get("PICTORIUM_URL") or "http://pictorium:8080").rstrip("/")
BTTRSUBS_URL = (os.environ.get("BTTRSUBS_URL") or "http://bttrsubs:7000").rstrip("/")
BASE_URL = (os.environ.get("BASE_URL") or "http://localhost:3001").rstrip("/")

AIOMETADATA_HOST = os.environ.get("AIOMETADATA_HOST", "").rstrip("/")

def resolve_aiometadata_host_url(base_url, explicit_aiom_url=""):
    if explicit_aiom_url and explicit_aiom_url not in ("http://localhost:4005", "http://127.0.0.1:4005", "http://aiometadata:4005"):
        return explicit_aiom_url.rstrip("/")
    if not base_url:
        return "http://localhost:4005"
    try:
        parsed = urllib.parse.urlsplit(base_url)
        scheme = parsed.scheme or "http"
        host = parsed.hostname or ""
        if host and host not in ("localhost", "127.0.0.1"):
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
    except Exception:
        pass
    return "http://localhost:4005"

def ensure_aiometadata_host():
    """Derive AIOMETADATA_HOST from BASE_URL and persist it.

    Called from main() only. Importing this module must not write to
    .env or mutate the importer's environment: the portal imports it in
    a subprocess for profile export, and test files import it without
    running the bootstrap. Nothing in this module reads the
    AIOMETADATA_HOST global, so nothing is starved by deferring this.
    """
    global AIOMETADATA_HOST
    derived_aiom_url = resolve_aiometadata_host_url(BASE_URL, AIOMETADATA_HOST)
    if derived_aiom_url and derived_aiom_url != AIOMETADATA_HOST:
        AIOMETADATA_HOST = derived_aiom_url
        os.environ["AIOMETADATA_HOST"] = derived_aiom_url
        if os.environ.get("AIO_SKIP_ENV_FILE") != "true":
            if not update_env_file("AIOMETADATA_HOST", derived_aiom_url):
                print("[Setup] ERROR: could not persist AIOMETADATA_HOST to .env; the install may not remember the metadata host.", flush=True)

ADDON_PASSWORD = os.environ.get("ADDON_PASSWORD") or ""
SECRET_KEY = os.environ.get("SECRET_KEY", "")
PREMIUMIZE_API_KEY = os.environ.get("PREMIUMIZE_API_KEY", "")
REALDEBRID_API_KEY = os.environ.get("REALDEBRID_API_KEY", "")
ALLDEBRID_API_KEY = os.environ.get("ALLDEBRID_API_KEY", "")
TORBOX_API_KEY = os.environ.get("TORBOX_API_KEY", "")
DEBRIDLINK_API_KEY = os.environ.get("DEBRIDLINK_API_KEY", "")
EASYDEBRID_API_KEY = os.environ.get("EASYDEBRID_API_KEY", "")
OFFCLOUD_API_KEY = os.environ.get("OFFCLOUD_API_KEY", "")
SEEDR_API_KEY = os.environ.get("SEEDR_API_KEY", "")
EASYNEWS_USER = os.environ.get("EASYNEWS_USER", "")
EASYNEWS_PASSWORD = os.environ.get("EASYNEWS_PASSWORD", "")
USENET_ENABLED = os.environ.get("USENET_ENABLED", "false").lower() == "true"
USENET_HOST = os.environ.get("USENET_HOST", "")
USENET_PORT = os.environ.get("USENET_PORT", "563")
USENET_USER = os.environ.get("USENET_USER", "")
USENET_PASS = os.environ.get("USENET_PASS", "")
USENET_SSL = os.environ.get("USENET_SSL", "true")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
TVDB_API_KEY = os.environ.get("TVDB_API_KEY", "")
MDBLIST_API_KEY = os.environ.get("MDBLIST_API_KEY", "")
RPDB_API_KEY = os.environ.get("RPDB_API_KEY", "")
FANART_API_KEY = os.environ.get("FANART_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SIMKL_CLIENT_ID = os.environ.get("SIMKL_CLIENT_ID", "")
ANILIST_TOKEN = os.environ.get("ANILIST_TOKEN", "")

DATA_AIOSTREAMS = resolve_path("data/aiostreams", "/data/aiostreams")
DATA_ROOT = resolve_path("data", "/data")
TEMPLATE_PATH = resolve_path("templates/builtin/all-local-selfhosted.json", "/templates/builtin/all-local-selfhosted.json")
AIOMETADATA_CONFIG_PATH = resolve_path("templates/aiometadata-configs/tamtaro-aiometadata-with-anime.json", "/templates/aiometadata-configs/tamtaro-aiometadata-with-anime.json")

def resolve_aiometadata_template_path(template_name=""):
    selected = (template_name or os.environ.get("AIOMETADATA_TEMPLATE") or "tamtaro-aiometadata-with-anime.json").strip()
    if selected in ("with-anime", "anime", "tamtaro-with-anime"):
        selected = "tamtaro-aiometadata-with-anime.json"
    elif selected in ("without-anime", "standard", "non-anime", "tamtaro-without-anime"):
        selected = "tamtaro-aiometadata-without-anime.json"
    elif selected in ("grabberhawk", "grabberhawk-config"):
        selected = "grabberhawk-aiometadata-config.json"
    elif selected in ("usenet", "usenet-only", "tamtaro-usenet-only", "usenet-only.json"):
        selected = "tamtaro-aiometadata-with-anime.json"

    base_dir = Path(resolve_path("templates/aiometadata-configs", "/templates/aiometadata-configs")).resolve()
    if selected and "\x00" not in selected:
        try:
            candidate = (base_dir / selected).resolve()
            if candidate != base_dir and candidate.is_relative_to(base_dir) and candidate.is_file():
                return str(candidate)
        except (OSError, ValueError):
            pass
    return AIOMETADATA_CONFIG_PATH

TARGET_INDEXERS = [
    "bitsearch",
    "solidtorrents",
    "1337x",
    "yts",
    "eztv",
    "thepiratebay",
    "torrentgalaxy",
    "limetorrents",
    "magnetdl",
    "nyaasi",
    "tokyotosho"
]

# Bootstrap runs against a hard acceptance deadline (600s in the release
# bundle workflow). Prowlarr provisioning used a 180s per-call timeout for
# up to ~20 sequential indexers, so two slow public trackers could burn the
# entire budget and fail an otherwise healthy first boot. Bound the section
# instead: short per-call timeouts plus an overall budget after which the
# remaining optional indexers are skipped (fail-soft) and bootstrap moves on.
PROWLARR_INDEXER_TIMEOUT_SECONDS = 30
PROWLARR_PROVISION_BUDGET_SECONDS = 240
PROWLARR_TUNE_BUDGET_SECONDS = 120


def _bounded_timeout(deadline, cap):
    """Seconds left until ``deadline`` clamped to ``cap`` (0 when exhausted)."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return 0.0
    return max(1.0, min(float(cap), remaining))

try:
    SCRAPER_TIMEOUT_MS = int(os.environ.get("SCRAPER_TIMEOUT_MS") or "3000")
except (TypeError, ValueError):
    SCRAPER_TIMEOUT_MS = 3000

_CROSS_ORIGIN_SENSITIVE_HEADERS = frozenset({"authorization", "x-api-key", "x-admin-key", "cookie"})


def _origin_key(url):
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    default_port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    try:
        port = parsed.port if parsed.port is not None else default_port
    except ValueError:
        port = default_port
    return (scheme, host, port)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _fallback_url_for_error(url, exc, allow_fallback):
    """Return a localhost fallback URL when a container-hostname request fails on DNS/connect."""
    if not allow_fallback:
        return None
    reason = getattr(exc, "reason", None)
    is_conn_err = isinstance(reason, (ConnectionRefusedError, OSError)) or isinstance(exc, (ConnectionRefusedError, OSError))
    if not (is_dns_error(exc) or is_conn_err):
        return None
    fallback_url = get_service_fallback_url(url)
    return fallback_url if (fallback_url and fallback_url != url) else None


def _follow_redirect(url, exc, method, data, headers, timeout, max_redirects, allow_fallback):
    """Follow an HTTP 3xx redirect while stripping sensitive headers on cross-origin hops."""
    redirect_url = urllib.parse.urljoin(url, exc.headers.get("Location"))
    try:
        exc.close()
    except Exception:
        pass
    if urllib.parse.urlsplit(redirect_url).scheme.lower() not in ("http", "https"):
        return {"error": exc.code, "message": "Blocked redirect to unsupported scheme"}
    next_headers = dict(headers) if headers else None
    if _origin_key(url) != _origin_key(redirect_url):
        if data is not None or (method or "GET").upper() not in ("GET", "HEAD"):
            return {
                "error": exc.code,
                "message": "Blocked cross-origin redirect for non-GET/HEAD or request with body",
            }
        if next_headers:
            next_headers = {
                k: v for k, v in next_headers.items()
                if k.lower() not in _CROSS_ORIGIN_SENSITIVE_HEADERS
            }
    next_method = "GET" if exc.code == 303 else method
    next_data = None if exc.code == 303 else data
    return make_request(
        redirect_url,
        method=next_method,
        data=next_data,
        headers=next_headers,
        timeout=timeout,
        max_redirects=max_redirects - 1,
        allow_fallback=allow_fallback,
    )


def make_request(url, method="GET", data=None, headers=None, timeout=12, max_redirects=5, allow_fallback=True):
    """make_request with bounded backoff on HTTP 429.

    AIOStreams rate-limits bursts of /api/v1/user calls (observed
    during password rotation: unlock + repair + fetch exceed the
    burst budget), so a brief retry is the difference between a
    clean rotation and a wedged profile.
    """
    response = None
    for attempt in range(4):
        response = _make_request_once(url, method=method, data=data, headers=headers,
                                      timeout=timeout, max_redirects=max_redirects,
                                      allow_fallback=allow_fallback)
        if not (isinstance(response, dict) and response.get("error") == 429) or attempt == 3:
            return response
        time.sleep(2 * (2 ** attempt))
    return response


def _make_request_once(url, method="GET", data=None, headers=None, timeout=12, max_redirects=5, allow_fallback=True):
    default_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    if headers:
        default_headers.update(headers)
    try:
        body = json.dumps(data).encode("utf-8") if (data is not None and not isinstance(data, (bytes, bytearray))) else data
        req = urllib.request.Request(url, data=body, headers=default_headers, method=method)
    except Exception as e:
        return {"error": -1, "message": f"Invalid request configuration: {e}"}

    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="ignore")
            if content.strip().startswith(("{", "[")):
                try:
                    return json.loads(content)
                except Exception:
                    return {"status": resp.status, "text": content}
            return {"status": resp.status, "text": content}
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location") and max_redirects > 0:
            return _follow_redirect(url, e, method, data, headers, timeout, max_redirects, allow_fallback)
        try:
            err_msg = e.read().decode("utf-8", errors="ignore")
        except Exception:
            err_msg = str(e)
        return {"error": e.code, "message": err_msg}
    except (TimeoutError, socket.timeout) as e:
        return {"error": -1, "message": f"Request timed out after {timeout}s: {e}"}
    except Exception as e:
        fallback_url = _fallback_url_for_error(url, e, allow_fallback)
        if fallback_url:
            try:
                return make_request(fallback_url, method=method, data=data, headers=headers, timeout=timeout, max_redirects=max_redirects, allow_fallback=False)
            except Exception:
                pass
        if isinstance(e, urllib.error.URLError):
            reason = getattr(e, "reason", e)
            return {"error": -1, "message": f"Connection failed ({reason})"}
        return {"error": -1, "message": str(e)}


def is_url_reachable(url, timeout=2.0, allow_fallback=True):
    if not url or not isinstance(url, str):
        return False
    target = url.strip()
    try:
        parsed = urllib.parse.urlsplit(target)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        req = urllib.request.Request(target, headers={"User-Agent": "AIOStreams-Probe/1.0", "Accept": "*/*"})
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            return resp.status in (200, 301, 302)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302):
            return True
        fallback_url = _fallback_url_for_error(url, e, allow_fallback)
        if fallback_url:
            return is_url_reachable(fallback_url, timeout=timeout, allow_fallback=False)
        return False
    except Exception as e:
        fallback_url = _fallback_url_for_error(url, e, allow_fallback)
        if fallback_url:
            return is_url_reachable(fallback_url, timeout=timeout, allow_fallback=False)
        return False


def _poll_until(
    start_msg,
    max_attempts,
    interval,
    probe_fn,
    *,
    early_abort_at=None,
    early_abort_url=None,
    unreachable_msg=None,
    timeout_msg=None,
):
    """Poll probe_fn(attempt) up to max_attempts times with optional early-abort reachability check."""
    print(start_msg, flush=True)
    for attempt in range(1, max_attempts + 1):
        if probe_fn(attempt):
            return True
        if early_abort_at is not None and attempt >= early_abort_at and early_abort_url:
            if not is_url_reachable(early_abort_url, timeout=1.0):
                if unreachable_msg:
                    print(unreachable_msg, flush=True)
                return False
        time.sleep(interval)
    if timeout_msg:
        print(timeout_msg, flush=True)
    return False

DEFAULT_JIKAN_URL = "https://api.tenrai.org/v4"
LOCAL_JIKAN_URL = "http://yomi:8080/v4"
LOCAL_YOMI_HEALTH_URL = "http://yomi:8080/health"

def resolve_jikan_api_base(configured_url="", probe_services=True):
    explicit = (configured_url or os.environ.get("JIKAN_API_BASE") or "").strip().rstrip("/")
    # An explicitly configured custom URL always wins. A persisted local
    # URL is provisional, though: when Yomi is disabled/unreachable, fall
    # back to the cloud endpoint instead of keeping the stale local base.
    if explicit and explicit not in (DEFAULT_JIKAN_URL, LOCAL_JIKAN_URL):
        return explicit
    if probe_services:
        attempts = 5 if (os.environ.get("AIO_ANIME_REPLICAS", "0").strip() not in ("", "0", "false", "no") or explicit == LOCAL_JIKAN_URL) else 1
        for attempt in range(attempts):
            if is_url_reachable(LOCAL_YOMI_HEALTH_URL, timeout=1.0):  # /health only: never /v4 routes that scrape upstream MAL
                return LOCAL_JIKAN_URL
            if attempt + 1 < attempts:
                time.sleep(2.0)
        if explicit == LOCAL_JIKAN_URL:
            return DEFAULT_JIKAN_URL
    return explicit or DEFAULT_JIKAN_URL

JIKAN_API_BASE = os.environ.get("JIKAN_API_BASE") or DEFAULT_JIKAN_URL

# ==============================================================================
# 1. PROWLARR PROVISIONING
# ==============================================================================
def wait_for_prowlarr(max_attempts=20, interval=2):
    global PROWLARR_URL
    headers = {"X-Api-Key": PROWLARR_API_KEY}

    def _probe(attempt):
        global PROWLARR_URL
        res = make_request(f"{PROWLARR_URL}/api/v1/system/status", headers=headers, timeout=2)
        if isinstance(res, dict) and "version" in res:
            print(f"[Prowlarr Setup] ✓ Prowlarr v{res.get('version')} is online! (attempt {attempt})", flush=True)
            return True
        if not PROWLARR_URL.endswith("/service-proxy/prowlarr"):
            probe_url = f"{PROWLARR_URL}/service-proxy/prowlarr"
            probe_res = make_request(f"{probe_url}/api/v1/system/status", headers=headers, timeout=2)
            if isinstance(probe_res, dict) and "version" in probe_res:
                print(f"[Prowlarr Setup] ✓ Prowlarr v{probe_res.get('version')} is online with urlBase at {probe_url}! (attempt {attempt})", flush=True)
                PROWLARR_URL = probe_url
                return True
        return False

    return _poll_until(
        f"[Prowlarr Setup] Waiting for Prowlarr at {PROWLARR_URL}...",
        max_attempts,
        interval,
        _probe,
        early_abort_at=8,
        early_abort_url=PROWLARR_URL,
        unreachable_msg="[Prowlarr Setup] ℹ️ Prowlarr is unreachable. Check its container, selected Compose profile, and Docker network. Indexer setup was not completed.",
        timeout_msg="[Prowlarr Setup] ⚠️ Timed out waiting for Prowlarr. Continuing...",
    )

def setup_prowlarr_auth():
    headers = {"X-Api-Key": PROWLARR_API_KEY}
    try:
        host_cfg = make_request(f"{PROWLARR_URL}/api/v1/config/host", headers=headers)
        if isinstance(host_cfg, dict) and "id" in host_cfg:
            curr_auth = str(host_cfg.get("authenticationMethod", "")).lower()
            if curr_auth != "external":
                host_cfg["authenticationMethod"] = "external"
                host_cfg["authenticationRequired"] = "disabledForLocalAddresses"
                res = make_request(f"{PROWLARR_URL}/api/v1/config/host/{host_cfg['id']}", method="PUT", data=host_cfg, headers=headers)
                if isinstance(res, dict) and res.get("authenticationMethod") == "external":
                    print("[Prowlarr Setup] ✓ Prowlarr authentication method updated to 'external'.", flush=True)
                else:
                    print(f"[Prowlarr Setup] WARNING: Prowlarr authentication method was not updated to 'external' (response: {res}); check the Prowlarr API key and host config.", flush=True)
            else:
                print("[Prowlarr Setup] ✓ Prowlarr authentication method is already external.", flush=True)
    except Exception as e:
        print(f"[Prowlarr Setup] Note on auth bypass check: {e}", flush=True)

def _ensure_prowlarr_tag(label, headers):
    """Return the Prowlarr tag id for label, creating it when missing.

    Returns None when the tag list cannot be read or creation fails, so
    callers can skip tag work without disturbing existing assignments.
    """
    tags = make_request(f"{PROWLARR_URL}/api/v1/tag", headers=headers)
    if not isinstance(tags, list):
        return None
    tag = next((t for t in tags if isinstance(t, dict) and t.get('label') == label), None)
    if tag is None:
        tag = make_request(f"{PROWLARR_URL}/api/v1/tag", method='POST', data={'label': label}, headers=headers)
    if not isinstance(tag, dict) or not isinstance(tag.get('id'), int) or tag['id'] <= 0:
        return None
    return tag['id']


def setup_prowlarr_flaresolverr():
    """Bypassarr (FlareSolverr-compatible API) uses Prowlarr's FlareSolverr implementation and matching routing tags."""
    headers = {"X-Api-Key": PROWLARR_API_KEY}
    proxies = make_request(f"{PROWLARR_URL}/api/v1/indexerproxy", headers=headers)
    if not isinstance(proxies, list):
        print("[Prowlarr Setup] Could not read proxy configuration; leaving it unchanged.", flush=True)
        return None
    compatible = [p for p in proxies if isinstance(p, dict) and p.get('implementation', '').lower() == 'flaresolverr']
    managed_names = ('FlareSolverr Local', 'Solverr Local', 'Reclassified Local', 'Bypassarr Local')
    managed = next((p for p in compatible if p.get('name') in managed_names
                    and any(f.get('name') == 'host' and str(f.get('value', '')).rstrip('/') == FLARESOLVERR_URL
                            for f in p.get('fields', []) if isinstance(f, dict))), None)
    if compatible and managed is None:
        print("[Prowlarr Setup] Custom challenge proxy preserved; configure its indexer tags in Prowlarr.", flush=True)
        return None
    tags = make_request(f"{PROWLARR_URL}/api/v1/tag", headers=headers)
    if not isinstance(tags, list):
        return None
    tag = next((t for t in tags if isinstance(t, dict) and t.get('label') == 'aio-bypassarr'), None)
    if tag is None:
        tag = make_request(f"{PROWLARR_URL}/api/v1/tag", method='POST', data={'label': 'aio-bypassarr'}, headers=headers)
    if not isinstance(tag, dict) or not isinstance(tag.get('id'), int) or tag['id'] <= 0:
        return None
    tag_id = tag['id']
    if managed:
        payload = dict(managed)
        payload['tags'] = list(managed.get('tags') or [])
        payload['fields'] = [dict(f) if isinstance(f, dict) else f for f in (managed.get('fields') or [])]
    else:
        payload = {
            'name': 'Bypassarr Local', 'implementation': 'FlareSolverr',
            'configContract': 'FlareSolverrSettings', 'enable': True,
            'fields': [{'name': 'host', 'value': FLARESOLVERR_URL}, {'name': 'requestTimeout', 'value': 120}],
        }
    # Preserve existing timeout, enabled state and unrelated tags/settings.
    # Stack-managed proxies (former Solverr/Reclassified names, now Bypassarr Local)
    # get a 120s floor: real Cloudflare solves routinely exceed the old 60s default.
    # FlareSolverr Local remains managed/recognized but keeps its existing timeout.
    if managed and managed.get('name') in ('Solverr Local', 'Reclassified Local', 'Bypassarr Local'):
        for f in payload.get('fields') or []:
            if isinstance(f, dict) and f.get('name') == 'requestTimeout':
                try:
                    if int(f.get('value') or 0) < 120:
                        f['value'] = 120
                except (TypeError, ValueError):
                    f['value'] = 120
    payload['name'] = 'Bypassarr Local'
    payload['tags'] = list(dict.fromkeys([*(payload.get('tags') or []), tag_id]))
    # Prowlarr's indexerproxy objects carry no 'enable' field in API
    # responses (verified on 3.1.0.5799): an existing managed proxy is
    # enabled by virtue of existing, unless a payload explicitly disables it.
    if managed and payload == managed:
        return None if managed.get('enable') is False else tag_id
    suffix = f"/{managed['id']}" if managed else ''
    response = make_request(f"{PROWLARR_URL}/api/v1/indexerproxy{suffix}",
                            method='PUT' if managed else 'POST', data=payload, headers=headers)
    if isinstance(response, dict) and response.get('id') and payload.get('enable') is not False:
        print("[Prowlarr Setup] Bypassarr proxy routing is configured.", flush=True)
        return tag_id
    print("[Prowlarr Setup] Bypassarr routing was not enabled; check the proxy in Prowlarr.", flush=True)
    return None

_ANIME_INDEXER_TARGETS = (
    "subsplease",
    "animetosho-xyz",
    "anibt",
    "mikan",
    "nekobt",
    "dmhy",
    "shana-project",
    "anirena",
    "bakabt",
)

_INDEXER_ALIASES = {
    "animetosho": "animetosho-xyz",
    "anime tosho": "animetosho-xyz",
    "animetosho-xyz": "animetosho-xyz",
    "tokyotoshokan": "tokyotosho",
    "tokyo toshokan": "tokyotosho",
    "thepiratebay": "thepiratebay",
    "the pirate bay": "thepiratebay",
    "tpb": "thepiratebay",
    "nyaa": "nyaasi",
    "nyaa.si": "nyaasi",
    "subsplease": "subsplease",
    "subs please": "subsplease",
    "anibt": "anibt",
    "ani bt": "anibt",
    "mikan": "mikan",
    "mikanani": "mikan",
    "nekobt": "nekobt",
    "neko bt": "nekobt",
    "dmhy": "dmhy",
    "shana-project": "shana-project",
    "shana project": "shana-project",
    "anirena": "anirena",
    "ani rena": "anirena",
    "bakabt": "bakabt",
    "baka bt": "bakabt",
}


def _collect_existing_indexer_definitions(existing_indexers):
    definitions = set()
    if not isinstance(existing_indexers, list):
        return definitions
    for idx in existing_indexers:
        if not isinstance(idx, dict):
            continue
        for key in ("definitionName", "name"):
            val = str(idx.get(key) or "").lower()
            if val:
                definitions.add(val)
    return definitions


def _build_target_indexer_list():
    extra_raw = os.environ.get("PROWLARR_EXTRA_INDEXERS", "")
    extras = [x.strip() for x in extra_raw.split(",") if x.strip()]
    target_list = list(TARGET_INDEXERS)
    seen_lower = {t.lower() for t in target_list}
    for candidate in (*extras, *_ANIME_INDEXER_TARGETS):
        lowered = candidate.lower()
        if lowered not in seen_lower:
            seen_lower.add(lowered)
            target_list.append(candidate)
    return target_list


def _tag_existing_prowlarr_indexer(existing_indexers, target_lower, target_lookup, proxy_tag, headers, deadline=None):
    if not proxy_tag or not isinstance(existing_indexers, list):
        return
    for existing in existing_indexers:
        if not isinstance(existing, dict) or not existing.get("id"):
            continue
        names = {str(existing.get(k, "")).lower() for k in ("definitionName", "name")}
        matched = any(target_lower in n or target_lookup in n for n in names if n)
        if not matched or proxy_tag in (existing.get("tags") or []):
            continue
        # Keep disabled indexers disabled and preserve custom settings.
        updated = dict(existing, tags=[*(existing.get("tags") or []), proxy_tag])
        call_timeout = (_bounded_timeout(deadline, PROWLARR_INDEXER_TIMEOUT_SECONDS) if deadline is not None
                        else PROWLARR_INDEXER_TIMEOUT_SECONDS)
        if call_timeout <= 0:
            print("[Prowlarr Setup] WARNING: indexer provisioning budget exhausted; skipping remaining indexer tags.", flush=True)
            return
        put_res = make_request(f"{PROWLARR_URL}/api/v1/indexer/{existing['id']}", method="PUT", data=updated, headers=headers, timeout=call_timeout)
        if not isinstance(put_res, dict) or put_res.get("error") or "id" not in put_res:
            label = existing.get("name") or existing.get("definitionName")
            print(f"[Prowlarr Setup] WARNING: could not tag indexer '{label}' (id {existing['id']}) for Bypassarr routing: {put_res}", flush=True)


def _find_matching_indexer_schema(schemas, target_lower, target_lookup):
    candidates = {target_lower, target_lookup}
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        s_def = schema.get("definitionName", "").lower()
        s_name = schema.get("name", "").lower()
        if s_def in candidates or s_name in candidates:
            return schema
    return None


def _provision_public_indexer(matched_schema, target, proxy_tag, headers, timeout=PROWLARR_INDEXER_TIMEOUT_SECONDS):
    missing_credentials = [
        str(field.get("name") or "").lower()
        for field in matched_schema.get("fields", [])
        if isinstance(field, dict)
        and str(field.get("name") or "").lower() in ("username", "password")
        and not str(field.get("value") or "").strip()
    ]
    if missing_credentials:
        print(
            f"[Prowlarr Setup] Skipping {matched_schema.get('name', target)}: "
            "username/password fields are blank; configure them manually in Prowlarr if needed.",
            flush=True,
        )
        return False
    indexer_payload = dict(matched_schema)
    indexer_payload["enable"] = True
    indexer_payload["priority"] = 25
    indexer_payload["appProfileId"] = 1
    if proxy_tag:
        indexer_payload["tags"] = list(dict.fromkeys([*(indexer_payload.get("tags") or []), proxy_tag]))

    res = make_request(f"{PROWLARR_URL}/api/v1/indexer", method="POST", data=indexer_payload, headers=headers, timeout=timeout)
    if isinstance(res, dict) and "id" in res:
        print(f"[Prowlarr Setup] ✓ Successfully provisioned public indexer: {matched_schema.get('name')}", flush=True)
        return True
    print(f"[Prowlarr Setup] WARNING: could not provision indexer '{matched_schema.get('name')}': {res}", flush=True)
    return False


def _provision_zilean_torznab(schemas, headers, timeout=12):
    torznab_schema = next((s for s in schemas if isinstance(s, dict) and s.get("implementation") == "Torznab"), None)
    if not torznab_schema:
        return False
    z_payload = dict(torznab_schema)
    z_payload["name"] = "Zilean DMM (Local)"
    # AIOStreams queries Zilean directly; keep disabled in Prowlarr to avoid duplicate scraping
    z_payload["enable"] = False
    z_payload["priority"] = 1
    z_payload["appProfileId"] = 1
    field_values = {
        "baseUrl": f"{ZILEAN_URL}/torznab",
        "apiPath": "/api",
        "apiKey": PROWLARR_API_KEY,
    }
    for f in z_payload.get("fields", []):
        if isinstance(f, dict) and f.get("name") in field_values:
            f["value"] = field_values[f["name"]]
    res = make_request(f"{PROWLARR_URL}/api/v1/indexer", method="POST", data=z_payload, headers=headers, timeout=timeout)
    if isinstance(res, dict) and "id" in res:
        print("[Prowlarr Setup] ✓ Successfully provisioned Zilean DMM local Torznab indexer.", flush=True)
        return True
    print(f"[Prowlarr Setup] WARNING: could not provision Zilean DMM local Torznab indexer: {res}", flush=True)
    return False


def setup_prowlarr_indexers(proxy_tag=None):
    headers = {"X-Api-Key": PROWLARR_API_KEY}
    deadline = time.monotonic() + PROWLARR_PROVISION_BUDGET_SECONDS
    existing_indexers = make_request(f"{PROWLARR_URL}/api/v1/indexer", headers=headers, timeout=_bounded_timeout(deadline, 12) or 1)
    existing_definitions = _collect_existing_indexer_definitions(existing_indexers)

    print(f"[Prowlarr Setup] Currently active indexers in Prowlarr: {len(existing_indexers) if isinstance(existing_indexers, list) else 0}", flush=True)
    schema_timeout = _bounded_timeout(deadline, 30)
    if schema_timeout <= 0:
        print("[Prowlarr Setup] WARNING: indexer provisioning budget exhausted before schema fetch; skipping indexing provisioning.", flush=True)
        return
    schemas = make_request(f"{PROWLARR_URL}/api/v1/indexer/schema", headers=headers, timeout=schema_timeout)
    if not isinstance(schemas, list):
        print(f"[Prowlarr Setup] Could not retrieve indexer schemas: {schemas}", flush=True)
        return

    added_count = 0
    for target in _build_target_indexer_list():
        call_timeout = _bounded_timeout(deadline, PROWLARR_INDEXER_TIMEOUT_SECONDS)
        if call_timeout <= 0:
            print("[Prowlarr Setup] WARNING: indexer provisioning budget exhausted; skipping remaining optional indexers.", flush=True)
            break
        target_lower = target.lower().strip()
        target_lookup = _INDEXER_ALIASES.get(target_lower, target_lower)
        if any(target_lower in d or target_lookup in d for d in existing_definitions):
            _tag_existing_prowlarr_indexer(existing_indexers, target_lower, target_lookup, proxy_tag, headers, deadline=deadline)
            continue
        matched_schema = _find_matching_indexer_schema(schemas, target_lower, target_lookup)
        if matched_schema and _provision_public_indexer(matched_schema, target, proxy_tag, headers, timeout=call_timeout):
            added_count += 1

    # Ensure Zilean local DMM Torznab indexer is provisioned for instant debrid cache hits
    if not any("zilean" in d for d in existing_definitions):
        zilean_timeout = _bounded_timeout(deadline, 12)
        if zilean_timeout <= 0:
            print("[Prowlarr Setup] WARNING: indexer provisioning budget exhausted; skipping Zilean Torznab provisioning.", flush=True)
        elif _provision_zilean_torznab(schemas, headers, timeout=zilean_timeout):
            added_count += 1

    print(f"[Prowlarr Setup] Prowlarr indexer provisioning complete. Added {added_count} new indexers.", flush=True)

# ==============================================================================
def tune_prowlarr_indexers():
    """Tuning priorities for high-speed local and public indexers, auto-disabling broken trackers.

    Also assigns the Roadie tier tags: enabled torrent indexers at
    priority <= 15 carry aio-main, slower ones aio-fallback, so
    AIOStreams can query the long tail only below a cached-result
    threshold (see build_default_config groups). Existing tags
    (aio-bypassarr, user tags) are always preserved.
    """
    headers = {"X-Api-Key": PROWLARR_API_KEY}
    deadline = time.monotonic() + PROWLARR_TUNE_BUDGET_SECONDS
    active_indexers = make_request(f"{PROWLARR_URL}/api/v1/indexer", headers=headers, timeout=_bounded_timeout(deadline, 12) or 1)
    if not isinstance(active_indexers, list):
        return
    main_tag_id = _ensure_prowlarr_tag('aio-main', headers)
    fallback_tag_id = _ensure_prowlarr_tag('aio-fallback', headers) if main_tag_id else None
    # Gate on BOTH ids: with only one tier tag known, stripping it below
    # would delete existing assignments we cannot re-add this run.
    tier_tag_ids = {main_tag_id, fallback_tag_id} if (main_tag_id and fallback_tag_id) else set()
    tags_changed = False
    disabled_names = ["acg.rip", "zilean"]
    priority_map = {
        "zilean": 1,
        "animetosho": 5,
        "animetosho-xyz": 5,
        "althub": 5,
        "the pirate bay": 10,
        "thepiratebay": 10,
        "nyaa": 10,
        "nyaasi": 10,
        "yts": 10,
        "1337x": 10,
        "eztv": 15,
        "torrentgalaxy": 15,
        "tokyo toshokan": 15,
        "tokyotosho": 15,
        "subsplease": 15,
        "mikan": 15,
        "shana project": 15,
        "shana-project": 15,
        "limetorrents": 20,
        "nekobt": 20,
        "anibt": 20,
        "dmhy": 20,
        "anirena": 20,
        "bakabt": 20,
        "torrentdownload": 30,
    }
    for idx in active_indexers:
        call_timeout = _bounded_timeout(deadline, PROWLARR_INDEXER_TIMEOUT_SECONDS)
        if call_timeout <= 0:
            print("[Prowlarr Setup] WARNING: indexer tuning budget exhausted; skipping remaining indexer tuning.", flush=True)
            break
        if not isinstance(idx, dict):
            continue
        name_lower = idx.get("name", "").lower()
        # Some indexers display a spaced name ("Anime Tosho") while the
        # priority map keys on the definition slug ("animetosho-xyz");
        # match against both so nobody falls through to the default.
        combined_lower = f"{name_lower} {idx.get('definitionName', '').lower()}"
        impl_lower = idx.get("implementation", "").lower()
        payload = dict(idx)
        updated = False
        idx_tags_changed = False
        # Keep Prowlarr 100% dedicated to torrents: disable local scrapers and Newznab Usenet indexers
        if any(d in combined_lower for d in disabled_names) or impl_lower == "newznab" or "aio local usenet" in combined_lower or "althub" in combined_lower:
            if payload.get("enable"):
                payload["enable"] = False
                updated = True
        elif not payload.get("enable") and any(essential in combined_lower for essential in ["limetorrents", "tokyo tosho", "nyaa", "1337x", "pirate bay", "yts", "eztv", "animetosho", "subsplease", "anibt", "mikan", "anirena", "bakabt"]):
            payload["enable"] = True
            updated = True
        new_pri = 25
        for k, p in priority_map.items():
            if k in combined_lower:
                new_pri = p
                break
        if payload.get("priority") != new_pri:
            payload["priority"] = new_pri
            updated = True
        if tier_tag_ids:
            preserved_tags = [t for t in (payload.get("tags") or []) if t not in tier_tag_ids]
            is_active_torrent = bool(payload.get("enable")) and impl_lower != "newznab" \
                and not any(d in combined_lower for d in disabled_names) \
                and "aio local usenet" not in combined_lower and "althub" not in combined_lower
            if is_active_torrent and main_tag_id and fallback_tag_id:
                chosen_tag = main_tag_id if new_pri <= 15 else fallback_tag_id
                new_tags = list(dict.fromkeys([*preserved_tags, chosen_tag]))
            else:
                new_tags = preserved_tags
            if (payload.get("tags") or []) != new_tags:
                payload["tags"] = new_tags
                updated = True
                idx_tags_changed = True
        if updated and "id" in payload:
            try:
                res = make_request(f"{PROWLARR_URL}/api/v1/indexer/{payload['id']}", method="PUT", data=payload, headers=headers, timeout=call_timeout)
                if isinstance(res, dict) and res.get("error"):
                    print(f"[Prowlarr Setup] WARNING: could not tune indexer '{payload.get('name')}' (id {payload['id']}): {res}", flush=True)
                else:
                    idx.update(payload)
                    if idx_tags_changed:
                        tags_changed = True
            except Exception as e:
                print(f"[Prowlarr Setup] WARNING: could not tune indexer '{payload.get('name')}' (id {payload['id']}): {e}", flush=True)
    if tags_changed:
        # AIOStreams caches Prowlarr's indexer list (tags included) at
        # startup; the controller watches this marker and restarts
        # AIOStreams in the same apply when tier assignments moved.
        assignments = sorted(
            (str(idx.get("id")), [t if isinstance(t, int) else str(t) for t in (idx.get("tags") or [])])
            for idx in active_indexers if isinstance(idx, dict) and "id" in idx
        )
        digest = hashlib.sha256(json.dumps(assignments).encode()).hexdigest()[:32]
        if update_env_file("PROWLARR_TIER_TAGS_STATE", digest):
            print(f"[Prowlarr Setup] ✓ Indexer tier tags updated (aio-main/aio-fallback); AIOStreams will restart to pick them up.", flush=True)
        else:
            print("[Prowlarr Setup] WARNING: could not persist PROWLARR_TIER_TAGS_STATE; AIOStreams may not restart automatically to pick up tier tag changes.", flush=True)

def _indexer_field(item, name):
    if not isinstance(item, dict):
        return None
    return next((entry.get('value') for entry in item.get('fields', []) if isinstance(entry, dict) and entry.get('name') == name), None)


def _find_newznab_schema(schemas, base_url):
    domain = urllib.parse.urlsplit(base_url).netloc.lower().split(':')[0]
    for prefix in ('api.', 'www.', 'nzb.'):
        if domain.startswith(prefix):
            domain = domain[len(prefix):]
    slug = domain.split('.')[0]
    newznab_schemas = [s for s in schemas if isinstance(s, dict) and s.get('implementation') == 'Newznab']
    if slug and len(slug) >= 3:
        matched = next(
            (s for s in newznab_schemas if slug in s.get('definitionName', '').lower() or slug in s.get('name', '').lower()),
            None,
        )
        if matched is not None:
            return matched
    matched = next(
        (s for s in newznab_schemas if 'generic' in s.get('name', '').lower() or s.get('definitionName', '').lower() == 'newznab'),
        None,
    )
    if matched is not None:
        return matched
    if newznab_schemas:
        return newznab_schemas[0]
    raise RuntimeError('Prowlarr Newznab support is unavailable')


def setup_usenet_indexer():
    active = os.environ.get('USENET_ENABLED', 'false') == 'true'
    rows = newznab_indexers(os.environ) if active else []
    headers = {'X-Api-Key': PROWLARR_API_KEY}
    endpoint = f'{PROWLARR_URL}/api/v1/indexer'
    existing = make_request(endpoint, headers=headers)
    if not isinstance(existing, list):
        raise RuntimeError('Prowlarr indexer inventory is unavailable')
    indexers = [item for item in existing if isinstance(item, dict) and item.get('implementation') == 'Newznab']
    managed_name = 'AIO Local Usenet'
    owned = {item.get('name'): item for item in indexers
             if isinstance(item, dict) and item.get('name') and re.fullmatch(r'AIO Local Usenet(?: \[aio:[a-f0-9]{32}\])?', item.get('name', ''))}
    schemas = None
    errors = 0
    keep = set()

    for row in rows:
        if not isinstance(row, dict):
            continue
        row_id = row.get('id')
        name = f"{managed_name} [aio:{row_id}]" if row_id else managed_name
        keep.add(name)
        prior = owned.get(name)
        base = row.get('url', '')
        api_key = row.get('apiKey', '')
        duplicate = next((item for item in indexers
                          if item is not prior and str(_indexer_field(item, 'baseUrl') or '').rstrip('/').lower() == base.lower()
                          and item.get('enable') and item.get('name') not in owned), None)
        if duplicate:
            print('[Usenet Setup] NZB address already registered in Prowlarr; keeping its settings.', flush=True)
            continue
        if prior and not prior.get('enable') and _indexer_field(prior, 'baseUrl') == base and _indexer_field(prior, 'apiKey') == api_key:
            continue
        if prior is None:
            if schemas is None:
                schemas = make_request(endpoint + '/schema', headers=headers)
                if not isinstance(schemas, list):
                    raise RuntimeError('Prowlarr Newznab support is unavailable')
            schema = _find_newznab_schema(schemas, base)
        payload = copy.deepcopy(prior or schema)
        # NZB indexers run as direct Newznab presets in AIOStreams for sub-second resolution.
        # Keep them disabled in Prowlarr so Prowlarr queries strictly torrents.
        payload.update(name=name, enable=False, appProfileId=payload.get('appProfileId') or 1)
        for entry in payload.get('fields', []):
            if isinstance(entry, dict):
                if entry.get('name') == 'baseUrl':
                    entry['value'] = base
                elif entry.get('name') == 'apiKey':
                    entry['value'] = api_key
        if not prior:
            payload.pop('id', None)
        path = f"{endpoint}/{prior.get('id')}" if (prior and prior.get('id')) else endpoint
        result = make_request(path, method='PUT' if prior else 'POST', headers=headers, data=payload, timeout=30)
        if not isinstance(result, dict) or not result.get('id'):
            errors += 1
            print(f"[Usenet Setup] Prowlarr could not configure indexer {base} ({name}): {result}", flush=True)

    for name, item in owned.items():
        if not isinstance(item, dict) or name in keep or not item.get('enable') or not item.get('id'):
            continue
        result = make_request(f"{endpoint}/{item['id']}", method='PUT', headers=headers, data=dict(item, enable=False))
        if not isinstance(result, dict) or not result.get('id'):
            errors += 1
            print(f"[Usenet Setup] Prowlarr could not disable retired indexer ({name}): {result}", flush=True)
    if errors:
        print(f"[Usenet Setup] ⚠️ Warning: Prowlarr could not apply {errors} NZB indexer change(s); check the addresses and API keys. Continuing with available indexers.", flush=True)
    if rows:
        print(f'[Usenet Setup] Configured NZB indexer setting(s) in Prowlarr ({len(rows) - errors}/{len(rows)} succeeded).', flush=True)


# ==============================================================================
# 2. AIOSTREAMS NATIVE USENET PROVIDER SYNC
# ==============================================================================
def sync_aiostreams_native_usenet():
    """Synchronizes Usenet NNTP provider credentials directly into AIOStreams native usenet engine."""
    candidates = [AIOSTREAMS_URL]
    fallback_url = get_service_fallback_url(AIOSTREAMS_URL)
    if fallback_url:
        candidates.append(fallback_url)
    seen = set()
    unique_candidates = [c for c in candidates if not (c in seen or seen.add(c))]

    aio_url = None
    for cand in unique_candidates:
        if is_url_reachable(cand, timeout=1.0):
            aio_url = cand
            break

    if not aio_url:
        return False

    active = (os.environ.get('USENET_ENABLED', 'false').lower() == 'true' and os.environ.get('USENET_HOST')
              and (os.environ.get('USENET_USER') or os.environ.get('USENET_USER_B64'))
              and (os.environ.get('USENET_PASS') or os.environ.get('USENET_PASS_B64')))
    if not active:
        auth_headers = get_aiostreams_auth_headers(aio_url)
        make_request(f"{aio_url}/api/v1/dashboard/usenet/providers", method="PUT", headers=auth_headers, data={"providers": []}, timeout=5)
        return None

    host = os.environ.get('USENET_HOST', '').strip()
    user = credential(os.environ, 'USENET_USER') or os.environ.get('USENET_USER', '')
    password = credential(os.environ, 'USENET_PASS') or os.environ.get('USENET_PASS', '')
    if not host or not user or not password:
        auth_headers = get_aiostreams_auth_headers(aio_url)
        make_request(f"{aio_url}/api/v1/dashboard/usenet/providers", method="PUT", headers=auth_headers, data={"providers": []}, timeout=5)
        return None

    try:
        port = int(os.environ.get('USENET_PORT') or 563)
    except (ValueError, TypeError):
        port = 563

    try:
        max_connections = int(os.environ.get('USENET_CONNECTIONS') or 30)
    except (ValueError, TypeError):
        max_connections = 30
    max_connections = max(1, min(max_connections, 1000))

    use_ssl = str(port) in ("563", "443") or os.environ.get('USENET_SSL', 'true').lower() == 'true'

    slug = host.split('.')[1] if '.' in host and len(host.split('.')) > 2 else host.split('.')[0]
    provider_id = slug.lower().replace('-', '_')

    providers = [
        {
            "id": provider_id,
            "name": f"{slug.capitalize()} High-Speed",
            "host": host,
            "port": port,
            "tls": use_ssl,
            "username": user,
            "password": password,
            "maxConnections": max_connections,
            "priority": server_priority(os.environ.get("USENET_PRIORITY")),
            "isBackup": False,
            "enabled": True,
            "pipelineDepth": 2
        }
    ]

    # Handle any extra usenet servers
    try:
        extras = extra_sources(os.environ, 'USENET_EXTRA_SERVERS')
        for idx, ex in enumerate(extras):
            e_host = str(ex.get('host') or '').strip()
            e_user = str(ex.get('username') or '')
            e_pass = str(ex.get('password') or '')
            if not e_host or not e_user or not e_pass:
                continue
            try:
                e_port = int(ex.get('port') or 563)
            except (ValueError, TypeError):
                e_port = 563
            try:
                e_conns = int(ex.get('connections') or 10)
            except (ValueError, TypeError):
                e_conns = 10
            e_slug = e_host.split('.')[1] if '.' in e_host and len(e_host.split('.')) > 2 else e_host.split('.')[0]
            providers.append({
                "id": f"{e_slug.lower()}_{idx + 1}",
                "name": f"{e_slug.capitalize()} {'Backup' if ex.get('backupOnly') else 'Secondary'}",
                "host": e_host,
                "port": e_port,
                "tls": bool(ex.get('tls', True)),
                "username": e_user,
                "password": e_pass,
                "maxConnections": max(1, min(e_conns, 1000)),
                "priority": server_priority(ex.get("priority"), 1 if ex.get("backupOnly") else 0),
                "isBackup": bool(ex.get('backupOnly', False)),
                "enabled": True,
                "pipelineDepth": 2
            })
    except Exception as e:
        print(f"[Usenet Setup] Note parsing extra usenet servers: {e}", flush=True)

    auth_headers = get_aiostreams_auth_headers(aio_url)
    payload = {"providers": providers}
    endpoint = f"{aio_url}/api/v1/dashboard/usenet/providers"
    res = make_request(endpoint, method="PUT", headers=auth_headers, data=payload, timeout=10)
    if isinstance(res, dict) and res.get("success"):
        print(f"[Usenet Setup] ✓ Synchronized {len(providers)} native Usenet provider(s) into AIOStreams engine.", flush=True)
        return True
    else:
        print(f"[Usenet Setup] Note syncing native Usenet providers: {res}", flush=True)
        return False


def _pictorium_response_is_healthy(res):
    """True only for a genuinely successful Pictorium response.

    make_request returns {"error": ...} for HTTP/connection failures and
    the parsed body otherwise. The old check also accepted any body that
    merely mentioned "access_key", and a FastAPI-style {"detail": ...}
    error body — both are failure shapes, not a healthy service, so an
    auth failure used to report "online and ready".
    """
    if not isinstance(res, dict) or res.get("error"):
        return False
    if "detail" in res:
        return False
    status = res.get("status")
    if isinstance(status, int) and status not in (200, 301, 302):
        return False
    return True


def wait_for_pictorium(max_attempts=45, interval=2):
    def _probe(attempt):
        # Pictorium answers /api/health?probe=1 without credentials; that is
        # the availability signal. Its keys are instance env, applied at
        # render time, so a failed probe here must never gate the profile.
        res = make_request(f"{PICTORIUM_URL}/api/health?probe=1", timeout=2)
        if _pictorium_response_is_healthy(res) and res.get("status") in ("ok", "healthy", "alive"):
            print(f"[Pictorium Setup] ✓ Pictorium is online and ready! (attempt {attempt})", flush=True)
            return True
        return False

    # A freshly recreated container can need a minute or more before
    # its HTTP API answers, even after the Docker healthcheck passes;
    # only a sustained unreachable window is treated as fatal.
    return _poll_until(
        f"[Pictorium Setup] Waiting for Pictorium at {PICTORIUM_URL}...",
        max_attempts,
        interval,
        _probe,
        early_abort_at=35,
        early_abort_url=f"{PICTORIUM_URL}/api/health?probe=1",
        unreachable_msg=f"[Pictorium Setup] ℹ️ Pictorium is unreachable at {PICTORIUM_URL}. Check its container, selected Compose profile, and Docker network.",
        timeout_msg=f"[Pictorium Setup] ℹ️ Pictorium timed out while starting up at {PICTORIUM_URL}; continuing without optional rating posters.",
    )


def wait_for_aiometadata(max_attempts=30, interval=2):
    def _probe(attempt):
        res = make_request(f"{AIOMETADATA_URL}/manifest.json", timeout=2)
        if isinstance(res, dict) and not res.get("error") and res.get("id"):
            print(f"[AIOMetadata Setup] ✓ AIOMetadata is online and ready! (attempt {attempt})", flush=True)
            return True
        return False

    # Same warm-up rule as Pictorium: recreated containers may be
    # unreachable for a while; only a sustained outage is fatal.
    return _poll_until(
        f"[AIOMetadata Setup] Waiting for AIOMetadata at {AIOMETADATA_URL}...",
        max_attempts,
        interval,
        _probe,
        early_abort_at=16,
        early_abort_url=AIOMETADATA_URL,
        unreachable_msg=f"[AIOMetadata Setup] ℹ️ AIOMetadata is unreachable at {AIOMETADATA_URL}. Check its container, selected Compose profile, and Docker network.",
        timeout_msg=f"[AIOMetadata Setup] ℹ️ AIOMetadata timed out while starting up at {AIOMETADATA_URL}; continuing without optional metadata.",
    )

def _load_aiometadata_template(template_path):
    config = {}
    if os.path.exists(template_path):
        try:
            with open(template_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
                config = raw.get("config", raw)
        except Exception as e:
            print(f"[AIOMetadata Setup] Note loading AIOMetadata template: {e}", flush=True)

    if config:
        return config
    return {
        "language": "en-US",
        "apiKeys": {},
        "artProviders": {
            "movie": {"poster": "custom", "background": "meta", "logo": "meta"},
            "series": {"poster": "custom", "background": "meta", "logo": "meta"},
            "anime": {"poster": "custom", "background": "meta", "logo": "meta"}
        }
    }


def _merge_existing_aiometadata_profile(existing_profile, config, template_name):
    load_url = f"{AIOMETADATA_URL}/api/config/load/{existing_profile}"
    credentials = {"password": ADDON_PASSWORD, "addonPassword": ADDON_PASSWORD}
    loaded = make_request(load_url, method="POST", data=credentials)
    previous_password = os.environ.get("AIO_PASSWORD_PREVIOUS")
    if previous_password and isinstance(loaded, dict) and loaded.get("error") == 401:
        old_profile = make_request(load_url, method="POST",
                                   data={**credentials, "password": previous_password})
        if isinstance(old_profile, dict) and old_profile.get("success"):
            reset = make_request(
                f"{AIOMETADATA_URL}/api/admin/users/{existing_profile}/reset-password",
                method="POST", headers={"X-Admin-Key": SECRET_KEY},
                data={"newPassword": ADDON_PASSWORD},
            )
            if not isinstance(reset, dict) or not reset.get("success"):
                raise RuntimeError("AIOMetadata could not change the saved profile password")
            loaded = make_request(load_url, method="POST", data=credentials)
    if not isinstance(loaded, dict) or not loaded.get("success") or not isinstance(loaded.get("config"), dict):
        raise RuntimeError("Existing metadata profile could not be loaded; refusing to overwrite linked accounts.")

    existing_cfg = loaded["config"]
    existing_keys = existing_cfg.get("apiKeys", {}) if isinstance(existing_cfg, dict) else {}
    if isinstance(existing_keys, dict):
        template_keys = config.setdefault("apiKeys", {})
        for k, v in existing_keys.items():
            # Exported templates contain blank key placeholders. They must
            # not erase keys configured directly in the saved profile.
            if "Token" in k or "token" in k or "Account" in k or "oauth" in k or not str(template_keys.get(k) or "").strip():
                template_keys[k] = v
    for field in ("tokens", "accounts", "oauth", "linkedAccounts"):
        if field in existing_cfg:
            config[field] = existing_cfg[field]
    saved_tmpl = os.environ.get("AIOMETADATA_TEMPLATE")
    if not saved_tmpl or saved_tmpl == template_name:
        if "catalogs" in config and not previous_password:
            existing_cfg["catalogs"] = config["catalogs"]
        if isinstance(config.get("apiKeys"), dict):
            for k, v in config.get("apiKeys", {}).items():
                existing_cfg.setdefault("apiKeys", {})[k] = v
        return existing_cfg
    return config


def _configure_aiometadata_art_and_posters(config, api_keys, pictorium_available):
    # Pictorium is an enhancement, never a gate: when it is unreachable the
    # profile is still created with standard TMDB/Fanart posters. AIOMetadata
    # 4.2.3 reads customPosterUrlPattern only with posterRatingProvider
    # "custom" ({shape} also derives the landscape variant automatically).
    if pictorium_available:
        config["usePosterProxy"] = True
        config["posterRatingProvider"] = "custom"
        internal_poster_base = os.environ.get("PICTORIUM_CONTAINER_URL") or "http://pictorium:8080"
        if "127.0.0.1" not in PICTORIUM_URL and "localhost" not in PICTORIUM_URL:
            internal_poster_base = PICTORIUM_URL
        config["customPosterUrlPattern"] = f"{internal_poster_base}/api/poster/{{type}}/{{tmdb_id|imdb_id}}?shape={{shape}}"
        config["enableRatingPostersForLibrary"] = True
    else:
        config["posterRatingProvider"] = "none"
        config.pop("customPosterUrlPattern", None)
        print("[AIOMetadata Setup] Pictorium unavailable; using standard TMDB/Fanart posters.", flush=True)
    config.pop("customPosterUrl", None)
    config.pop("customArt", None)

    # Fanart is optional, but AIOMetadata requires its key if any slot selects it.
    art_source = "fanart" if str(api_keys.get("fanart") or "").strip() else "tmdb"
    art_providers = config.setdefault("artProviders", {})
    for kind in ("movie", "series", "anime"):
        kind_cfg = art_providers.get(kind)
        if not isinstance(kind_cfg, dict):
            kind_cfg = art_providers[kind] = {}
        kind_cfg["logo"] = art_source
        kind_cfg["background"] = art_source
        kind_cfg["poster"] = "custom" if pictorium_available else art_source


def _configure_aiometadata_tvdb_fallback(config):
    # TVDB is optional; without TVDB_API_KEY, AIOMetadata logs thousands of missing-key errors
    # per hour on series/anime lookups, so fall back to TMDB/MAL unless TVDB is configured.
    for catalog in (config.get("catalogs", []) if isinstance(config.get("catalogs"), list) else ()):
        if isinstance(catalog, dict):
            src_id = str(catalog.get("source") or catalog.get("id") or "").lower()
            if src_id.startswith("tvdb"):
                catalog["enabled"] = False
    meta_providers = config.get("providers")
    if not isinstance(meta_providers, dict):
        meta_providers = config["providers"] = {}
    # AIOMetadata defaults an absent series provider to TVDB.
    if str(meta_providers.get("series") or "tvdb").lower() == "tvdb":
        meta_providers["series"] = "tmdb"
    if str(meta_providers.get("anime") or "").lower() == "tvdb":
        meta_providers["anime"] = "mal"
    search_cfg = config.get("search")
    if not isinstance(search_cfg, dict):
        search_cfg = config["search"] = {}
    search_providers = search_cfg.get("providers")
    if not isinstance(search_providers, dict):
        search_providers = search_cfg["providers"] = {}
    if str(search_providers.get("series") or "tvdb.search").lower() == "tvdb.search":
        search_providers["series"] = "tmdb.search"
    engine_enabled = search_cfg.get("engineEnabled")
    if not isinstance(engine_enabled, dict):
        engine_enabled = search_cfg["engineEnabled"] = {}
    # Missing flags enable these engines in AIOMetadata's manifest builder.
    engine_enabled["tvdb.search"] = False
    engine_enabled["tvdb.collections.search"] = False


def _save_aiometadata_profile(config):
    save_payload = {
        "config": config,
        "password": ADDON_PASSWORD,
        "addonPassword": ADDON_PASSWORD
    }
    existing_profile = os.environ.get("AIOMETADATA_PROFILE_UUID")
    endpoint = f"{AIOMETADATA_URL}/api/config/update/{existing_profile}" if existing_profile else f"{AIOMETADATA_URL}/api/config/save"
    res = make_request(endpoint, method="PUT" if existing_profile else "POST", data=save_payload)
    if isinstance(res, dict) and res.get("success"):
        return res, True

    status = res.get("error") if isinstance(res, dict) else None
    detail = {
        -1: "Could not reach AIOMetadata while saving the profile.",
        401: "AIOMetadata refused the password. Verify that the stack password matches the addon and any existing profile.",
        403: "AIOMetadata denied permission to save this profile.",
        409: "The AIOMetadata profile changed during setup. Reload it and try again.",
    }.get(status) if isinstance(status, int) else None
    if status == 400:
        try:
            error_body = json.loads(res.get("message", ""))
        except (ValueError, TypeError):
            error_body = {}
        missing = error_body.get("missingKeys") if isinstance(error_body, dict) else None
        keys = [label for key, label in (("tmdb", "TMDB"), ("fanart", "Fanart")) if isinstance(missing, list) and key in missing]
        if keys:
            # A missing API key for this OPTIONAL section is a degraded success,
            # not a section failure: skip it and continue with AIOStreams providers only.
            print(f"[AIOMetadata Setup] ⚠️ AIOMetadata needs an API key for {', '.join(keys)}. Skipping optional metadata; continuing with AIOStreams providers only.", flush=True)
            return None, False
        if isinstance(error_body, dict) and "maxCatalogs" in error_body:
            detail = "AIOMetadata rejected the preset because it exceeds the enabled catalog limit."
    if not detail:
        detail = f"AIOMetadata rejected the profile (HTTP {status})." if isinstance(status, int) and 400 <= status <= 599 else "AIOMetadata did not confirm that it saved the profile."
    raise RuntimeError(detail)


def _resolve_saved_aiometadata_manifest_url(res):
    manifest_url = f"{AIOMETADATA_URL}/manifest.json"
    if not isinstance(res, dict):
        print(f"[AIOMetadata Setup] Response from AIOMetadata: {res}", flush=True)
        return manifest_url
    uuid = res.get("userUUID") or res.get("uuid") or res.get("id")
    comp = res.get("compressedConfig") or res.get("config")
    if res.get("installUrl"):
        install_path = urllib.parse.urlsplit(res["installUrl"]).path
        manifest_url = f"{AIOMETADATA_URL}{install_path}"
        print("[AIOMetadata Setup] Personalized metadata manifest generated.", flush=True)
    elif uuid and comp:
        quoted_uuid = urllib.parse.quote(str(uuid), safe="")
        quoted_comp = urllib.parse.quote(str(comp), safe="")
        manifest_url = f"{AIOMETADATA_URL}/stremio/{quoted_uuid}/{quoted_comp}/manifest.json"
        print(f"[AIOMetadata Setup] ✓ Tamtaro + Pictorium manifest generated: {manifest_url}", flush=True)
    elif uuid:
        quoted_uuid = urllib.parse.quote(str(uuid), safe="")
        manifest_url = f"{AIOMETADATA_URL}/stremio/{quoted_uuid}/manifest.json"
        print(f"[AIOMetadata Setup] ✓ Tamtaro + Pictorium manifest generated: {manifest_url}", flush=True)
    elif "manifestUrl" in res:
        manifest_url = res["manifestUrl"]
        print(f"[AIOMetadata Setup] ✓ Tamtaro + Pictorium manifest generated: {manifest_url}", flush=True)
    else:
        print(f"[AIOMetadata Setup] Config saved. Default manifest: {manifest_url}", flush=True)
    return manifest_url


def setup_aiometadata_tamtaro(pictorium_available=True):
    global TMDB_API_KEY, TVDB_API_KEY, MDBLIST_API_KEY, RPDB_API_KEY, FANART_API_KEY, GEMINI_API_KEY, SIMKL_CLIENT_ID, ANILIST_TOKEN
    template_path = resolve_aiometadata_template_path()
    template_name = os.path.basename(template_path)
    print(f"[AIOMetadata Setup] Configuring Tamtaro AIOMetadata profile ({template_name}) with Pictorium integration...", flush=True)
    config = _load_aiometadata_template(template_path)

    existing_profile = os.environ.get("AIOMETADATA_PROFILE_UUID")
    if existing_profile:
        config = _merge_existing_aiometadata_profile(existing_profile, config, template_name)

    # Refresh environment variables
    load_env_file()
    tmdb_key = os.environ.get("TMDB_API_KEY") or TMDB_API_KEY
    tvdb_key = os.environ.get("TVDB_API_KEY") or TVDB_API_KEY
    mdblist_key = os.environ.get("MDBLIST_API_KEY") or MDBLIST_API_KEY
    rpdb_key = os.environ.get("RPDB_API_KEY") or RPDB_API_KEY
    fanart_key = os.environ.get("FANART_API_KEY") or FANART_API_KEY
    gemini_key = os.environ.get("GEMINI_API_KEY") or GEMINI_API_KEY
    simkl_key = os.environ.get("SIMKL_CLIENT_ID") or SIMKL_CLIENT_ID

    # Community presets include dozens of MDBList catalogs. Enable these only
    # when a key is supplied, instead of adding slow, unusable catalog requests.
    for catalog in (config.get("catalogs", []) if isinstance(config.get("catalogs"), list) else ()):
        if not isinstance(catalog, dict):
            continue
        src_id = str(catalog.get("source", catalog.get("id", ""))).lower()
        if not mdblist_key and "mdblist" in src_id:
            catalog["enabled"] = False
        if not simkl_key and "simkl" in src_id and "personal" in src_id:
            catalog["enabled"] = False

    # Inject user API keys (account token-record IDs are created by OAuth, never client IDs)
    api_keys = config.setdefault("apiKeys", {})
    for cfg_key, val in (
        ("tmdb", tmdb_key), ("tvdb", tvdb_key), ("mdblist", mdblist_key),
        ("rpdb", rpdb_key), ("fanart", fanart_key), ("gemini", gemini_key),
    ):
        if val:
            api_keys[cfg_key] = val

    _configure_aiometadata_art_and_posters(config, api_keys, pictorium_available)
    if not str(api_keys.get("tvdb") or "").strip():
        _configure_aiometadata_tvdb_fallback(config)

    config["castCount"] = 15
    config["animeEpisodeDates"] = "earliest"
    config.setdefault("search", {})["ai_enabled"] = bool(str(api_keys.get("gemini") or "").strip())
    for tracking_key in ("traktWatchTracking", "simklWatchTracking", "anilistWatchTracking", "malWatchTracking", "mdblistWatchTracking"):
        config[tracking_key] = True
    config["watchTracking"] = {
        k: {"movie": True, "series": True}
        for k in ("trakt", "simkl", "anilist", "mal", "mdblist")
    }

    current_yomi_base = resolve_jikan_api_base(os.environ.get("JIKAN_API_BASE"))
    if current_yomi_base == LOCAL_JIKAN_URL:
        print(f"[AIOMetadata Setup] ✓ Local Yomi Anime DB detected ({LOCAL_JIKAN_URL}).", flush=True)
    elif current_yomi_base == DEFAULT_JIKAN_URL:
        print(f"[AIOMetadata Setup] Using cloud Jikan endpoint ({DEFAULT_JIKAN_URL}).", flush=True)
    else:
        # Never log a custom base: it may carry credentials/query secrets,
        # and a custom endpoint must not be labelled as the local service.
        print("[AIOMetadata Setup] Using custom Jikan API endpoint.", flush=True)
    config["jikanApiBase"] = current_yomi_base
    config["jikanUrl"] = current_yomi_base
    # Persist the resolved base: the AIOMetadata container honours its
    # JIKAN_API_BASE/JIKAN_API_URL env over the profile value.
    update_env_file("JIKAN_API_BASE", current_yomi_base)
    update_env_file("JIKAN_API_URL", current_yomi_base)

    res, saved = _save_aiometadata_profile(config)
    if not saved:
        return None
    aiometadata_env_updates = [
        ("AIOMETADATA_TEMPLATE", template_name),
        ("AIOMETADATA_APPLIED_TEMPLATE", template_name),
    ]
    if isinstance(res, dict) and res.get("userUUID"):
        aiometadata_env_updates.insert(0, ("AIOMETADATA_PROFILE_UUID", str(res["userUUID"])))
    failed_aiom_env = [key for key, value in aiometadata_env_updates if not update_env_file(key, value)]
    if failed_aiom_env:
        print(f"[AIOMetadata Setup] WARNING: could not persist {', '.join(failed_aiom_env)} to .env; the template state may not survive a restart.", flush=True)
    return _resolve_saved_aiometadata_manifest_url(res)


def setup_optional_metadata():
    """Configure the metadata addon only when its profile services are ready."""
    rotating_saved_profile = os.environ.get("AIO_PASSWORD_PREVIOUS") and os.environ.get("AIOMETADATA_PROFILE_UUID")
    # Pictorium enhances posters; it must never gate the whole metadata
    # profile. When it is unreachable, create the profile with standard
    # TMDB/Fanart posters instead of skipping metadata entirely.
    pictorium_available = True
    if not rotating_saved_profile:
        pictorium_available = wait_for_pictorium()
        if not pictorium_available:
            print("[AIOMetadata Setup] ℹ️ Pictorium is unavailable; continuing with standard posters.", flush=True)
    if not wait_for_aiometadata():
        print("[AIOMetadata Setup] ℹ️ AIOMetadata is unavailable; continuing without optional metadata.", flush=True)
        return None
    return setup_aiometadata_tamtaro(pictorium_available=pictorium_available)

# ==============================================================================
# 4. AIOSTREAMS DEFAULT TEMPLATE & ADDON AUTO-CONFIGURATION
# ==============================================================================
def wait_for_aiostreams(max_attempts=30, interval=2):
    def _probe(attempt):
        res = make_request(f"{AIOSTREAMS_URL}/api/v1/status")
        if isinstance(res, dict) and not res.get("error") and ("status" in res or "version" in res or res.get("success")):
            print(f"[AIOStreams Setup] ✓ AIOStreams is online and ready! (attempt {attempt})", flush=True)
            return True
        return False

    return _poll_until(
        f"[AIOStreams Setup] Waiting for AIOStreams at {AIOSTREAMS_URL}...",
        max_attempts,
        interval,
        _probe,
        timeout_msg="[AIOStreams Setup] ⚠️ Timed out waiting for AIOStreams. Provisioning is blocked; check the container and Docker network before retrying.",
    )

DEPRECATED_PRESET_TARGETS = (
    "comet", "sootio", "debrid-search", "mediaflow", "mediafusion", "slicksync", "nuvio", "stremio-web", "bitmagnet"
)

def is_deprecated_preset(preset):
    """Detect whether a preset belongs to a deprecated or removed scraper/addon."""
    if not isinstance(preset, dict):
        return False
    ptype = str(preset.get("type") or "").lower()
    pid = str(preset.get("instanceId") or "").lower()
    opts = preset.get("options") if isinstance(preset.get("options"), dict) else {}
    name = str(opts.get("name") or "").lower()
    url = str(opts.get("url") or "").lower()
    manifest_url = str(opts.get("manifestUrl") or "").lower()
    torznab_url = str(opts.get("torznabUrl") or "").lower()

    for target in DEPRECATED_PRESET_TARGETS:
        if (target in ptype or target in pid or target in name or target in url or
                target in manifest_url or target in torznab_url):
            return True
    return False

def _name_indicates_anime(name):
    """True when a template/config name marks the anime variant.

    Both Tamtaro AIOMetadata filenames contain "anime" ("with-anime"
    and "without-anime" alike), so a bare substring check cannot tell
    them apart; "without-anime" vetoes.
    """
    lowered = (name or "").lower()
    return "anime" in lowered and "without-anime" not in lowered


def _prowlarr_fallback_threshold():
    """Cached-result count below which the aio-fallback group runs.

    AIO_PROWLARR_FALLBACK_THRESHOLD: positive int (default 5); 0/off/
    false disables the Roadie split entirely (single untagged Prowlarr
    preset, dynamicAddonFetching left as configured).
    """
    raw = (os.environ.get("AIO_PROWLARR_FALLBACK_THRESHOLD") or "").strip().lower()
    if raw in ("0", "off", "false", "no", "none"):
        return 0
    try:
        value = int(raw) if raw else 5
    except ValueError:
        return 5
    return value if value >= 0 else 5


def build_default_config(aiometadata_manifest=None, *, probe_services=True, base_config=None):
    """Builds our comprehensive Tamtaro All-Local Self-Hosted configuration dictionary."""
    reachable = is_url_reachable if probe_services else lambda *args, **kwargs: True
    usenet_active = (os.environ.get('USENET_ENABLED', 'false').lower() == 'true' and os.environ.get('USENET_HOST')
                     and (os.environ.get('USENET_USER') or os.environ.get('USENET_USER_B64'))
                     and (os.environ.get('USENET_PASS') or os.environ.get('USENET_PASS_B64')))
    has_debrid = any(k for k in (REALDEBRID_API_KEY, PREMIUMIZE_API_KEY, TORBOX_API_KEY, ALLDEBRID_API_KEY, DEBRIDLINK_API_KEY, EASYDEBRID_API_KEY, OFFCLOUD_API_KEY, SEEDR_API_KEY))
    streaming_mode = os.environ.get("STREAMING_MODE", "").lower()
    is_usenet_only = streaming_mode == "usenet" or (usenet_active and not has_debrid) or os.environ.get("AIOMETADATA_TEMPLATE") in ("usenet-only.json", "usenet-only", "tamtaro-usenet-only.json")

    if base_config is None:
        template_data = {}
        chosen_template_path = TEMPLATE_PATH
        if is_usenet_only:
            u_cand = resolve_path("templates/builtin/usenet-only.json", "/templates/builtin/usenet-only.json")
            if os.path.exists(u_cand):
                chosen_template_path = u_cand
        elif streaming_mode in ("anime", "anime-only") or (os.environ.get("AIOMETADATA_TEMPLATE") or "").lower() in ("anime-only", "anime-only.json", "tamtaro-anime-only.json"):
            a_cand = resolve_path("templates/setup-templates/tamtaro-anime-only.json", "/templates/setup-templates/tamtaro-anime-only.json")
            if not os.path.exists(a_cand):
                a_cand = resolve_path("templates/builtin/tamtaro-anime-only.json", "/templates/builtin/tamtaro-anime-only.json")
            if os.path.exists(a_cand):
                chosen_template_path = a_cand
        if os.path.exists(chosen_template_path):
            try:
                with open(chosen_template_path, "r", encoding="utf-8") as f:
                    template_data = json.load(f)
            except Exception as e:
                print(f"[AIOStreams Setup] Note loading template file: {e}", flush=True)

        base_config = template_data.get("config", {})
    else:
        template_data = {}
        chosen_template_path = None
        base_config = copy.deepcopy(base_config)

    active_template_str = ""
    if chosen_template_path:
        active_template_str += " " + os.path.basename(chosen_template_path)
    if template_data:
        active_template_str += " " + str(template_data.get("metadata", {}).get("name", ""))
        active_template_str += " " + str(template_data.get("metadata", {}).get("id", ""))
        active_template_str += " " + str(template_data.get("name", ""))
    if isinstance(base_config, dict):
        active_template_str += " " + str(base_config.get("name", ""))
        active_template_str += " " + str(base_config.get("id", ""))
        active_template_str += " " + str(base_config.get("addonName", ""))
        active_template_str += " " + str(base_config.get("metadata", {}).get("name", ""))
        active_template_str += " " + str(base_config.get("metadata", {}).get("id", ""))
    is_anime_variant = not is_usenet_only and (_name_indicates_anime(active_template_str) or (
        isinstance(base_config, dict) and any(
            p.get("type") in ("anime-tosho-new", "tsukihime", "neko-bt") and p.get("enabled")
            for p in base_config.get("presets", [])
        )
    ))

    # Ensure services are populated with native AIOStreams usenet and any provided Debrid keys
    services = [
        {
            "id": "aiostreams",
            "enabled": True,
            "credentials": {
                "aiostreamsAuth": f"admin:{ADDON_PASSWORD}"
            }
        }
    ]
    if not usenet_active:
        services = []
    if PREMIUMIZE_API_KEY:
        services.insert(0, {
            "id": "premiumize",
            "enabled": True,
            "credentials": {
                "apiKey": PREMIUMIZE_API_KEY
            }
        })
    if REALDEBRID_API_KEY:
        services.append({
            "id": "realdebrid",
            "enabled": True,
            "credentials": {
                "apiKey": REALDEBRID_API_KEY
            }
        })
    if ALLDEBRID_API_KEY:
        services.append({
            "id": "alldebrid",
            "enabled": True,
            "credentials": {
                "apiKey": ALLDEBRID_API_KEY
            }
        })
    if TORBOX_API_KEY:
        services.append({
            "id": "torbox",
            "enabled": True,
            "credentials": {
                "apiKey": TORBOX_API_KEY
            }
        })
    if DEBRIDLINK_API_KEY:
        services.append({
            "id": "debridlink",
            "enabled": True,
            "credentials": {
                "apiKey": DEBRIDLINK_API_KEY
            }
        })
    if EASYDEBRID_API_KEY:
        services.append({
            "id": "easydebrid",
            "enabled": True,
            "credentials": {
                "apiKey": EASYDEBRID_API_KEY
            }
        })
    if OFFCLOUD_API_KEY:
        services.append({
            "id": "offcloud",
            "enabled": True,
            "credentials": {
                "apiKey": OFFCLOUD_API_KEY
            }
        })
    if SEEDR_API_KEY:
        services.append({
            "id": "seedr",
            "enabled": True,
            "credentials": {
                "apiKey": SEEDR_API_KEY
            }
        })
    if EASYNEWS_USER and EASYNEWS_PASSWORD:
        services.append({
            "id": "easynews",
            "enabled": True,
            "credentials": {
                "username": EASYNEWS_USER,
                "password": EASYNEWS_PASSWORD
            }
        })

    presets = base_config.get("presets", [
        {
            "type": "prowlarr",
            "instanceId": "prowlarr-scraper",
            "enabled": True,
            "options": {
                "name": "Prowlarr Torrents",
                "url": PROWLARR_URL,
                "prowlarrUrl": PROWLARR_URL,
                "prowlarrApiKey": PROWLARR_API_KEY,
                "sources": ["torrent"],
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": []
            }
        },
        {
            "type": "knaben",
            "instanceId": "knaben-scraper",
            "enabled": True,
            "options": {
                "name": "Knaben (Anime)",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": ["anime"],
                "useMultipleInstances": False
            }
        },
        {
            "type": "library",
            "instanceId": "library-local",
            "enabled": True,
            "options": {
                "name": "Library",
                "timeout": 4000,
                "resources": ["stream", "catalog", "meta"],
                "mediaTypes": [],
                "showRefreshActions": ["catalog"],
                "skipProcessing": False,
                "hideStreams": False,
                "useMultipleInstances": False
            }
        },
        {
            "type": "torrentio",
            "instanceId": "torrentio-local",
            "enabled": True,
            "options": {
                "name": "Torrentio",
                "timeout": 3500,
                "resources": ["stream"],
                "providers": [],
                "useMultipleInstances": False
            }
        },
        {
            "type": "custom",
            "instanceId": "aiometadata-local",
            "enabled": True,
            "options": {
                "name": "AIOMetadata (Local)",
                "manifestUrl": "http://aiometadata:4005/manifest.json",
                "libraryAddon": False,
                "resultPassthrough": False,
                "forceToTop": False,
                "timeout": 10000
            }
        },
        {
            "type": "custom",
            "instanceId": "bttrsubs-local",
            "enabled": True,
            "options": {
                "name": "BttrSubs (Local)",
                "manifestUrl": "http://bttrsubs:7000/manifest.json",
                "libraryAddon": False,
                "resultPassthrough": False,
                "forceToTop": False,
                "timeout": 11000
            }
        },
        {
            "type": "custom",
            "instanceId": "anime-meta-local",
            "enabled": True,
            "options": {
                "name": "Yomi Anime Meta (Local)",
                "manifestUrl": "http://anime-meta:8080/manifest.json",
                "libraryAddon": False,
                "resultPassthrough": False,
                "pinPosition": "top",
                "timeout": 10000
            }
        },
    ])

    removed_preset_ids = set()
    renamed_preset_ids = {}
    cleaned_presets = []
    for p in presets:
        if is_deprecated_preset(p):
            if isinstance(p, dict):
                if p.get("instanceId"):
                    removed_preset_ids.add(p["instanceId"])
                if p.get("type"):
                    removed_preset_ids.add(p["type"])
        else:
            cleaned_presets.append(p)
    presets = cleaned_presets


    # Ensure knaben is present and enabled for anime
    if not any(p.get("type") == "knaben" for p in presets):
        presets.insert(2, {
            "type": "knaben",
            "instanceId": "knaben-scraper",
            "enabled": True,
            "options": {
                "name": "Knaben (Anime)",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": ["anime"],
                "useMultipleInstances": False
            }
        })
    else:
        for p in presets:
            if p.get("type") == "knaben":
                p["enabled"] = True
                opts = p.setdefault("options", {})
                opts["name"] = "Knaben (Anime)"
                opts["mediaTypes"] = ["anime"]

    # Ensure anime & usenet presets are guaranteed to be present
    anime_and_usenet = [
        {
            "type": "anime-tosho-new",
            "instanceId": "anime-tosho-new",
            "enabled": True,
            "options": {
                "name": "Anime Tosho",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": [],
                "useMultipleInstances": False
            }
        },
        {
            "type": "tsukihime",
            "instanceId": "tsukihime-scraper",
            "enabled": True,
            "options": {
                "name": "TsukiHime",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": ["anime"],
                "useMultipleInstances": False
            }
        },
        {
            "type": "neko-bt",
            "instanceId": "neko-bt-scraper",
            "enabled": True,
            "options": {
                "name": "nekoBT",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": [],
                "useMultipleInstances": False
            }
        },
        {
            "type": "easynews-search",
            "instanceId": "easynews-search",
            "enabled": bool(EASYNEWS_USER and EASYNEWS_PASSWORD),
            "options": {
                "name": "Easynews Search",
                "timeout": 4000,
                "resources": ["stream"],
                "mediaTypes": [],
                "services": ["easynews"],
                "useMultipleInstances": False
            }
        }
    ]
    for target in anime_and_usenet:
        if not any(p.get("type") == target["type"] for p in presets):
            presets.append(target)

    # Ensure Usenet indexers are provisioned as direct Newznab presets in AIOStreams.
    # Keep portal-managed identities stable when addresses change; custom presets
    # with unrelated endpoints remain under the user's control.
    active_managed_newznab_ids = set()
    if usenet_active:
        rows = newznab_indexers(os.environ)
        seen_endpoints = set()
        for row_number, row in enumerate(rows):
            raw_url = str(row.get('url') or '').strip().rstrip('/')
            if not raw_url:
                continue
            api_url = newznab_endpoint(raw_url)
            if api_url in seen_endpoints:
                continue
            seen_endpoints.add(api_url)
            parsed = urllib.parse.urlsplit(raw_url)
            domain = parsed.netloc.lower().split(':')[0]
            for prefix in ('api.', 'www.', 'nzb.'):
                if domain.startswith(prefix):
                    domain = domain[len(prefix):]
            slug = domain.split('.')[0] if domain else "indexer"
            port = parsed.port
            name_suffix = f" ({port})" if port and port not in (80, 443) else ""
            label = "altHUB" if "althub" in domain else ("DrunkenSlug" if "drunkenslug" in domain else ("Anime Tosho" if "animetosho" in domain else slug.capitalize()))
            if row_number == 0 and row.get('id') == '' and os.environ.get('NZB_INDEXER_URL') and os.environ.get('NZB_INDEXER_API_KEY'):
                instance_id = 'newznab-managed-primary'
            else:
                identity = 'row:' + str(row['id']) if row.get('id') else 'endpoint:' + api_url
                instance_id = 'newznab-managed-' + hashlib.sha256(identity.encode()).hexdigest()[:16]
            active_managed_newznab_ids.add(instance_id)
            existing = next((p for p in presets if p.get('type') == 'newznab' and p.get('instanceId') == instance_id), None)
            for candidate in presets if existing is None else []:
                if candidate.get('type') != 'newznab':
                    continue
                try:
                    candidate_url = newznab_endpoint(candidate.get('options', {}).get('api', {}).get('url', ''))
                except ValueError:
                    continue
                if candidate_url == api_url:
                    existing = candidate
                    break
            if not existing:
                presets.append({
                    "type": "newznab",
                    "instanceId": instance_id,
                    "enabled": True,
                    "options": {
                        "name": f"{label}{name_suffix} (Newznab Direct)",
                        "api": {
                            "url": api_url,
                            "apiKey": row.get('apiKey', '')
                        },
                        "services": ["aiostreams"],
                        "timeout": 8000,
                        "resources": ["stream"],
                        "useMultipleInstances": False
                    }
                })
            else:
                prior_id = existing.get('instanceId')
                if prior_id and prior_id != instance_id:
                    renamed_preset_ids[prior_id] = instance_id
                existing['instanceId'] = instance_id
                existing["enabled"] = True
                opts = existing.setdefault("options", {})
                opts["name"] = f"{label}{name_suffix} (Newznab Direct)"
                opts["api"] = {"url": api_url, "apiKey": row.get("apiKey", "")}
                opts["services"] = ["aiostreams"]
                opts["timeout"] = int(opts.get("timeout") or 8000)
                opts["resources"] = ["stream"]


    # Ensure the internal Yomi anime-meta addon is present (catalog + rich
    # MAL metadata for the web player; catalogs only surface when the
    # service is reachable, which the validation loop below checks).
    if not any(p.get("instanceId") == "anime-meta-local" for p in presets):
        presets.append({
            "type": "custom",
            "instanceId": "anime-meta-local",
            "enabled": True,
            "options": {
                "name": "Yomi Anime Meta (Local)",
                "manifestUrl": "http://anime-meta:8080/manifest.json",
                "libraryAddon": False,
                "resultPassthrough": False,
                "pinPosition": "top",
                "timeout": 10000
            }
        })


    # Live TV (optional, portal-managed): public M3U playlists and/or an
    # Xtream login, as upstream builtin presets. Verified against the live
    # upstream preset sources (packages/core/src/presets/m3u.ts and
    # xtream.ts): both are BUILTIN presets in the config's presets array,
    # so they pass through the validation loop below unchanged.
    #   m3u: options {name, playlist (url, required), guides (comma-separated
    #   string, optional), timeout, resources}; generateAddons validates the
    #   playlist is http(s) and splits guides on /[\s,]+/.
    #   xtream: options {name, login: {server, username, password}, timeout,
    #   resources}; generateAddons requires all three login fields and an
    #   http(s) server. Both live in the same place as the M3U source, so
    #   the Xtream fields are included. Disabled (or no valid source)
    #   removes the managed presets, so a re-push after turning Live TV
    #   off actually drops the channels. A blank playlist with no preset
    #   selected means "no source", like the blank-means-unset convention
    #   for the Tier 2 result limits.
    def _live_tv_http_url(value):
        parsed = urllib.parse.urlsplit((value or "").strip())
        return bool(parsed.scheme in ("http", "https") and parsed.hostname)

    live_tv_enabled = os.environ.get("AIO_LIVE_TV_ENABLED", "false").strip().lower() == "true"
    live_tv_m3u_url = (os.environ.get("AIO_LIVE_TV_M3U_URL") or "").strip()
    live_tv_guides = (os.environ.get("AIO_LIVE_TV_XMLTV_URL") or "").strip()
    live_tv_xtream_server = (os.environ.get("AIO_LIVE_TV_XTREAM_SERVER") or "").strip()
    live_tv_xtream_user = (os.environ.get("AIO_LIVE_TV_XTREAM_USERNAME") or "").strip()
    live_tv_xtream_pass = (os.environ.get("AIO_LIVE_TV_XTREAM_PASSWORD") or "").strip()
    live_tv_targets = []
    if live_tv_enabled and _live_tv_http_url(live_tv_m3u_url):
        m3u_options = {
            "name": "Live TV (M3U)",
            "playlist": live_tv_m3u_url,
            "timeout": 4000,
            "resources": ["catalog", "meta", "stream"],
        }
        guide_urls = [g for g in live_tv_guides.replace(",", " ").split() if _live_tv_http_url(g)]
        if guide_urls:
            m3u_options["guides"] = ", ".join(guide_urls)
        live_tv_targets.append({
            "type": "m3u",
            "instanceId": "live-tv-m3u",
            "enabled": True,
            "options": m3u_options,
        })
    if (live_tv_enabled and live_tv_xtream_server and live_tv_xtream_user
            and live_tv_xtream_pass and _live_tv_http_url(live_tv_xtream_server)):
        live_tv_targets.append({
            "type": "xtream",
            "instanceId": "live-tv-xtream",
            "enabled": True,
            "options": {
                "name": "Live TV (Xtream)",
                "login": {
                    "server": live_tv_xtream_server,
                    "username": live_tv_xtream_user,
                    "password": live_tv_xtream_pass,
                },
                "timeout": 4000,
                "resources": ["catalog", "meta", "stream"],
            },
        })
    for target in live_tv_targets:
        existing_live = next((p for p in presets if p.get("instanceId") == target["instanceId"]), None)
        if existing_live is None:
            presets.append(target)
        else:
            existing_live["type"] = target["type"]
            existing_live["enabled"] = True
            existing_live["options"] = target["options"]
    if not live_tv_targets:
        for dropped in [p for p in presets if p.get("instanceId") in ("live-tv-m3u", "live-tv-xtream")]:
            removed_preset_ids.add(dropped["instanceId"])
        presets[:] = [p for p in presets if p.get("instanceId") not in ("live-tv-m3u", "live-tv-xtream")]
    else:
        print("[AIOStreams Setup] ✓ Live TV is active: " + ", ".join(
            t["options"]["name"] for t in live_tv_targets), flush=True)

    if any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
        if not any(p.get("type") == "library" for p in presets):
            presets.append({
                "type": "library",
                "instanceId": "library-local",
                "enabled": True,
                "options": {
                    "name": "Library",
                    "timeout": 4000,
                    "resources": ["stream", "catalog", "meta"],
                    "mediaTypes": [],
                    "showRefreshActions": ["catalog"],
                    "skipProcessing": False,
                    "hideStreams": False,
                    "useMultipleInstances": False
                }
            })
        if not any(p.get("type") == "zilean" for p in presets):
            presets.append({
                "type": "zilean",
                "instanceId": "zilean-local",
                "enabled": os.environ.get("ENABLE_DMM", "true").lower() != "false",
                "options": {
                    "name": "Zilean DMM (Local)",
                    "url": ZILEAN_URL,
                    "timeout": 2500,
                    "resources": ["stream"],
                    "mediaTypes": [],
                    "useMultipleInstances": False
                }
            })

    # BttrSubs serves subtitles beneath a per-configuration install URL
    # created once in its /configure page (per-person keys live encrypted
    # server-side there, not in this stack's env). Until the operator sets
    # BTTRSUBS_MANIFEST_URL, the preset is omitted with guidance below.
    subtitle_url = (os.environ.get("BTTRSUBS_MANIFEST_URL") or "").strip()
    if not any(p.get("instanceId") == "bttrsubs-local" for p in presets):
        presets.append({
            "type": "custom",
            "instanceId": "bttrsubs-local",
            "enabled": True,
            "options": {
                "name": "BttrSubs (Local)",
                "manifestUrl": subtitle_url or "http://bttrsubs:7000/manifest.json",
                "libraryAddon": False,
                "resultPassthrough": False,
                "forceToTop": False,
                "timeout": 11000
            }
        })


    # Post-process presets: verify reachability for custom manifests to prevent
    # AIOStreams from rejecting the profile with USER_INVALID_CONFIG on partial/core profiles.
    validated_presets = []
    for p in presets:
        if is_deprecated_preset(p):
            if isinstance(p, dict):
                if p.get("instanceId"):
                    removed_preset_ids.add(p["instanceId"])
                if p.get("type"):
                    removed_preset_ids.add(p["type"])
            continue
        ptype = p.get("type")
        pid = p.get("instanceId", "")
        opts = p.setdefault("options", {})
        if ptype == "torrentio":
            if not any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
                continue
            opts["name"] = "Torrentio"
            opts["timeout"] = SCRAPER_TIMEOUT_MS
            custom_url = os.environ.get("TORRENTIO_URL") or os.environ.get("KNIGHTCRAWLER_URL", "")
            if custom_url:
                opts["url"] = custom_url
                opts["name"] = "Torrentio (custom)"
            enable_t = os.environ.get("ENABLE_TORRENTIO", os.environ.get("ENABLE_KNIGHTCRAWLER", "true")).lower() != "false"
            p["enabled"] = enable_t
            validated_presets.append(p)
        elif ptype == "newznab":
            if not usenet_active:
                if pid:
                    removed_preset_ids.add(pid)
                continue
            if not str(pid or '').startswith('newznab-managed-'):
                validated_presets.append(p)
                continue
            if pid not in active_managed_newznab_ids:
                removed_preset_ids.add(pid)
                continue
            p["enabled"] = True
            opts["timeout"] = int(opts.get("timeout") or 8000)
            opts["services"] = ["aiostreams"]
            opts["resources"] = ["stream"]
            print(f"[AIOStreams Setup] ✓ Direct Newznab indexer active: {opts.get('name', pid)}", flush=True)
            validated_presets.append(p)
        elif ptype == "prowlarr":
            sources = opts.get("sources", [])
            if "torrent" in sources:
                if not any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
                    continue
                opts.setdefault("name", "Prowlarr Torrents")
                # Templates carry empty strings (no literals in source); fill
                # empties explicitly because setdefault no-ops on "" keys.
                if not opts.get("url"):
                    opts["url"] = PROWLARR_URL
                if not opts.get("prowlarrUrl"):
                    opts["prowlarrUrl"] = PROWLARR_URL
                if not opts.get("prowlarrApiKey"):
                    opts["prowlarrApiKey"] = PROWLARR_API_KEY
                opts["sources"] = ["torrent"]
                opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
                fallback_threshold = _prowlarr_fallback_threshold()
                if pid == "prowlarr-fallback" and fallback_threshold == 0:
                    removed_preset_ids.add(pid)
                    continue
                p["enabled"] = True
                # Roadie split: the main preset only queries aio-main
                # indexers; a sibling fallback preset (below) runs
                # sequentially only when Group 1 returned too few
                # cached streams. Tag-scoped presets must not carry an
                # indexers list (it would bypass tag filtering).
                if pid == "prowlarr-scraper" and fallback_threshold > 0:
                    opts["name"] = "Prowlarr Main"
                    opts["tags"] = "aio-main"
                    opts.pop("indexers", None)
                elif pid == "prowlarr-scraper":
                    opts.pop("tags", None)
                elif pid == "prowlarr-fallback" and fallback_threshold > 0:
                    opts.setdefault("name", "Prowlarr Fallback")
                    opts["tags"] = "aio-fallback"
                    opts.pop("indexers", None)
                print("[AIOStreams Setup] ✓ Prowlarr Torrents is active (dedicated to torrents).", flush=True)
                validated_presets.append(p)
                if pid == "prowlarr-scraper" and fallback_threshold > 0 \
                        and not any(x.get("instanceId") == "prowlarr-fallback" for x in validated_presets) \
                        and not any(isinstance(x, dict) and x.get("instanceId") == "prowlarr-fallback" for x in presets):
                    validated_presets.append({
                        "type": "prowlarr",
                        "instanceId": "prowlarr-fallback",
                        "enabled": True,
                        "options": {
                            "name": "Prowlarr Fallback",
                            "url": opts.get("url") or PROWLARR_URL,
                            "prowlarrUrl": opts.get("prowlarrUrl") or PROWLARR_URL,
                            "prowlarrApiKey": opts.get("prowlarrApiKey") or PROWLARR_API_KEY,
                            "sources": ["torrent"],
                            "tags": "aio-fallback",
                            "timeout": max(int(opts.get("timeout") or SCRAPER_TIMEOUT_MS), 6000),
                            "resources": ["stream"],
                            "mediaTypes": [],
                        },
                    })
                    print("[AIOStreams Setup] ✓ Prowlarr Fallback is active (sequential, below cached threshold).", flush=True)
            elif "usenet" in sources:
                is_u_enabled = os.environ.get("USENET_ENABLED", "false").lower() == "true" or bool(USENET_ENABLED)
                has_direct_newznab = any(p2.get("type") == "newznab" and p2.get("enabled") for p2 in presets)
                if not is_u_enabled:
                    if pid:
                        removed_preset_ids.add(pid)
                    continue
                if has_direct_newznab:
                    # Direct Newznab presets handle Usenet indexers ~60x faster.
                    # Move Usenet off Prowlarr to keep Prowlarr dedicated to torrents.
                    print("[AIOStreams Setup] Moving Usenet off Prowlarr onto direct Newznab presets for ~60x faster search.", flush=True)
                    if pid:
                        removed_preset_ids.add(pid)
                    continue
                p["enabled"] = True
                opts.setdefault("name", "Usenet (Prowlarr → AIOStreams)")
                if not opts.get("prowlarrUrl"):
                    opts["prowlarrUrl"] = PROWLARR_URL
                if not opts.get("prowlarrApiKey"):
                    opts["prowlarrApiKey"] = PROWLARR_API_KEY
                opts.setdefault("services", ["aiostreams"])
                opts.setdefault("sources", ["usenet"])
                opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
                validated_presets.append(p)
            else:
                validated_presets.append(p)
        elif ptype == "knaben":
            if not any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
                if pid:
                    removed_preset_ids.add(pid)
                continue
            p["enabled"] = True
            opts["name"] = "Knaben (Anime)"
            opts["mediaTypes"] = ["anime"]
            opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
            validated_presets.append(p)
        elif ptype == "stremthruTorz":
            if pid:
                removed_preset_ids.add(pid)
            continue
        elif ptype == "stremthruStore":
            # Superseded by the native library preset (same debrid-cloud
            # browsing, no companion container). Strip on sight.
            if pid:
                removed_preset_ids.add(pid)
            continue
        elif ptype == "library":
            # Native debrid-library browsing: select the configured debrid
            # services the library preset supports and serve all resources.
            compatible = {'alldebrid', 'debrider', 'debridlink', 'easydebrid',
                          'offcloud', 'premiumize', 'pikpak', 'realdebrid',
                          'torbox', 'torrin', 'nzbdav', 'altmount'}
            selected = [s['id'] for s in services
                        if s.get('enabled') and s.get('id') in compatible]
            if not selected:
                print("[AIOStreams Setup] ℹ️ Library preset has no configured debrid service; omitting.", flush=True)
                if pid:
                    removed_preset_ids.add(pid)
                continue
            opts["services"] = selected
            opts["resources"] = ["stream", "catalog", "meta"]
            try:
                opts["timeout"] = int(opts.get("timeout"))
            except (TypeError, ValueError):
                opts["timeout"] = 4000
            p["enabled"] = True
            print(f"[AIOStreams Setup] ✓ Library (Debrid Cloud) is online and active for: {', '.join(selected)}.", flush=True)
            validated_presets.append(p)
        elif ptype == "easynews-search":
            p["enabled"] = bool(EASYNEWS_USER and EASYNEWS_PASSWORD)
            # Direct EasyNews delivery owns this account.
            opts['services']=['easynews']
            opts['useMultipleInstances']=False
            opts['paginate']=False
            opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
            opts["services"] = ["easynews"]
            if p["enabled"]:
                print("[AIOStreams Setup] ✓ Easynews Search (Built-in) is active.", flush=True)
            else:
                print("[AIOStreams Setup] ℹ️ Easynews credentials not provided; preset disabled.", flush=True)
            validated_presets.append(p)
        elif ptype in ("anime-tosho-new", "tsukihime", "neko-bt"):
            compatible={'alldebrid','debrider','debridlink','easydebrid','offcloud','premiumize','pikpak','realdebrid','torbox','torrin'}
            selected=[s['id'] for s in services if s.get('enabled') and s['id'] in compatible]
            # The template is authoritative for the anime variant (see
            # _name_indicates_anime): the with-anime template turns the
            # presets on even with the flag off, and the without-anime
            # template turns them off when the flag is off. The anime
            # toggle keeps template and flag in agreement, so the two
            # never disagree in practice.
            anime_flag = (
                os.environ.get('ENABLE_ANIME_SOURCES', 'false').lower() == 'true'
                or _name_indicates_anime(os.environ.get('AIOMETADATA_TEMPLATE') or '')
                or is_anime_variant
            )
            anime_enabled = (
                anime_flag
                or (not is_usenet_only and bool(p.get("enabled", False)) and os.environ.get('ENABLE_ANIME_SOURCES', '').lower() != 'false'
                    and 'without-anime' not in (os.environ.get('AIOMETADATA_TEMPLATE') or '').lower())
            )
            p["enabled"] = bool(anime_enabled and selected)
            opts['services']=selected
            opts['mediaTypes']=['anime']
            opts['useMultipleInstances']=False
            opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
            validated_presets.append(p)
        elif ptype == "zilean":
            if not any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
                if pid:
                    removed_preset_ids.add(pid)
                continue
            opts["url"] = ZILEAN_URL
            opts["timeout"] = int(opts.get("timeout") or 2000)
            dmm_enabled = os.environ.get("ENABLE_DMM", "true").lower() != "false"
            if dmm_enabled and (not probe_services or reachable(f"{ZILEAN_URL}/dmm/filtered?query=ping", timeout=1.0)):
                p["enabled"] = True
                print("[AIOStreams Setup] ✓ Zilean DMM (Local) is online and active.", flush=True)
                validated_presets.append(p)
            else:
                p["enabled"] = False
                print("[AIOStreams Setup] ℹ️ Zilean is unreachable or DMM disabled; preset omitted.", flush=True)
                if pid:
                    removed_preset_ids.add(pid)
        elif ptype == "torznab":
            if not any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services):
                if pid:
                    removed_preset_ids.add(pid)
                continue
            opts["timeout"] = int(opts.get("timeout") or SCRAPER_TIMEOUT_MS)
            api_sub = opts.get("api") if isinstance(opts.get("api"), dict) else {}
            torznab_url = api_sub.get("url") or opts.get("url") or opts.get("torznabUrl")
            if not torznab_url:
                if pid:
                    removed_preset_ids.add(pid)
                continue
            api_key = api_sub.get("apiKey") or opts.get("apiKey") or ""
            opts["api"] = {
                "url": torznab_url,
                "apiKey": api_key,
            }
            opts["url"] = torznab_url
            opts["torznabUrl"] = torznab_url

            if probe_services and not reachable(torznab_url, timeout=1.0):
                print(f"[AIOStreams Setup] ℹ️ Torznab indexer {opts.get('name') or pid} is unreachable; preset omitted.", flush=True)
                if pid:
                    removed_preset_ids.add(pid)
                continue

            p["enabled"] = True
            print(f"[AIOStreams Setup] ✓ Torznab preset ({opts.get('name') or pid}) is online and active.", flush=True)
            validated_presets.append(p)
        elif ptype == "custom":
            # For custom addons, verify reachability before sending to AIOStreams.
            # AIOStreams fetches manifests on startup/save and rejects the entire profile
            # with USER_INVALID_CONFIG if any custom manifest cannot be retrieved.
            if pid == "aiometadata-local" or ("aiometadata" in pid):
                effective_aiom_manifest = aiometadata_manifest
                if not effective_aiom_manifest and is_configured_aiometadata_manifest(opts.get("manifestUrl")):
                    effective_aiom_manifest = str(opts.get("manifestUrl")).strip()
                if not effective_aiom_manifest:
                    effective_aiom_manifest = resolve_existing_aiometadata_manifest()
                if not effective_aiom_manifest:
                    print("[AIOStreams Setup] AIOMetadata has no saved profile; omitting its unconfigured manifest.", flush=True)
                    continue
                opts["manifestUrl"] = effective_aiom_manifest
                opts["resources"] = ["catalog", "meta"]
                # A brand-new profile manifest is cold-compiled by AIOMetadata
                # on first hit and can take well over a second; a single-shot
                # probe dropped the preset (and all 85 catalogs) on every
                # fresh apply. Retry with a sustained-outage window instead.
                try:
                    aiom_probe_attempts = max(1, min(60, int(os.environ.get("AIO_AIOMETADATA_PROBE_ATTEMPTS") or 30)))
                except (TypeError, ValueError):
                    aiom_probe_attempts = 30
                aiom_reachable = False
                for attempt in range(1, aiom_probe_attempts + 1):
                    if reachable(effective_aiom_manifest, timeout=2.0):
                        aiom_reachable = True
                        break
                    if attempt < aiom_probe_attempts:
                        time.sleep(2)
                if aiom_reachable:
                    p["enabled"] = True
                    print(f"[AIOStreams Setup] ✓ AIOMetadata (Local) is online and active: {effective_aiom_manifest}", flush=True)
                    validated_presets.append(p)
                else:
                    print(f"[AIOStreams Setup] ℹ️ AIOMetadata manifest not reachable ({effective_aiom_manifest}); omitting from active presets.", flush=True)
            elif pid == "subsense-local":
                # Superseded by BttrSubs; template-carried copies are stripped.
                removed_preset_ids.add(pid)
                continue
            elif pid == "bttrsubs-local":
                opts["manifestUrl"] = subtitle_url
                opts["resources"] = ["subtitles"]
                opts["timeout"] = 11000
                bttr_ok = bool(subtitle_url and (
                    reachable(subtitle_url, timeout=2.0)
                    or reachable(f"{BTTRSUBS_URL}/", timeout=2.0)
                ))
                if bttr_ok:
                    p["enabled"] = True
                    print(f"[AIOStreams Setup] ✓ BttrSubs (Local) is online and active.", flush=True)
                    validated_presets.append(p)
                elif not subtitle_url:
                    print(f"[AIOStreams Setup] ℹ️ BttrSubs is not configured yet; create a configuration at its /configure page and set BTTRSUBS_MANIFEST_URL. Omitting preset.", flush=True)
                    if pid:
                        removed_preset_ids.add(pid)
                else:
                    print(f"[AIOStreams Setup] ℹ️ BttrSubs manifest unreachable ({subtitle_url}); omitting from active presets.", flush=True)
                    if pid:
                        removed_preset_ids.add(pid)
            elif pid == "anime-kitsu-local":
                # anime-kitsu service removed (replaced by anime-meta); strip saved copies.
                removed_preset_ids.add(pid)
                continue
            elif pid == "anime-meta-local":
                opts["resources"] = ["catalog", "meta"]
                murl = opts.get("manifestUrl", "http://anime-meta:8080/manifest.json")
                if reachable(murl, timeout=1.0):
                    p["enabled"] = True
                    print(f"[AIOStreams Setup] ✓ Yomi Anime Meta (Local) is online and active.", flush=True)
                    validated_presets.append(p)
                else:
                    print(f"[AIOStreams Setup] ℹ️ Yomi Anime Meta not reachable; omitting from active presets.", flush=True)
            elif pid == "bento-anime" or "bento" in pid:
                # Bento removed; template-carried and saved-config copies are stripped.
                removed_preset_ids.add(pid)
                continue
            else:
                murl = opts.get("manifestUrl")
                if murl and reachable(murl, timeout=1.0):
                    print(f"[AIOStreams Setup] ✓ Custom addon '{pid}' ({murl}) is online and active.", flush=True)
                    validated_presets.append(p)
                else:
                    print(f"[AIOStreams Setup] ℹ️ Custom addon '{pid}' ({murl}) is unreachable; omitting from active presets.", flush=True)
        else:
            validated_presets.append(p)

    for p in presets:
        if p not in validated_presets and isinstance(p, dict):
            if p.get("instanceId"):
                removed_preset_ids.add(p["instanceId"])
            if p.get("type") and p.get("type") != "custom":
                removed_preset_ids.add(p["type"])

    validated_presets = [p for p in validated_presets if not is_deprecated_preset(p)]
    # Order Usenet presets first so NZB indexers are queried and resolved with priority
    usenet_presets = [p for p in validated_presets if p.get("type") == "newznab" or p.get("instanceId") == "prowlarr-usenet"]
    # Then the internal Yomi anime-meta addon: among matching-prefix meta
    # candidates it must win for mal:/kitsu:/anilist: so the rich Yomi meta
    # is used; AIOMetadata remains a fallback candidate. Catalog order
    # follows addon order too.
    meta_presets = [p for p in validated_presets if p.get("instanceId") == "anime-meta-local"]
    other_presets = [p for p in validated_presets if p not in usenet_presets and p not in meta_presets]
    validated_presets = usenet_presets + meta_presets + other_presets
    valid_preset_ids = {p.get("instanceId") for p in validated_presets if isinstance(p, dict) and p.get("instanceId")}
    valid_preset_types = {p.get("type") for p in validated_presets if isinstance(p, dict) and p.get("type")}

    config = dict(base_config)
    # Configure BuiltinProxy so internal Docker scraper streams
    # resolve and stream properly through AIOStreams over the single public port (3001)
    existing_proxy = base_config.get("proxy") if isinstance(base_config.get("proxy"), dict) else {}
    if existing_proxy.get("credentials") in ("admin:admin", "admin:", "", None):
        proxy_creds = f"admin:{ADDON_PASSWORD}" if ADDON_PASSWORD else "admin:admin"
    else:
        proxy_creds = existing_proxy.get("credentials") or (f"admin:{ADDON_PASSWORD}" if ADDON_PASSWORD else "admin:admin")

    target_proxy_url = BASE_URL or "http://aiostreams:3000"
    stale_proxy_urls = (
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://aiostreams:3000",
        "",
        None,
    )
    existing_proxy_id = existing_proxy.get("id") or "builtin"
    if existing_proxy_id == "builtin" and BASE_URL:
        proxy_url = BASE_URL
    elif existing_proxy.get("url") in stale_proxy_urls and BASE_URL:
        proxy_url = BASE_URL
    else:
        proxy_url = existing_proxy.get("url") or target_proxy_url

    proxy_host = urllib.parse.urlsplit(BASE_URL or "").hostname
    proxy_is_public = bool(
        proxy_host
        and proxy_host not in ("localhost", "127.0.0.1", "aiostreams")
        and "." in proxy_host
        and not proxy_host.endswith((".local", ".lan"))
    )
    config["proxy"] = {
        "id": existing_proxy.get("id") or "builtin",
        "enabled": proxy_is_public,
        "url": proxy_url,
        "credentials": proxy_creds,
        "proxiedServices": ["realdebrid", "premiumize", "alldebrid", "torbox", "debridlink", "easynews", "aiostreams", "none"]
    }

    config["addonName"] = "AIOStreams (All-Local Self-Hosted - Tamtaro SEL)"
    config["accessKey"] = os.environ.get("CONFIG_ACCESS_KEY") or ADDON_PASSWORD
    config["addonDescription"] = "Unified all-in-one local scraper & debrid super-addon powered by Tamtaro SEL sorting, Vidhin regexes, Seadex, Pictorium, and local containers."
    config["services"] = services
    config["presets"] = validated_presets

    # Clean and sanitize groups in user configuration. A template that
    # carries real groupings is user intent: preserve it (sanitized)
    # instead of overwriting with the Roadie sequential pair below.
    had_custom_groups = isinstance(base_config.get("groups"), dict) \
        and bool(base_config["groups"].get("groupings"))
    if "groups" in config and isinstance(config["groups"], dict):
        groupings = config["groups"].get("groupings")
        if isinstance(groupings, list):
            def is_removed_addon(addon):
                if not addon:
                    return True
                addon_str = str(addon)
                addon_lower = addon_str.lower()
                for target in DEPRECATED_PRESET_TARGETS:
                    if target in addon_lower:
                        return True
                if addon_str in removed_preset_ids:
                    return True
                if valid_preset_ids and (addon_str not in valid_preset_ids and addon_str not in valid_preset_types):
                    return True
                return False

            updated_groupings = []
            for g in groupings:
                if not isinstance(g, dict):
                    continue
                addons = g.get("addons")
                if isinstance(addons, list):
                    remapped_addons = [renamed_preset_ids.get(a, a) if isinstance(a, str) else a for a in addons]
                    filtered_addons = [a for a in remapped_addons if not is_removed_addon(a)]
                    g["addons"] = filtered_addons
                    if not filtered_addons:
                        continue
                else:
                    continue
                updated_groupings.append(g)

            config["groups"]["groupings"] = updated_groupings
            if not updated_groupings:
                config["groups"]["enabled"] = False
        else:
            config["groups"]["groupings"] = []
            config["groups"]["enabled"] = False
    elif "groups" in config and not isinstance(config["groups"], dict):
        config.pop("groups", None)

    # Roadie sequential groups: prowlarr-fallback runs only when the
    # first group produced fewer cached streams than the threshold.
    # dynamicAddonFetching must be off or AIOStreams never reaches the
    # groups branch (fetcher checks it first). Unassigned presets are
    # folded into Group 1 by AIOStreams itself.
    fallback_threshold = _prowlarr_fallback_threshold()
    if (not had_custom_groups and fallback_threshold > 0
            and "prowlarr-scraper" in valid_preset_ids
            and "prowlarr-fallback" in valid_preset_ids):
        config["groups"] = {
            "enabled": True,
            "behaviour": "sequential",
            "onConditionFailure": "stop",
            "groupings": [
                {"addons": ["prowlarr-scraper"], "condition": "true"},
                {"addons": ["prowlarr-fallback"],
                 "condition": f"count(cached(totalStreams)) < {fallback_threshold}"},
            ],
        }
        daf = dict(config.get("dynamicAddonFetching") or {})
        daf["enabled"] = False
        config["dynamicAddonFetching"] = daf
        print(f"[AIOStreams Setup] ✓ Sequential Prowlarr groups active (fallback below {fallback_threshold} cached).", flush=True)

    # Sanitize formatter to ensure compliance with AIOStreams schema
    if "formatter" in config and isinstance(config["formatter"], dict):
        f = config["formatter"]
        if "definition" in f and "definitions" not in f:
            f["definitions"] = {"custom": f.pop("definition")}
        elif "definitions" in f and isinstance(f["definitions"], dict) and "custom" in f["definitions"]:
            pass
        elif f.get("id") != "custom":
            pass
        else:
            f["id"] = "tamtaro"
            f.pop("definitions", None)
            f.pop("definition", None)

    # Ensure Tamtaro SEL & Regex URLs are present and verified
    config["syncedExcludedRegexUrls"] = ["https://raw.githubusercontent.com/Tam-Taro/SEL-Filtering-and-Sorting/refs/heads/main/AIOStreams-SyncedURLs/Tamtaro-synced-excluded-regex.json"]
    config["syncedRankedRegexUrls"] = ["https://raw.githubusercontent.com/Vidhin05/Releases-Regex/main/English/regexes.json"]
    config["syncedPreferredStreamExpressionUrls"] = ["https://raw.githubusercontent.com/Tam-Taro/SEL-Filtering-and-Sorting/refs/heads/main/AIOStreams-SyncedURLs/Tamtaro-synced-PSEs.json"]
    config["syncedExcludedStreamExpressionUrls"] = ["https://raw.githubusercontent.com/Tam-Taro/SEL-Filtering-and-Sorting/refs/heads/main/AIOStreams-SyncedURLs/Tamtaro-synced-ESEs-standard.json"]
    config["syncedRankedStreamExpressionUrls"] = ["https://raw.githubusercontent.com/Vidhin05/Releases-Regex/main/English/expressions.json"]
    config["enableSeadex"] = True

    # Activate AIOStreams upstream features
    # Pre-cache the next episode with the upstream default selector:
    # open uncached results, but only when no cached result exists
    # (at most 2 opened, once per episode per day). The previous empty
    # selector ("[]") fetched the next episode's results but never
    # opened any of them, so the portal toggle never started a
    # download. precacheCondition / alwaysPrecache are not current
    # upstream keys, so they stay removed.
    config["precacheNextEpisode"] = os.environ.get('AIO_PRECACHE_NEXT_EPISODE','false').strip().lower() == 'true'
    config["precacheSelector"] = "count(cached(streams)) == 0 ? uncached(streams) : []"
    config.pop('precacheCondition',None)
    config.pop('alwaysPrecache',None)

    # Tier 2 playback controls: portal env vars -> upstream keys
    # (aiostreams.org/configuration/options; packages/core/src/db/schemas.ts).
    # Each value is validated by the portal on save; the builder treats
    # a missing/invalid value as its documented default.
    def _positive_int(value, default):
        try:
            parsed = int(str(value).strip())
        except (TypeError, ValueError):
            return default
        return parsed if parsed >= 1 else default

    # Auto-remove downloads: delete the torrent/NZB from the debrid
    # service after AIOStreams creates a playback link.
    config["autoRemoveDownloads"] = os.environ.get('AIO_AUTO_REMOVE_DOWNLOADS','false').strip().lower() == 'true'
    # Preload streams: open the top results in the background once the
    # list is ready. No selector is written, so upstream uses its
    # default (the first two: slice(streams, 0, 2)). A template-provided
    # selector is kept: only the enabled flag is overridden.
    preload = dict(config.get("preloadStreams") or {})
    preload["enabled"] = os.environ.get('AIO_PRELOAD_STREAMS','false').strip().lower() == 'true'
    config["preloadStreams"] = preload
    # Auto-play: 'off' disables the binge group; otherwise the method
    # picks the next episode's stream. Attributes are left unset so
    # upstream uses its defaults (resolution, quality, releaseGroup)
    # unless the template provides them.
    autoplay_method = os.environ.get('AIO_AUTOPLAY_METHOD','matchingFile').strip()
    if autoplay_method not in ('matchingFile', 'matchingIndex', 'firstFile', 'off'):
        autoplay_method = 'matchingFile'
    autoplay = dict(config.get("autoPlay") or {})
    autoplay["enabled"] = autoplay_method != 'off'
    if autoplay_method != 'off':
        autoplay["method"] = autoplay_method
    config["autoPlay"] = autoplay
    # Are You Still There: stop auto-playing the next episode after
    # this many episodes watched within the cooldown window. Defaults
    # are the upstream ones (3 episodes, 60 minutes).
    ayst = dict(config.get("areYouStillThere") or {})
    ayst["enabled"] = os.environ.get('AIO_ARE_YOU_STILL_THERE','false').strip().lower() == 'true'
    ayst["episodesBeforeCheck"] = _positive_int(os.environ.get('AIO_AYST_EPISODES', '3'), 3)
    ayst["cooldownMinutes"] = _positive_int(os.environ.get('AIO_AYST_COOLDOWN_MINUTES', '60'), 60)
    config["areYouStillThere"] = ayst
    # Result limits: only written when a limit is set; otherwise the
    # key is left alone so upstream stays uncapped (its default).
    # Failover only sees the results left after limits. A template's
    # other limit keys (e.g. mode) are preserved.
    limits = dict(config.get("resultLimits") or {})
    global_limit = _positive_int(os.environ.get('AIO_RESULT_LIMIT_GLOBAL', ''), None)
    resolution_limit = _positive_int(os.environ.get('AIO_RESULT_LIMIT_RESOLUTION', ''), None)
    if global_limit is not None:
        limits["global"] = global_limit
    if resolution_limit is not None:
        limits["resolution"] = resolution_limit
    if limits:
        config["resultLimits"] = limits
    # Preferred resolution: move the selected resolution to the front
    # of the template's list; the rest keep their order. The default
    # (2160p) matches the template order, so a fresh install is
    # unchanged. Full sort-key editing stays in AIOStreams'
    # Configure page.
    preferred = os.environ.get('AIO_PREFERRED_RESOLUTION','2160p').strip()
    if preferred in ('2160p', '1440p', '1080p', '720p'):
        resolutions = config.get("preferredResolutions")
        if isinstance(resolutions, list) and preferred in resolutions:
            config["preferredResolutions"] = [preferred] + [r for r in resolutions if r != preferred]
    has_debrid_active = any(s.get('enabled') and s.get('id') not in ('aiostreams', 'easynews') for s in services)
    if not has_debrid_active and usenet_active:
        config.setdefault("cacheAndPlay", {"enabled": True, "streamTypes": ["usenet"]})
    else:
        config.setdefault("cacheAndPlay", {"enabled": True, "streamTypes": ["torrent", "usenet"]})
    enable_remuxdb = os.environ.get("ENABLE_REMUXDB", "true").lower() != "false"
    config["remuxDb"] = {"enabled": enable_remuxdb}
    config.setdefault("titleMatching", {"enabled": True, "mode": "contains", "similarityThreshold": 0.85})
    config.setdefault("seasonEpisodeMatching", {"enabled": True, "strict": False})
    config.setdefault("episodeTitleMatching", {"enabled": True, "similarityThreshold": 0.8})
    config.setdefault("yearMatching", {"enabled": True, "tolerance": 1})
    config.setdefault("languageInference", {"enabled": True, "sources": ["title", "episodeTitle"]})
    if not has_debrid_active and usenet_active:
        config.setdefault("failover", {
            "enabled": True,
            "contentTypes": ["usenet"],
            "allowCrossType": False,
            "maxAttempts": 3,
            "includeExternalFailover": True,
            "precacheFailover": True,
        })
    else:
        config.setdefault("failover", {
            "enabled": True,
            "contentTypes": ["debrid", "usenet"],
            "allowCrossType": True,
            "maxAttempts": 3,
            "includeExternalFailover": True,
            "precacheFailover": True,
        })
    if "deduplicator" in config and isinstance(config["deduplicator"], dict):
        config["deduplicator"].setdefault("merge", {
            "enabled": True,
            "failoverVariants": True,
            "fields": ["languages", "seadex", "library", "subtitles", "sizes", "idMatched"],
        })

    # Ensure preferredStreamTypes prioritizes Usenet streams ahead of Debrid for playback stability
    config["preferredStreamTypes"] = ["usenet", "stremio-usenet", "debrid"]

    if "sortCriteria" in config and isinstance(config["sortCriteria"], dict):
        glob_sort = config["sortCriteria"].get("global", [])
        if isinstance(glob_sort, list):
            has_library = any(item.get("key") == "library" for item in glob_sort if isinstance(item, dict))
            if not has_library:
                cached_idx = -1
                for i, item in enumerate(glob_sort):
                    if isinstance(item, dict) and item.get("key") == "cached":
                        cached_idx = i
                        break
                library_entry = {"key": "library", "direction": "desc"}
                if cached_idx >= 0:
                    glob_sort.insert(cached_idx + 1, library_entry)
                else:
                    glob_sort.insert(0, library_entry)

            has_stream_type = any(item.get("key") == "streamType" for item in glob_sort if isinstance(item, dict))
            if not has_stream_type:
                ref_idx = -1
                for i, item in enumerate(glob_sort):
                    if isinstance(item, dict) and item.get("key") in ("library", "cached"):
                        ref_idx = i
                stream_type_entry = {"key": "streamType", "direction": "desc"}
                if ref_idx >= 0:
                    glob_sort.insert(ref_idx + 1, stream_type_entry)
                else:
                    glob_sort.insert(0, stream_type_entry)
            config["sortCriteria"]["global"] = glob_sort

    # Inject metadata API keys into AIOStreams user configuration
    global TMDB_API_KEY, TVDB_API_KEY
    if not (TMDB_API_KEY and TVDB_API_KEY):
        load_env_file()
        TMDB_API_KEY = os.environ.get("TMDB_API_KEY", TMDB_API_KEY)
        TVDB_API_KEY = os.environ.get("TVDB_API_KEY", TVDB_API_KEY)

    if TMDB_API_KEY:
        config["tmdbApiKey"] = TMDB_API_KEY
        for feature in ('titleMatching', 'yearMatching'):
            if isinstance(config.get(feature), dict):
                config[feature]['enabled'] = True
            else:
                config[feature] = {'enabled': True}
    else:
        config["precacheNextEpisode"] = False
        for feature in ('titleMatching','yearMatching','digitalReleaseFilter'):
            if isinstance(config.get(feature),dict):
                config[feature]['enabled']=False
        if isinstance(config.get('bitrate'),dict):
            config['bitrate']['useMetadataRuntime']=False

    # Route the saved RPDB key to AIOStreams poster service so catalogs
    # use rated posters instead of defaults. Only when a key is present;
    # never write an empty key. usePosterRedirectApi keeps poster lookups
    # lazy (links point at AIOStreams, resolved when shown) instead of
    # resolving every poster while the catalog is built.
    rpdb_key = (os.environ.get("RPDB_API_KEY") or RPDB_API_KEY or "").strip()
    if rpdb_key:
        config["posterService"] = "rpdb"
        config["rpdbApiKey"] = rpdb_key
        config["usePosterRedirectApi"] = True

    # Probe 2 candidates concurrently on stream failover for rapid fallback recovery
    if isinstance(config.get('failover'),dict):
        config['failover']['parallel']=2
        # Pre-cache failover: also apply failover while background
        # pre-caching the next episode. Upstream default is false
        # (packages/core/src/db/schemas.ts: precacheFailover, "Default
        # false"); the portal checkbox defaults off, so a fresh install
        # is unchanged. Parallel cap (2) and maxAttempts (3) are untouched.
        config['failover']['precacheFailover'] = os.environ.get('AIO_PRECACHE_FAILOVER','false').strip().lower() == 'true'

    # Sync user player preferences (audio and subtitle languages)
    prefs_path = os.path.join(os.environ.get("WEB_ROOT", "."), "data", "player_preferences.json")
    if not os.path.isfile(prefs_path):
        prefs_path = os.path.join("data", "player_preferences.json")
    if os.path.isfile(prefs_path):
        try:
            with open(prefs_path, "r", encoding="utf-8") as pf:
                prefs_data = json.load(pf)
                user_audio = prefs_data.get("audioLanguage") or prefs_data.get("audio_language")
                aiostreams_lang_map = {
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
                    "multi": "Multi", "original": "Original", "unknown": "Unknown"
                }
                if user_audio and isinstance(user_audio, str):
                    matched_audio = aiostreams_lang_map.get(user_audio.strip().lower())
                    if matched_audio:
                        config["preferredLanguages"] = [matched_audio]
                # Subtitle language intentionally not merged: AIOStreams
                # v2.39.x userData has no such field (unknown keys are
                # stripped on PUT); subtitle prefs stay portal-local.
        except Exception:
            pass

    # TVDB is consumed by AIOMetadata. Do not make AIOStreams registration
    # depend on an optional TVDB endpoint or key being reachable.

    return config

def get_aiostreams_auth_headers(base_url=None):
    target = (base_url or AIOSTREAMS_URL).rstrip("/")
    auth_bytes = f"admin:{ADDON_PASSWORD}".encode("utf-8")
    headers = {
        "Authorization": f"Basic {base64.b64encode(auth_bytes).decode('ascii')}",
        "Content-Type": "application/json"
    }
    try:
        login_url = f"{target}/api/v1/auth/login"
        login_payload = json.dumps({"username": "admin", "password": ADDON_PASSWORD}).encode("utf-8")
        req = urllib.request.Request(login_url, data=login_payload, headers={"Content-Type": "application/json"})
        with _NO_REDIRECT_OPENER.open(req, timeout=5) as resp:
            set_cookies = resp.headers.get_all("Set-Cookie") or [resp.headers.get("Set-Cookie")]
            cookie_parts = [c.split(";")[0] for c in set_cookies if c]
            if cookie_parts:
                headers["Cookie"] = "; ".join(cookie_parts)
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ValueError):
        pass
    return headers

def aiostreams_profile_headers(uuid, password):
    encoded = base64.b64encode(f"{uuid}:{password}".encode()).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}


def _people_registry_path():
    for candidate in ("/data/aiostreams/people_registry.json", "/data/people_registry.json",
                      "data/aiostreams/people_registry.json", "data/people_registry.json"):
        if os.path.exists(candidate):
            return candidate
    return None


def _repair_people_after_rotation(previous_password):
    """Rotate every registered person's child config after a stack password change.

    Children are created with the stack password and embed it in
    parentConfig, so a main-profile rotation orphans them twice over:
    their own profile password and the parent password inside their
    config. Best-effort per person; never raises into apply.
    """
    path = _people_registry_path()
    if not path:
        return
    try:
        with open(path, encoding="utf-8") as handle:
            registry = json.load(handle)
    except Exception as exc:
        print(f"[AIOStreams Setup] WARNING: people registry unreadable ({exc}); skipping child password repair.", flush=True)
        return
    people = [e for e in registry.get("people", []) if isinstance(e, dict) and e.get("uuid")]
    if not people:
        return
    # AIOStreams gates every config write on config.accessKey matching the
    # server-side config access key, which migrates to the current
    # ADDON_PASSWORD when the controller recreates aiostreams ahead of this
    # bootstrap — before the main profile's stored config is rewritten
    # (that happens later in setup_aiostreams_default_user). Child PUTs are
    # also validated against the MERGED config, whose accessKey is inherited
    # from the parent's stored config, so both gates fail until the main
    # config carries the new accessKey. Re-PUT it here (best-effort: where
    # aiostreams was not recreated the server key is still the previous
    # password, this PUT is rejected, and the per-child previous-password
    # attempts below still apply).
    main_uuid = os.environ.get("DEFAULT_AIO_UUID")
    if main_uuid:
        try:
            main_headers = aiostreams_profile_headers(main_uuid, ADDON_PASSWORD)
            fetched_main = make_request(f"{AIOSTREAMS_URL}/api/v1/user?raw=true", headers=main_headers)
            main_data = fetched_main.get("data") if isinstance(fetched_main, dict) else None
            main_config = main_data.get("userData") if isinstance(main_data, dict) else None
            if main_config is None and isinstance(fetched_main, dict):
                main_config = fetched_main.get("userData")
            if isinstance(main_config, dict):
                main_config["accessKey"] = ADDON_PASSWORD
                main_updated = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="PUT",
                                            headers=main_headers, data={"config": main_config})
                if not (isinstance(main_updated, dict) and main_updated.get("success")):
                    print("[AIOStreams Setup] WARNING: could not refresh main profile accessKey for child password repair; continuing.", flush=True)
            else:
                print("[AIOStreams Setup] WARNING: could not load main profile for child password repair; continuing.", flush=True)
        except Exception as exc:
            print(f"[AIOStreams Setup] WARNING: main profile accessKey refresh failed: {exc}; continuing.", flush=True)
    def _save_people_registry():
        try:
            directory = os.path.dirname(path) or "."
            fd, pending = tempfile.mkstemp(prefix=".people-registry-", dir=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(registry, handle, indent=2, sort_keys=True)
                handle.write("\n")
            try:
                os.chmod(pending, 0o600)
            except OSError:
                pass
            os.replace(pending, path)
            return True
        except Exception as exc:
            print(f"[AIOStreams Setup] WARNING: could not persist repaired people registry: {exc}", flush=True)
            return False

    for entry in people:
        child_uuid = entry["uuid"]
        try:
            time.sleep(1.2)
            prev_headers = aiostreams_profile_headers(child_uuid, previous_password)
            fetched = make_request(f"{AIOSTREAMS_URL}/api/v1/user?raw=true", headers=prev_headers)
            data = fetched.get("data") if isinstance(fetched, dict) else None
            config = data.get("userData") if isinstance(data, dict) else None
            if config is None and isinstance(fetched, dict):
                config = fetched.get("userData")
            if not isinstance(config, dict):
                print(f"[AIOStreams Setup] WARNING: could not load person {entry.get('id')} for password repair; skipping.", flush=True)
                continue
            rotated = make_request(f"{AIOSTREAMS_URL}/api/v1/user/password", method="POST",
                                   headers=prev_headers, data={"newPassword": ADDON_PASSWORD})
            token = (rotated or {}).get("data", {}).get("encryptedPassword") if isinstance(rotated, dict) else None
            if not isinstance(rotated, dict) or not rotated.get("success") or not token:
                print(f"[AIOStreams Setup] WARNING: could not rotate person {entry.get('id')}; skipping.", flush=True)
                continue
            # Persist the rotated token immediately so a failed PUT below
            # cannot leave a stale encryptedPassword on disk (401 lockout).
            entry["encryptedPassword"] = token
            _save_people_registry()
            parent = config.get("parentConfig")
            if isinstance(parent, dict):
                parent["password"] = ADDON_PASSWORD
            # config.accessKey must match AIOStreams' server-side config
            # access key (refreshed onto the main profile above, since the
            # merged-config validation inherits the parent's stored
            # accessKey); the previous-password candidate covers runs where
            # aiostreams was not recreated and the server key is still the
            # previous password. Raw GETs omit accessKey, so set it
            # explicitly.
            new_headers = aiostreams_profile_headers(child_uuid, ADDON_PASSWORD)
            updated = {}
            for round_no in range(2):
                for access_key in (previous_password, ADDON_PASSWORD):
                    config["accessKey"] = access_key
                    updated = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="PUT",
                                           headers=new_headers, data={"config": config})
                    if isinstance(updated, dict) and updated.get("success"):
                        break
                if isinstance(updated, dict) and updated.get("success"):
                    break
                if round_no == 0:
                    # A full apply lands unlock + repair + section writes
                    # together and exhausts AIOStreams' burst budget on
                    # /api/v1/user; the identical PUT succeeds standalone
                    # (proven live). Pause so the rate window can slide,
                    # then retry both accessKey candidates once.
                    time.sleep(30)
            if not isinstance(updated, dict) or not updated.get("success"):
                detail = ""
                if isinstance(updated, dict):
                    message = str(updated.get("message") or "")[:200]
                    for secret in (previous_password, ADDON_PASSWORD):
                        if secret:
                            message = message.replace(secret, "***")
                    detail = f" error={updated.get('error')} message={message}"
                print(f"[AIOStreams Setup] WARNING: could not update person {entry.get('id')} parent password; skipping.{detail}", flush=True)
                continue
            aiometadata_uuid = entry.get("aiometadataProfileUuid")
            if aiometadata_uuid:
                quoted_aiom_uuid = urllib.parse.quote(str(aiometadata_uuid), safe="")
                reset_res = make_request(
                    f"{AIOMETADATA_URL}/api/admin/users/{quoted_aiom_uuid}/reset-password",
                    method="POST", headers={"X-Admin-Key": SECRET_KEY},
                    data={"newPassword": ADDON_PASSWORD})
                if not isinstance(reset_res, dict) or not reset_res.get("success"):
                    err_detail = reset_res.get("error") if isinstance(reset_res, dict) else reset_res
                    print(f"[AIOStreams Setup] WARNING: could not reset AIOMetadata password for person {entry.get('id')}: {err_detail}", flush=True)
                    continue
            print(f"[AIOStreams Setup] ✓ Repaired person {entry.get('id')} after password rotation.", flush=True)
        except Exception as exc:
            print(f"[AIOStreams Setup] WARNING: person {entry.get('id')} password repair failed: {exc}", flush=True)


def unlock_aiostreams_profile(uuid, encrypted_password):
    endpoint = f"{AIOSTREAMS_URL}/api/v1/user"
    previous = os.environ.get("AIO_PASSWORD_PREVIOUS")
    candidates = dict.fromkeys(filter(None, (ADDON_PASSWORD, previous)))
    for password in candidates:
        headers = aiostreams_profile_headers(uuid, password)
        response = make_request(endpoint, headers=headers)
        if not isinstance(response, dict) or not response.get("success"):
            continue
        if not previous:
            return password, encrypted_password
        rotated_here = False
        if password != ADDON_PASSWORD:
            response = make_request(endpoint + "/password", method="POST", headers=headers,
                                    data={"newPassword": ADDON_PASSWORD})
            if not isinstance(response, dict) or not response.get("success"):
                raise RuntimeError("AIOStreams could not change the saved profile password")
            rotated_here = True
        token = (response.get("data") or {}).get("encryptedPassword")
        if not token:
            raise RuntimeError("AIOStreams did not return an updated profile link")
        if rotated_here:
            _repair_people_after_rotation(password)
        return ADDON_PASSWORD, token
    raise RuntimeError("AIOStreams could not unlock the saved profile")


def is_configured_aiometadata_manifest(manifest_url):
    """True when manifest_url points to a saved AIOMetadata profile, not the bare placeholder."""
    url = str(manifest_url or "").strip()
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    return parsed.path.rstrip("/") != "/manifest.json"


def resolve_existing_aiometadata_manifest(saved_user_data=None):
    """Resolve an already-configured AIOMetadata manifest without re-running full setup.

    Prefers the existing AIOStreams user config's aiometadata-local preset URL
    (preserving any personalized/compressed path), then falls back to
    AIOMETADATA_PROFILE_UUID with AIOMETADATA_URL / AIOMETADATA_HOST.
    """
    if isinstance(saved_user_data, dict):
        for preset in saved_user_data.get("presets") or ():
            if not isinstance(preset, dict):
                continue
            pid = str(preset.get("instanceId") or "").lower()
            if pid == "aiometadata-local" or "aiometadata" in pid:
                opts = preset.get("options") if isinstance(preset.get("options"), dict) else {}
                manifest_url = str(opts.get("manifestUrl") or "").strip()
                if is_configured_aiometadata_manifest(manifest_url):
                    return manifest_url

    profile_uuid = (os.environ.get("AIOMETADATA_PROFILE_UUID") or "").strip()
    if profile_uuid:
        aiom_base = (
            os.environ.get("AIOMETADATA_URL")
            or AIOMETADATA_URL
            or os.environ.get("AIOMETADATA_HOST")
            or AIOMETADATA_HOST
        ).rstrip("/")
        if aiom_base:
            return f"{aiom_base}/stremio/{urllib.parse.quote(profile_uuid, safe='')}/manifest.json"
    return None


def fetch_aiostreams_user_data(headers):
    """Fetch raw saved AIOStreams userData so player profiles and configured addons are preserved."""
    response = make_request(f"{AIOSTREAMS_URL}/api/v1/user?raw=true", headers=headers)
    saved = (response.get("data") or {}).get("userData") if isinstance(response, dict) else None
    if not isinstance(saved, dict) or response.get("success") is not True:
        raise RuntimeError("Could not read existing player profiles; refusing to overwrite configuration")
    return saved


def preserve_player_users(config, headers, saved=None):
    """Setup changes providers, not the owner's player profiles or invite links."""
    if saved is None:
        saved = fetch_aiostreams_user_data(headers)
    if "jellyfin" in saved:
        config["jellyfin"] = saved["jellyfin"]
    if "profiles" in saved:
        config["profiles"] = saved["profiles"]
    return config


def auto_configure_bttrsubs(uuid, profile_password):
    """Auto-generate a BttrSubs manifest URL via /configure when credentials are present."""
    existing = (os.environ.get("BTTRSUBS_MANIFEST_URL") or "").strip()
    if existing:
        return existing
    if not uuid or not profile_password:
        return None
    bttr_base = None
    bttr_candidates = [BTTRSUBS_URL]
    fb_bttr = get_service_fallback_url(BTTRSUBS_URL)
    if fb_bttr and fb_bttr not in bttr_candidates:
        bttr_candidates.append(fb_bttr)
    for attempt in range(4):
        for cand in bttr_candidates:
            if is_url_reachable(f"{cand}/", timeout=2.0):
                bttr_base = cand.rstrip("/")
                break
        if bttr_base:
            break
        if attempt < 3:
            time.sleep(2.0)
    if not bttr_base:
        return None
    parsed_bttr = urllib.parse.urlsplit(bttr_base)
    if parsed_bttr.scheme.lower() not in ("http", "https") or not parsed_bttr.hostname:
        return None
    try:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirectHandler())
        addon_password = os.environ.get("ADDON_PASSWORD") or ADDON_PASSWORD
        if addon_password:
            login_body = urllib.parse.urlencode({"password": addon_password, "next": "/configure"}).encode("utf-8")
            login_req = urllib.request.Request(
                f"{bttr_base}/login",
                data=login_body,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                method="POST",
            )
            try:
                with opener.open(login_req, timeout=5) as resp:
                    if resp.status >= 400:
                        return None
            except urllib.error.HTTPError as e:
                if e.code not in (302, 303):
                    return None
                try:
                    e.close()
                except Exception:
                    pass
        def _create(payload):
            cfg_req = urllib.request.Request(
                f"{bttr_base}/configure",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            with opener.open(cfg_req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return (data.get("manifestUrl") or "").strip() if isinstance(data, dict) else ""

        # Enriched payload mirroring the /configure wizard's own POST body
        # (verified live against BttrSubs: field names and the "English Dub" /
        # "English Subtitles" chip values are the server's ConfigureInput).
        enriched = {
            "aiostreamsAddress": AIOSTREAMS_URL,
            "aiostreamsId": uuid,
            "aiostreamsPassword": profile_password,
            "languages": ["English Dub", "English Subtitles"],
            "subsource": (os.environ.get("SUBSOURCE_API_KEY") or "").strip(),
            "subdl": (os.environ.get("SUBDL_API_KEY") or "").strip(),
            "wyzie": (os.environ.get("WYZIE_API_KEY") or "").strip(),
            "opensubtitles": bool((os.environ.get("OPENSUBTITLES_API_KEY") or "").strip()),
            "thesubtitledb": True,
            "gestdown": True,
        }
        try:
            manifest_url = _create(enriched)
        except Exception:
            manifest_url = ""
        if not manifest_url:
            # Server rejected the enriched shape (e.g. a future BttrSubs
            # version tightened validation): retry minimal before giving up
            # to manual configuration.
            manifest_url = _create({
                "aiostreamsAddress": AIOSTREAMS_URL,
                "aiostreamsId": uuid,
                "aiostreamsPassword": profile_password,
                "languages": ["English"],
                "opensubtitles": enriched["opensubtitles"],
            })
        if manifest_url:
            return manifest_url
    except Exception as e:
        print(f"[AIOStreams Setup] ℹ️ BttrSubs auto-configuration skipped ({e}); configure manually at /configure.", flush=True)
    return None


def _install_record_paths():
    return [
        os.path.join(DATA_AIOSTREAMS, "aiostreams_install.json"),
        "/data/aiostreams_install.json",
        "/data/aiostreams/aiostreams_install.json",
    ]


def _extract_profiles_list(response):
    if isinstance(response, list):
        return response
    if not isinstance(response, dict):
        return []
    d_val = response.get("data")
    if isinstance(d_val, dict):
        return d_val.get("profiles", [])
    return d_val if isinstance(d_val, list) else []


def _discover_aiostreams_user(auth_headers):
    for candidate in _install_record_paths():
        if not os.path.isfile(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                cdata = json.load(f)
            enc_cand = cdata.get("encrypted_password") or cdata.get("encryptedPassword")
            if cdata.get("uuid") and enc_cand:
                return cdata.get("uuid"), enc_cand
        except (OSError, ValueError, TypeError):
            pass

    existing_profiles = make_request(f"{AIOSTREAMS_URL}/api/v1/profiles", headers=auth_headers)
    for p in _extract_profiles_list(existing_profiles):
        if isinstance(p, dict) and p.get("uuid"):
            return p.get("uuid"), None
    return None, None


def _create_aiostreams_user(auth_headers, aiometadata_manifest, profile_password):
    effective_manifest = aiometadata_manifest or resolve_existing_aiometadata_manifest()
    config = build_default_config(aiometadata_manifest=effective_manifest)
    create_payload = {"config": config, "password": profile_password}

    res = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="POST", data=create_payload, headers=auth_headers)
    if isinstance(res, dict) and res.get("success") and isinstance(res.get("data"), dict):
        uuid = res["data"].get("uuid")
        enc = res["data"].get("encryptedPassword") or res["data"].get("encrypted_password")
        print("[AIOStreams Setup] ✓ Default user configuration registered successfully!", flush=True)
        print(f"[AIOStreams Setup]   UUID: {uuid}", flush=True)
        return uuid, enc

    err = res.get("message", res) if isinstance(res, dict) else res
    print(f"[AIOStreams Setup] Note registering default user: {err}. Attempting fallback registration with standard tamtaro formatter...", flush=True)
    config["formatter"] = {"id": "tamtaro"}
    create_payload["config"] = config
    res2 = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="POST", data=create_payload, headers=auth_headers)
    if isinstance(res2, dict) and res2.get("success") and isinstance(res2.get("data"), dict):
        uuid = res2["data"].get("uuid")
        enc = res2["data"].get("encryptedPassword") or res2["data"].get("encrypted_password")
        print("[AIOStreams Setup] ✓ Fallback user configuration registered successfully!", flush=True)
        print(f"[AIOStreams Setup]   UUID: {uuid}", flush=True)
        return uuid, enc
    print(f"[AIOStreams Setup] ⚠️ User registration failed: {res2}", flush=True)
    return None, None


def _update_existing_aiostreams_user(uuid, encrypted_password, aiometadata_manifest):
    try:
        print("[AIOStreams Setup] Updating existing user configuration with 20s scraper timeouts and service keys...", flush=True)
        profile_password, encrypted_password = unlock_aiostreams_profile(uuid, encrypted_password)
        u_headers = aiostreams_profile_headers(uuid, profile_password)
        saved_user_data = fetch_aiostreams_user_data(u_headers)
        effective_manifest = aiometadata_manifest or resolve_existing_aiometadata_manifest(saved_user_data)
        config = build_default_config(aiometadata_manifest=effective_manifest)
        config = preserve_player_users(config, u_headers, saved=saved_user_data)
        u_res = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="PUT", data={"config": config}, headers=u_headers)
        if isinstance(u_res, dict) and u_res.get("success"):
            print("[AIOStreams Setup] ✓ User configuration successfully updated with 20s timeouts!", flush=True)
            return profile_password, encrypted_password, True
        print(f"[AIOStreams Setup] Note on updating user config: {u_res}", flush=True)
        return profile_password, encrypted_password, False
    except Exception as e:
        print(f"[AIOStreams Setup] Note updating existing user: {e}", flush=True)
        return ADDON_PASSWORD, encrypted_password, False


def _ensure_local_profile_alias(uuid, profile_password, auth_headers):
    existing_profiles = make_request(f"{AIOSTREAMS_URL}/api/v1/profiles", headers=auth_headers)
    prof_id = None
    current_alias = None
    for p in _extract_profiles_list(existing_profiles):
        if isinstance(p, dict) and p.get("uuid") == uuid:
            prof_id = p.get("id")
            current_alias = p.get("alias")
            break

    if not prof_id:
        profile_payload = {
            "uuid": uuid,
            "password": profile_password,
            "label": "All-Local Default"
        }
        p_res = make_request(f"{AIOSTREAMS_URL}/api/v1/profiles", method="POST", data=profile_payload, headers=auth_headers)
        if isinstance(p_res, dict) and isinstance(p_res.get("data"), dict):
            prof_id = p_res["data"].get("profile", {}).get("id")
        elif isinstance(p_res, dict) and p_res.get("id"):
            prof_id = p_res.get("id")

    if prof_id and current_alias != "local":
        patch_res = make_request(
            f"{AIOSTREAMS_URL}/api/v1/profiles/{prof_id}",
            method="PATCH",
            data={"alias": "local"},
            headers=auth_headers
        )
        if isinstance(patch_res, dict) and patch_res.get("error"):
            print(f"[AIOStreams Setup] WARNING: could not link alias 'local' on profile {prof_id}: {patch_res}", flush=True)
        else:
            print(f"[AIOStreams Setup] ✓ Linked alias 'local' on profile {prof_id}: {patch_res}", flush=True)


def _make_install_record_readable(path):
    """Make the shared profile record readable by the unprivileged portal."""
    try:
        os.chmod(path, 0o640)
    except OSError:
        pass


def _persist_aiostreams_install_state(uuid, encrypted_password):
    alias_env_updates = [
        ("ALIASED_CONFIGURATIONS", f"local:{uuid}:{encrypted_password}"),
        ("DEFAULT_AIO_UUID", uuid),
        ("DEFAULT_AIO_ENCRYPTED_PASSWORD", encrypted_password),
    ]
    failed_alias_env = [key for key, value in alias_env_updates if not update_env_file(key, value)]
    if failed_alias_env:
        print(f"[AIOStreams Setup] ERROR: could not persist {', '.join(failed_alias_env)} to .env; player links may not survive a restart.", flush=True)
    install_record = {
        "uuid": uuid,
        "encrypted_password": encrypted_password,
        "encryptedPassword": encrypted_password,
        "alias": "local",
        "base_url": BASE_URL
    }
    persisted_any = False
    for path in _install_record_paths():
        temporary = None
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(
                prefix=".aiostreams-install-", dir=os.path.dirname(path) or "."
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as f:
                json.dump(install_record, f, indent=2)
            os.replace(temporary, path)
            temporary = None
            _make_install_record_readable(path)
            print(f"[AIOStreams Setup] ✓ Persisted install metadata to {path}", flush=True)
            persisted_any = True
        except OSError:
            pass
        finally:
            if temporary and os.path.exists(temporary):
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
    if not persisted_any:
        print("[AIOStreams Setup] Note: could not write aiostreams_install.json to any data directory.", flush=True)


def _wire_bttrsubs_into_aiostreams(uuid, profile_password, aiometadata_manifest):
    bttr_manifest = auto_configure_bttrsubs(uuid, profile_password)
    if not bttr_manifest:
        return
    try:
        u_headers = aiostreams_profile_headers(uuid, profile_password)
        saved_user_data = fetch_aiostreams_user_data(u_headers)
        effective_manifest = aiometadata_manifest or resolve_existing_aiometadata_manifest(saved_user_data)
        prev_manifest = os.environ.get("BTTRSUBS_MANIFEST_URL", "")
        os.environ["BTTRSUBS_MANIFEST_URL"] = bttr_manifest
        config = build_default_config(aiometadata_manifest=effective_manifest)
        config = preserve_player_users(config, u_headers, saved=saved_user_data)
        u_res = make_request(f"{AIOSTREAMS_URL}/api/v1/user", method="PUT", data={"config": config}, headers=u_headers)
        if isinstance(u_res, dict) and u_res.get("success"):
            update_env_file("BTTRSUBS_MANIFEST_URL", bttr_manifest)
            print("[AIOStreams Setup] ✓ Auto-configured BttrSubs and wired manifest into AIOStreams.", flush=True)
        else:
            os.environ["BTTRSUBS_MANIFEST_URL"] = prev_manifest
            err_msg = u_res.get("error") if isinstance(u_res, dict) else u_res
            print(f"[AIOStreams Setup] ℹ️ BttrSubs manifest generated ({bttr_manifest}) but AIOStreams update failed: {err_msg}", flush=True)
    except Exception as e:
        print(f"[AIOStreams Setup] ℹ️ BttrSubs manifest generated ({bttr_manifest}) but AIOStreams update failed: {e}", flush=True)


def setup_aiostreams_default_user(aiometadata_manifest=None):
    print("[AIOStreams Setup] Configuring default out-of-the-box configuration with Tamtaro & Debrid...", flush=True)

    auth_headers = get_aiostreams_auth_headers()
    profile_password = ADDON_PASSWORD
    uuid, encrypted_password = _discover_aiostreams_user(auth_headers)

    if not uuid or not encrypted_password:
        created_uuid, created_enc = _create_aiostreams_user(auth_headers, aiometadata_manifest, profile_password)
        uuid = created_uuid or uuid
        encrypted_password = created_enc or encrypted_password
    else:
        profile_password, encrypted_password, updated = _update_existing_aiostreams_user(
            uuid, encrypted_password, aiometadata_manifest
        )
        if not updated:
            return {}

    if uuid:
        _ensure_local_profile_alias(uuid, profile_password, auth_headers)

    if uuid and encrypted_password:
        _persist_aiostreams_install_state(uuid, encrypted_password)
        if not (os.environ.get("BTTRSUBS_MANIFEST_URL") or "").strip():
            _wire_bttrsubs_into_aiostreams(uuid, profile_password, aiometadata_manifest)

    quoted_uuid = urllib.parse.quote(str(uuid), safe="") if uuid else None
    quoted_enc = urllib.parse.quote(str(encrypted_password), safe="") if encrypted_password else None
    canonical_direct_manifest = f"{BASE_URL}/stremio/{quoted_uuid}/{quoted_enc}/manifest.json" if quoted_uuid and quoted_enc else None
    alias_manifest = f"{BASE_URL}/stremio/u/local/manifest.json"

    manifest_urls = []
    if quoted_uuid and quoted_enc:
        manifest_urls.append(f"{AIOSTREAMS_URL}/stremio/{quoted_uuid}/{quoted_enc}/manifest.json")
        manifest_urls.append(canonical_direct_manifest)
    manifest_urls.append(f"{AIOSTREAMS_URL}/stremio/u/local/manifest.json")
    manifest_urls.append(alias_manifest)

    return {
        "uuid": uuid,
        "encrypted_password": encrypted_password,
        "canonical_direct_manifest": canonical_direct_manifest,
        "alias_manifest": alias_manifest,
        "manifest_urls": manifest_urls
    }

# ==============================================================================
# 5. DIAGNOSTIC STREAM VERIFICATION TEST
# ==============================================================================
def run_stream_diagnostics(config_info, aiometadata_manifest=None):
    print("==================================================", flush=True)
    print("   Running Verification Test On Internal Server   ", flush=True)
    print("==================================================", flush=True)

    # 2. Test Pictorium Server
    print(f"[Test 1/4] Testing Pictorium server ({PICTORIUM_URL})...", flush=True)
    p_res = make_request(f"{PICTORIUM_URL}/api/health?probe=1", timeout=2)
    if _pictorium_response_is_healthy(p_res):
        print(f"[Test 1/4] ✓ Pictorium server is reachable and active!", flush=True)
    elif isinstance(p_res, dict) and p_res.get("error") == -1:
        print(f"[Test 1/4] ℹ️ Pictorium server is starting up or unreachable (optional metadata badge provider).", flush=True)
    else:
        err_msg = p_res.get("message", str(p_res)) if isinstance(p_res, dict) else str(p_res)
        print(f"[Test 1/4] ℹ️ Pictorium server status: {err_msg} (optional service)", flush=True)

    # 3. Test AIOMetadata Manifest
    aiom_target = aiometadata_manifest or f"{AIOMETADATA_URL}/manifest.json"
    print(f"[Test 2/4] Testing AIOMetadata manifest ({aiom_target})...", flush=True)
    aiom_res = make_request(aiom_target, timeout=2)
    if isinstance(aiom_res, dict) and "name" in aiom_res:
        print(f"[Test 2/4] ✓ AIOMetadata manifest verified: '{aiom_res.get('name')}' (v{aiom_res.get('version', '')})", flush=True)
    elif not aiometadata_manifest:
        print(f"[Test 2/4] ℹ️ AIOMetadata is optional and not active; manifest verification skipped.", flush=True)
    elif isinstance(aiom_res, dict) and aiom_res.get("error") == -1:
        print(f"[Test 2/4] ℹ️ AIOMetadata manifest is currently unreachable or starting up.", flush=True)
    else:
        err_msg = aiom_res.get("message", str(aiom_res)) if isinstance(aiom_res, dict) else str(aiom_res)
        print(f"[Test 2/4] ℹ️ AIOMetadata manifest response: {err_msg} (optional service)", flush=True)

    # 4. Test AIOStreams Manifest Availability (Both Direct & Alias)
    uuid = config_info.get("uuid")
    enc = config_info.get("encrypted_password")
    quoted_uuid = urllib.parse.quote(str(uuid), safe="") if uuid else None
    quoted_enc = urllib.parse.quote(str(enc), safe="") if enc else None

    if quoted_uuid and quoted_enc:
        print(f"[Test 3/4] Testing Direct Canonical Manifest (/stremio/{uuid}/{enc[:8]}.../manifest.json)...", flush=True)
        direct_manifest = make_request(f"{AIOSTREAMS_URL}/stremio/{quoted_uuid}/{quoted_enc}/manifest.json")
        if isinstance(direct_manifest, dict) and "name" in direct_manifest:
            print(f"[Test 3/4] ✓ Direct UUID Manifest verified: '{direct_manifest.get('name')}' (v{direct_manifest.get('version')})", flush=True)
        else:
            print(f"[Test 3/4] Note retrieving direct manifest: {direct_manifest}", flush=True)

    print(f"[Test 3/4] Testing Vanity Alias Manifest (/stremio/u/local/manifest.json)...", flush=True)
    manifest = make_request(f"{AIOSTREAMS_URL}/stremio/u/local/manifest.json")
    if isinstance(manifest, dict) and "name" in manifest:
        print(f"[Test 3/4] ✓ Alias manifest successfully retrieved: '{manifest.get('name')}' (v{manifest.get('version')})", flush=True)
        print(f"[Test 3/4]   Supported resources: {manifest.get('resources')}", flush=True)
        print(f"[Test 3/4]   Supported types: {manifest.get('types')}", flush=True)
    else:
        print(f"[Test 3/4] Note on alias manifest (active after AIOStreams reload): {manifest}", flush=True)

    # 5. Test movie and episode stream resolution when a provider is configured.
    has_debrid = any(k for k in (
        REALDEBRID_API_KEY, PREMIUMIZE_API_KEY, TORBOX_API_KEY, ALLDEBRID_API_KEY,
        DEBRIDLINK_API_KEY, EASYDEBRID_API_KEY, OFFCLOUD_API_KEY, SEEDR_API_KEY,
    ))
    usenet_active = (
        os.environ.get("USENET_ENABLED", "false").lower() == "true"
        and bool(os.environ.get("USENET_HOST"))
        and bool(os.environ.get("USENET_USER") or os.environ.get("USENET_USER_B64"))
        and bool(os.environ.get("USENET_PASS") or os.environ.get("USENET_PASS_B64"))
    )
    has_easynews = bool(EASYNEWS_USER and EASYNEWS_PASSWORD)
    if not (has_debrid or usenet_active or has_easynews):
        print("[Test 5/6] ℹ️ No Debrid, Usenet, or Easynews provider configured; skipping playable stream requirement.", flush=True)
        return True

    for kind, content_id, label in CORE_SMOKE_CASES:
        print(f"[Test 5/6] Testing stream resolution for {label} '{content_id}'...", flush=True)
        stream_res = make_request(
            f"{AIOSTREAMS_URL}/stremio/u/local/stream/{kind}/{content_id}.json",
            timeout=25,
        )
        if (not isinstance(stream_res, dict) or "streams" not in stream_res) and quoted_uuid and quoted_enc:
            stream_res = make_request(
                f"{AIOSTREAMS_URL}/stremio/{quoted_uuid}/{quoted_enc}/stream/{kind}/{content_id}.json",
                timeout=25,
            )
        streams = playable_streams(stream_res)
        if not streams:
            print(f"[Test 5/6] No playable {label} stream resolved.", flush=True)
            return False
        print(f"[Test 5/6] Resolved {len(streams)} playable {label} stream candidates.", flush=True)
    return True


def playable_streams(response):
    if not isinstance(response, dict):
        return []
    return [stream for stream in response.get("streams", [])
            if isinstance(stream, dict) and (stream.get("url") or stream.get("infoHash") or stream.get("ytId"))
            and stream.get("url", "").rstrip("/") != "https://comet.feels.legal"]


CORE_SMOKE_CASES = (
    ("movie", "tt1375666", "movie"),
    ("series", "tt0903747:1:1", "episode"),
)

# ==============================================================================
# MAIN WORKFLOW
# ==============================================================================
def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    push_config_only = "--push-config-only" in args

    ensure_aiometadata_host()

    # Silent-failure Phase 1+2: track which sections did not complete and
    # name them in an end-of-run summary. Phase 2: a partial run exits 2
    # (see the final return below) so a caller — the stack-bootstrap
    # container, CI — can tell "ran but incomplete" apart from "ran clean"
    # (0) and "profile not provisioned" (1). The summary still prints
    # before both early `return 1` paths and at the end; the exit-2
    # decision lives only at the final return, never on an early path.
    section_failures = []

    def _section_summary():
        if section_failures:
            print(f"[Setup] Section summary: {len(section_failures)} section(s) did not complete: {', '.join(section_failures)}. See the messages above.", flush=True)
        else:
            print("[Setup] Section summary: all sections completed.", flush=True)

    print("==================================================", flush=True)
    print("  AIOStreams Stack Bootstrapper & Auto-Provisioner ", flush=True)
    print("==================================================", flush=True)

    # Do not rewrite a saved profile when core networking/startup is broken.
    if not wait_for_aiostreams():
        print("[Setup] ERROR: AIOStreams is unavailable. No profile changes were attempted. Run stack-bootstrap on the same Compose network as aiostreams.", flush=True)
        return 1

    if push_config_only:
        # Portal "Re-push config" action (and the base-profile picker): rebuild
        # the default config from the current environment and push it to
        # AIOStreams, reusing setup_aiostreams_default_user() so existing
        # player users are preserved. No other setup step runs.
        try:
            config_info = setup_aiostreams_default_user()
        except Exception as e:
            print(f"[AIOStreams Setup] Error: {e}", flush=True)
            return 1
        if not config_info or not config_info.get("uuid") or not config_info.get("encrypted_password"):
            print("[Setup] ERROR: AIOStreams profile was not provisioned. Fix the error and rerun stack-bootstrap.", flush=True)
            return 1
        print("[AIOStreams Setup] ✓ Configuration re-pushed to AIOStreams.", flush=True)
        return 0

    # 1. Prowlarr
    if wait_for_prowlarr():
        try:
            setup_prowlarr_auth()
            proxy_tag = setup_prowlarr_flaresolverr()
            setup_prowlarr_indexers(proxy_tag=proxy_tag)
            tune_prowlarr_indexers()
            setup_usenet_indexer()
        except Exception as e:
            section_failures.append("Prowlarr")
            print(f"[Prowlarr Setup] Error: {e}", flush=True)
    else:
        section_failures.append("Prowlarr (unreachable)")

    # 2. Native AIOStreams Usenet Provider Sync
    try:
        if sync_aiostreams_native_usenet() is False:
            section_failures.append("Usenet sync")
    except Exception as e:
        section_failures.append("Usenet sync")
        print(f"[Usenet Setup] Note: {e}", flush=True)

    # 3. Pictorium & AIOMetadata (Tamtaro + Pictorium)
    aiometadata_manifest = None
    try:
        aiometadata_manifest = setup_optional_metadata()
    except Exception as e:
        section_failures.append("Pictorium/AIOMetadata")
        print(f"[AIOMetadata/Pictorium Setup] Error: {e}", flush=True)
        print("[AIOMetadata/Pictorium Setup] ℹ️ Continuing with AIOStreams providers only.", flush=True)

    if os.environ.get("AIO_PASSWORD_PREVIOUS") and os.environ.get("AIOMETADATA_PROFILE_UUID") and not aiometadata_manifest:
        print("[Setup] ERROR: The saved AIOMetadata profile could not be updated. Check its setup output and retry the password change.", flush=True)
        _section_summary()
        return 1

    # 5. AIOStreams Default User & Addon Configuration (Tamtaro All-Local)
    config_info = {}
    try:
        config_info = setup_aiostreams_default_user(aiometadata_manifest=aiometadata_manifest)
    except Exception as e:
        section_failures.append("AIOStreams default user")
        print(f"[AIOStreams Setup] Error: {e}", flush=True)

    if not config_info or not config_info.get("uuid") or not config_info.get("encrypted_password"):
        print("[Setup] ERROR: AIOStreams profile was not provisioned. Fix the error and rerun stack-bootstrap.", flush=True)
        _section_summary()
        return 1

    if os.environ.get("AIO_PASSWORD_PREVIOUS"):
        if not update_env_file("AIO_PASSWORD_PREVIOUS", ""):
            print("[Setup] WARNING: could not clear AIO_PASSWORD_PREVIOUS from .env; the password rotation may repeat on the next run.", flush=True)

    # 7. Verification Diagnostics
    try:
        if run_stream_diagnostics(config_info, aiometadata_manifest=aiometadata_manifest) is False:
            section_failures.append("Verification diagnostics")
    except Exception as e:
        section_failures.append("Verification diagnostics")
        print(f"[Diagnostics] Note: {e}", flush=True)

    _section_summary()
    print("==================================================", flush=True)
    print("  Provisioning finished. Review diagnostic results; playback is not verified.", flush=True)
    print("==================================================", flush=True)
    # Phase 2: a partial run exits 2. Only the final return decides this;
    # the early `return 1` paths above (unprovisioned profile) are
    # untouched, and a clean run still exits 0.
    return 2 if section_failures else 0

if __name__ == "__main__":
    sys.exit(main())
