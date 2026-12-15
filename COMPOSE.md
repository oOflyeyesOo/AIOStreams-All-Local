# Compose services and optional replicas

The source deployment uses [`docker-compose.yml`](docker-compose.yml). Core
streaming, indexer, metadata, proxy, subtitle, and database services are always
enabled, while optional anime and tunnel services are controlled by replica
variables in `.env`.

For installation steps, see [Deployment options](DEPLOYMENT.md). For the packaged
management-app stack, see [`compose.manager.yml`](compose.manager.yml).

## First-run environment setup

Before manually starting the source stack, run the dedicated setup container:

```sh
SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
docker compose up -d --build
```

The first command creates `.env` from `.env.example` or adds only missing
internal credentials to an existing `.env`. It preserves configured values,
does not print secrets, and writes the file atomically with restrictive
permissions. Run it before `docker compose up`: Compose reads host `.env`
values before any service starts. `setup.sh` and `setup.ps1` run this preflight
for you. On Linux, set the setup container's UID/GID as shown so your `.env`
remains editable by your account; on Windows, use `setup.ps1` or omit that
prefix. Management-app deployments do not use this service; enter settings in
the stack editor.

## Main services

| Service | Role |
| --- | --- |
| Portal (`8088`) | Configure the stack, view health, and manage backups |
| AIOStreams (`3001`) | Stream aggregation, generated Stremio manifest, and optional web player |
| AIOMetadata (`4005`) | Catalogs and metadata |
| Prowlarr | Torrent indexer management and search |
| Zilean | Local DMM hash cache |
| LumiereDB | Local title-search index used by AIOMetadata |
| Pictorium | Dynamic poster generator (AIOMetadata poster provider) |
| BttrSubs | Subtitle addon (auto-configured on stack apply when `BTTRSUBS_MANIFEST_URL` is unset) |
| PostgreSQL and Redis | Shared internal data and cache services |

Most service-to-service traffic uses the private `stremio-net` Docker network.
Internal service host ports use `INTERNAL_BIND_IP` (default `127.0.0.1`).

## Optional service toggles (replicas)

Optional services use `deploy.replicas` driven directly from `.env` so a plain
`docker compose up -d` starts or removes containers cleanly without `--profile`
flags:

| Variable | Services | Behavior |
| --- | --- | --- |
| `AIO_ANIME_REPLICAS` | `jikan-api` (Yomi; also reachable as the `anime-meta` network alias) | `0` by default (off); `1` starts the local anime stack. Turning anime on in the portal's **Extras** page sets `AIO_ANIME_REPLICAS=1` and `ENABLE_ANIME_SOURCES=true`. |
| `AIO_TUNNEL_REPLICAS` | `cloudflared` | Derived automatically: `1` when `CLOUDFLARE_TUNNEL_TOKEN` is non-empty, otherwise `0`. |

One internal exception remains: `stack-check` keeps `profiles: ["test"]` so
`docker compose --profile test run --rm --no-deps stack-check` only runs on demand.

### Migration from `COMPOSE_PROFILES`

On upgrade, `env-init` / `prepare_env.py` automatically converts and removes
`COMPOSE_PROFILES` from existing `.env` files:
- `anime`, `anime-db`, or `all` -> `AIO_ANIME_REPLICAS=1` (preserving existing `ENABLE_ANIME_SOURCES`, or defaulting it to `true` if unset).
- `tunnel` or a non-empty `CLOUDFLARE_TUNNEL_TOKEN` -> `AIO_TUNNEL_REPLICAS=1`.
- `core` and `scrapers` -> no extra replicas needed because core services are always enabled; previous `scrapers` users now get the local Yomi/anime stack only when anime support (`AIO_ANIME_REPLICAS=1`) is enabled.

## Host ports and network access

The three primary user-facing host ports are `8088`, `3001`, and `4005`. Other
internal services also have host mappings, but bind to loopback by default.
Only `3001` and `4005` are intended for public remote ingress; `8088` is the
administrative portal and must remain on a trusted network.

The main published ports are:

| Host port | Service | Guidance |
| --- | --- | --- |
| `8088` | Portal | Administrative UI; keep on a trusted network or restrict with a firewall |
| `3001` | AIOStreams | Player/addon ingress; use TLS ingress for remote access |
| `4005` | AIOMetadata | Catalog/addon ingress when clients need it remotely |

Other published service ports bind to `INTERNAL_BIND_IP`, which defaults to
loopback. Changing it to `0.0.0.0` exposes those dashboards on every host
interface; do this only on a trusted network with suitable firewall rules.

## Resource limits and tuning

Per-service memory limits are configured via `*_MEM_LIMIT` environment variables
(for example `AIOSTREAMS_MEM_LIMIT`, `ZILEAN_MEM_LIMIT`, `FLARESOLVERR_MEM_LIMIT`,
`AIOMETADATA_MEM_LIMIT`, `POSTGRES_MEM_LIMIT`, `PICTORIUM_MEM_LIMIT`,
`PROWLARR_MEM_LIMIT`, `BTTRSUBS_MEM_LIMIT`, `JIKAN_API_MEM_LIMIT`,
`LUMIERE_MEM_LIMIT`, and `REDIS_MEM_LIMIT`). You can apply **Auto**, **4GB**,
**8GB**, or **16GB+** host RAM presets or adjust individual limits in the
portal's **Tools → Stack tuning** section.

Additional tuning variables in `.env.example` include:

- `AIO_ROOT_REDIRECT_TO_PLAYER` (`true` by default) — redirects AIOStreams `/` to `/jellyfin/web/`.
- `BACKUP_KEEP_LAST` (`7` by default, `1`–`100`) and `WATCHDOG_INTERVAL` (`60`s by default, `10`–`3600`).
- `ZILEAN_CPU_LIMIT`, `ZILEAN_CPU_SHARES`, and `ZILEAN_MEM_LIMIT` — see [Zilean tuning](docs/ZILEAN-TUNING.md).
- `LUMIERE_SEARCH_TIMEOUT_MS`, `LUMIERE_SEARCH_TTL_SECONDS`, and `LUMIERE_SEARCH_RESULT_LIMIT`.
- `JIKAN_API_BASE`, `JIKAN_RATE_LIMIT_*`, and `JIKAN_MICRO_CACHING_*` — see [Anime options](docs/ANIME-AND-PROFILES.md).

## Configuration and checks

Use the setup portal for normal settings. `.env.example` documents the supported
environment variables; keep secrets in the ignored `.env` and do not share
credential-bearing backups or diagnostics.

To check the Compose model without starting services:

```sh
docker compose --env-file .env.example config --quiet
```

To check the running stack's internal endpoints:

```sh
docker compose --profile test run --rm stack-check
```

See [Operations](docs/OPERATIONS.md) for updates, backups, and troubleshooting.
