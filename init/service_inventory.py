"""Shared application service inventory for health checks and the setup portal."""

INTEGRATIONS = (
    ("AIOStreams", "aiostreams", 3000, "Core"),
    ("Prowlarr", "prowlarr", 9696, "Indexers"),
    ("Reclassified", "flaresolverr", 8191, "Indexers"),
    ("Zilean", "zilean", 8181, "Indexers"),
    ("AIOMetadata", "aiometadata", 4005, "Metadata"),
    ("Anime Kitsu", "anime-kitsu", 7000, "Metadata"),
    ("Pictorium", "pictorium", 8080, "Metadata"),
    ("BttrSubs", "bttrsubs", 7000, "Subtitles"),
    ("LumiereDB", "lumiere-db", 8000, "Metadata"),
)

# Card-only infrastructure inventory (mockup 9): probed over TCP for the
# Services page $ infrastructure section, but deliberately NOT in
# INTEGRATIONS/HEALTH_PROBES — these have no HTTP surface and the
# reachability/watchdog probe specs derive from INTEGRATIONS.
INFRA_SERVICES = (
    ("Jikan API", "jikan-api", 8080, "Metadata"),
    ("PostgreSQL", "shared-postgres", 5432, "Infra"),
    ("Redis (shared)", "shared-redis", 6379, "Infra"),
    ("Jikan Mongo", "jikan-mongo", 27017, "Infra"),
    ("Cloudflare Tunnel", "cloudflared", 8080, "Infra"),
)

TCP_PORTS = {host: port for _, host, port, _ in INTEGRATIONS}
APPLICATION_SERVICE_COUNT = len(INTEGRATIONS)

# (container_port, default_host_port, env_port_var)
SERVICE_PORT_MAP = {
    "pictorium": (8080, 8090, "PORT_PICTORIUM"),
    "aiometadata": (4005, 4005, "PORT_AIOMETADATA"),
    "aiostreams": (3000, 3001, "PORT_AIOSTREAMS"),
    "prowlarr": (9696, 9696, "PORT_PROWLARR"),
    "flaresolverr": (8191, 8191, "PORT_FLARESOLVERR"),
    "zilean": (8181, 8181, "PORT_ZILEAN"),
    "bttrsubs": (7000, 7000, "PORT_BTTRSUBS"),
    "anime-kitsu": (7000, 7005, "PORT_ANIME_KITSU"),
    "lumiere-db": (8000, 8000, "PORT_LUMIERE_DB"),
    "jikan-api": (8080, 8001, "PORT_JIKAN_API"),
    "jikan-typesense": (8108, 8108, "PORT_JIKAN_TYPESENSE"),
}

# No service currently needs a container-name override in this table: every
# probed/managed container name matches its service name (the old subsense
# mapping was retired with the service). The one exception is the portal
# (container_name: aio-portal in docker-compose.yml), which watchdog never
# probes. Kept as the canonical lookup for watchdog/tools.
SERVICE_CONTAINERS = {}

# Optional services gated by Compose replica env flags; absent hosts are always on.
OPTIONAL_SERVICE_REPLICAS = {
    "anime-kitsu": "AIO_ANIME_REPLICAS",
    "jikan-api": "AIO_ANIME_REPLICAS",
    "jikan-mongo": "AIO_ANIME_REPLICAS",
    "jikan-typesense": "AIO_ANIME_REPLICAS",
    "cloudflared": "AIO_TUNNEL_REPLICAS",
}

MANAGED_SERVICES = frozenset({
    "aiostreams",
    "prowlarr",
    "flaresolverr",
    "zilean",
    "aiometadata",
    "anime-kitsu",
    "pictorium",
    "bttrsubs",
    "lumiere-db",
    "jikan-api",
    "jikan-mongo",
    "jikan-typesense",
    "shared-postgres",
    "shared-redis",
    "cloudflared",
})

LEGACY_COMPOSE_PROFILES_KEY = "COMPOSE_PROFILES"

SUPPORTED_LEGACY_PROFILES = frozenset({
    "core", "anime", "anime-db", "scrapers", "tunnel", "all", "test",
})

# Watchdog health probe specifications per inventoried service.
# This is the canonical probe table: the watchdog, reachability checks, and
# the live-stack checker all derive their paths from here. Paths are the
# consensus across the probers (see tools/watchdog.py, tools/reachability.py,
# tests/check_stack.py). aiostreams accepts 401: /api/v1/status requires auth
# when credentials are set, and a 401 proves the service is responding.
HEALTH_PROBES = {
    "aiostreams": {"path": "/api/v1/status", "expected_code": [200, 401], "critical": True, "host_exposed": True},
    "prowlarr": {"path": "/ping", "expected_code": [200], "critical": False, "host_exposed": True},
    "flaresolverr": {"path": "/", "expected_code": [200], "critical": False, "host_exposed": True},
    "zilean": {"path": "/dmm/filtered?query=ping", "expected_code": [200], "critical": False, "host_exposed": True},
    "aiometadata": {"path": "/health/live", "expected_code": [200], "critical": True, "host_exposed": True},
    "anime-kitsu": {"path": "/manifest.json", "expected_code": [200], "critical": False, "host_exposed": True},
    "pictorium": {"path": "/api/health?probe=1", "expected_code": [200], "critical": False, "host_exposed": True},
    "bttrsubs": {"path": "/manifest.json", "expected_code": [200], "critical": False, "host_exposed": True},
    "lumiere-db": {"path": "/health", "expected_code": [200], "critical": False, "host_exposed": False},
    # Not in INTEGRATIONS (it is an optional anime support service), but probed
    # by reachability and the live-stack checker, so it belongs here too.
    "jikan-api": {"path": "/v4", "expected_code": [200], "critical": False, "host_exposed": True},
    # Internal-only (port unpublished): probed over the container network via
    # service DNS, same as lumiere-db. Mongo/Redis have no HTTP surface, so
    # they stay covered by their Compose healthchecks only.
    "jikan-typesense": {"path": "/health", "expected_code": [200], "critical": False, "host_exposed": False},
}


def _clean_scalar(value):
    if value is None:
        return ""
    text = str(value).strip()
    if text.startswith(('"', "'")):
        quote = text[0]
        end = text.find(quote, 1)
        if end != -1:
            return text[1:end].strip()
    return text.split("#", 1)[0].strip().strip("\"'").strip()


def parse_compose_profiles(raw_profiles):
    """Migration helper: parse legacy COMPOSE_PROFILES into normalized tokens."""
    cleaned = _clean_scalar(raw_profiles)
    profiles = set()
    for part in cleaned.split(","):
        token = part.strip().strip("\"'").lower()
        if not token:
            continue
        if token == "scrapers":
            profiles.add("core")
        elif token == "anime-db":
            profiles.add("anime")
        else:
            profiles.add(token)
    return profiles


def validate_legacy_profiles(raw_profiles):
    """Return normalized legacy profile set or raise ValueError if unsupported."""
    cleaned = _clean_scalar(raw_profiles)
    raw_tokens = [p.strip().strip("\"'").lower() for p in cleaned.split(",") if p.strip().strip("\"'")]
    if not raw_tokens or not set(raw_tokens).issubset(SUPPORTED_LEGACY_PROFILES):
        raise ValueError("COMPOSE_PROFILES contains an unsupported profile.")
    return parse_compose_profiles(raw_profiles)


def _truthy_replica(value):
    cleaned = _clean_scalar(value).lower()
    if cleaned in ("true", "yes", "on"):
        return "1"
    if cleaned in ("", "false", "no", "off"):
        return "0"
    try:
        return "1" if int(cleaned) >= 1 else "0"
    except ValueError:
        return "0"


def migrate_compose_profiles(existing=None, incoming=None, *, include_enable_anime_sources=True):
    """Convert legacy COMPOSE_PROFILES + token state into replica env updates.

    Returns ``(updates_dict, remove_keys_set)``:
    - ``anime``, ``anime-db``, or ``all`` present -> ``AIO_ANIME_REPLICAS=1``
      (preserving existing/incoming ``ENABLE_ANIME_SOURCES`` if set, else ``true``).
    - ``tunnel`` present or non-empty ``CLOUDFLARE_TUNNEL_TOKEN`` -> ``AIO_TUNNEL_REPLICAS=1``.
    - ``core`` and ``scrapers`` -> core is always on; anime defaults to ``0``.
    - ``COMPOSE_PROFILES`` is marked for removal when present.
    """
    existing = dict(existing or {})
    incoming = dict(incoming or {})
    combined = {**existing, **incoming}
    updates = {}
    remove_keys = set()

    has_legacy = "COMPOSE_PROFILES" in combined
    raw_legacy = incoming.get("COMPOSE_PROFILES") if "COMPOSE_PROFILES" in incoming else existing.get("COMPOSE_PROFILES", "")
    legacy_tokens = parse_compose_profiles(raw_legacy) if raw_legacy else set()
    if has_legacy:
        remove_keys.add("COMPOSE_PROFILES")

    if "AIO_ANIME_REPLICAS" in incoming and _clean_scalar(incoming["AIO_ANIME_REPLICAS"]) != "":
        anime_rep = _truthy_replica(incoming["AIO_ANIME_REPLICAS"])
    elif "COMPOSE_PROFILES" in incoming and (legacy_tokens & {"anime", "all"}):
        anime_rep = "1"
    elif "AIO_ANIME_REPLICAS" in existing and _clean_scalar(existing["AIO_ANIME_REPLICAS"]) != "":
        anime_rep = _truthy_replica(existing["AIO_ANIME_REPLICAS"])
    elif legacy_tokens & {"anime", "all"}:
        anime_rep = "1"
    else:
        anime_rep = "0"

    if has_legacy or "AIO_ANIME_REPLICAS" in incoming or "AIO_ANIME_REPLICAS" not in existing:
        updates["AIO_ANIME_REPLICAS"] = anime_rep

    if include_enable_anime_sources and (legacy_tokens & {"anime", "all"}):
        existing_sources = _clean_scalar(combined.get("ENABLE_ANIME_SOURCES", "")).lower()
        if existing_sources not in ("true", "false"):
            updates["ENABLE_ANIME_SOURCES"] = "true"

    if "CLOUDFLARE_TUNNEL_TOKEN" in incoming:
        cf_token = _clean_scalar(incoming.get("CLOUDFLARE_TUNNEL_TOKEN"))
    else:
        cf_token = _clean_scalar(existing.get("CLOUDFLARE_TUNNEL_TOKEN"))

    if cf_token or ("tunnel" in legacy_tokens):
        tunnel_rep = "1"
    elif "CLOUDFLARE_TUNNEL_TOKEN" in incoming:
        tunnel_rep = "0"
    elif has_legacy:
        tunnel_rep = "0"
    elif "AIO_TUNNEL_REPLICAS" in incoming and _clean_scalar(incoming["AIO_TUNNEL_REPLICAS"]) != "":
        tunnel_rep = _truthy_replica(incoming["AIO_TUNNEL_REPLICAS"])
    elif "AIO_TUNNEL_REPLICAS" in existing and _clean_scalar(existing["AIO_TUNNEL_REPLICAS"]) != "":
        tunnel_rep = _truthy_replica(existing["AIO_TUNNEL_REPLICAS"])
    else:
        tunnel_rep = "0"

    if (
        has_legacy
        or "CLOUDFLARE_TUNNEL_TOKEN" in incoming
        or "AIO_TUNNEL_REPLICAS" in incoming
        or "AIO_TUNNEL_REPLICAS" not in existing
        or (cf_token and _truthy_replica(existing.get("AIO_TUNNEL_REPLICAS")) != "1")
    ):
        updates["AIO_TUNNEL_REPLICAS"] = tunnel_rep

    return updates, remove_keys


def derive_replica_flags(env_vars=None):
    """Return active ``AIO_ANIME_REPLICAS`` and ``AIO_TUNNEL_REPLICAS`` ('0'|'1')."""
    source = dict(env_vars) if isinstance(env_vars, dict) else {}
    updates, _ = migrate_compose_profiles(source, include_enable_anime_sources=False)
    return {
        "AIO_ANIME_REPLICAS": updates.get("AIO_ANIME_REPLICAS", _truthy_replica(source.get("AIO_ANIME_REPLICAS"))),
        "AIO_TUNNEL_REPLICAS": updates.get("AIO_TUNNEL_REPLICAS", _truthy_replica(source.get("AIO_TUNNEL_REPLICAS"))),
    }


def is_service_active(host, env_vars=None):
    """Return True if a service host should be running for the active replica flags."""
    flag = OPTIONAL_SERVICE_REPLICAS.get(host)
    if flag is None:
        return True
    if env_vars is None:
        return False
    return derive_replica_flags(env_vars).get(flag, "0") == "1"


def active_service_hosts(env_vars=None):
    """Return inventoried service hostnames enabled for the active configuration."""
    return [host for _, host, _, _ in INTEGRATIONS if is_service_active(host, env_vars)]
