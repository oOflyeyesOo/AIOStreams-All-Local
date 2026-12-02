# Compose services and profiles

The source deployment uses [`docker-compose.yml`](docker-compose.yml). It runs
AIOStreams, the setup portal, and the supporting services selected by
`COMPOSE_PROFILES` in `.env`. The example environment selects `core`.

For installation steps, see [Deployment options](DEPLOYMENT.md). For the packaged
management-app stack, see [`compose.manager.yml`](compose.manager.yml).

## First-run environment setup

Before manually starting the source stack, run the dedicated setup container:

```sh
SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
docker compose --profile core up -d --build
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
| StremThru | Optional debrid store and proxy integration |
| Posters+ and SubSense | Optional poster artwork and subtitle integrations |
| PostgreSQL and Redis | Shared internal data and cache services |

Most service-to-service traffic uses the private `stremio-net` Docker network.
Internal service host ports use `INTERNAL_BIND_IP` (default `127.0.0.1`).

## Profiles

Set profiles in `.env` with `COMPOSE_PROFILES`, or pass them to `docker compose`.
The source Compose file defines:

| Profile | Purpose |
| --- | --- |
| `core` | Standard set of local supporting services; selected by `.env.example` |
| `anime` | Self-hosted Jikan API/database and Anime Kitsu |
| `anime-db` | Alias profile for the self-hosted anime services |
| `scrapers` | Core services plus Anime Kitsu |
| `tunnel` | Optional Cloudflare Tunnel connector |
| `all` | Full core and anime service set; add `tunnel` separately if needed |
| `test` | One-off stack health check; use against a running stack |

The portal, AIOStreams, and shared infrastructure are not gated by these
optional-service profiles. Profile names select services; they do not represent
separate products or player applications. To add the tunnel while retaining the
default services, set `COMPOSE_PROFILES=core,tunnel` in `.env`.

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
