# AIOStreams All-Local

**One self-hosted Docker stack and setup portal for your entire Stremio, Nuvio, and Web Player backend — zero manual container wiring.**

Self-hosting a fast, private streaming setup normally means deploying a dozen separate containers, initializing databases by hand, copying API keys between dashboards, tuning scrapers so background imports don't stutter playback, and fighting reverse-proxy headers. **AIOStreams All-Local** automates all of that behind one Docker Compose deployment and a single **Setup Portal (`http://localhost:8088`)**.

---

## What It Solves

| Pain Point | How AIOStreams All-Local Solves It |
|---|---|
| **Scattered microservice configuration** | Enter your keys once in the Setup Portal and click **Connect my stack** — PostgreSQL, Redis, AIOStreams, AIOMetadata, Pictorium, Prowlarr, Reclassified, Zilean, BttrSubs, and LumiereDB are provisioned and linked automatically. |
| **Playback stutters during background indexing** | Zilean DMM ingestion uses workstation GC, benchmarked batch sizing, off-peak scheduling, and an independent **Pause background updates; keep searches available** switch so your streams stay fast. |
| **Missing optional metadata keys causing errors** | Works out of the box with just a **TMDB key** — automatically falling back series/anime/artwork providers to TMDB/MAL when optional keys (TVDB, Fanart, MDBList, Gemini) aren't provided. |
| **Remote domain & TLS setup headaches** | Built-in **Cloudflare Tunnel** control, one-click DNS record sync pointing to AIOStreams (`:3001`) and AIOMetadata (`:4005`), and auto-generated Caddy / Nginx / Traefik proxy snippets. |
| **Blind troubleshooting** | Live CPU/RAM telemetry, automated endpoint watchdog, playback verification, end-to-end reachability checks, container log viewer, single-service restarts, and one-click backups inside one UI. |

---

## Core Capabilities

- **Unified Stream Orchestration (`AIOStreams` · port `3001`)**
  Combines Debrid (Real-Debrid, TorBox, Premiumize, AllDebrid, Debrid-Link, EasyDebrid), Usenet (NNTP/NZB indexers + Easynews), local Zilean DMM cache, and Prowlarr torrent indexers—then deduplicates, filters, scores, and ranks streams cleanly. Works in **Stremio**, **Nuvio**, **WebDAV**, or the built-in Web Player (`/watch`).
- **Rich Catalogs & Dynamic Posters (`AIOMetadata` · port `4005` + `Posters+` + `LumiereDB`)**
  Serves streaming-platform, trending, and seasonal catalogs with 4K/HDR/Atmos badges and IMDb/RT rating poster overlays, backed by fast local LumiereDB search and shared Redis caching.
- **Private Local Cache & Indexers (`Zilean` + `Prowlarr` + `Reclassified`)**
  Local Debrid Media Manager (DMM) hash matching in milliseconds, Prowlarr torrent search with Reclassified Cloudflare bypass — without relying on overloaded public scrapers.
- **Local Subtitles (`BttrSubs`)**
  Aggregates OpenSubtitles, SubDL, SubSource, and YIFY subtitles through a local Redis-backed service.
- **Optional Self-Hosted Anime (`AIO_ANIME_REPLICAS=1`)**
  Enable the Anime toggle in the Setup Portal to run the lean local anime stack — **Yomi** (your own Jikan-compatible anime database in one small Node + SQLite container) and **Yomi Anime Meta** (rich anime catalogs and title pages built into your existing addon — MAL/Kitsu/AniList/AniDB IDs, logos, and episode lists with IMDb bridging). Dataset lists refresh nightly in the background, so everyday browsing stays fast and mostly offline. No MongoDB, no Typesense — just two small containers. Leave it off on very small VMs.
- **Portal Operations & Multi-User Controls (`aio-portal` · port `8088`)**
  - **Setup & Stack Tuning**: Masked secret indicators (`SAVED`), unsaved-changes guard, editable `ZILEAN_*` / `TZ` settings, and single-service or full-stack restarts directly from Settings.
  - **Catalog Templates**: Start from a metadata catalog preset (copy or download the JSON) instead of hand-writing AIOMetadata config.
  - **Player Users**: Create isolated family/guest Web Player invite links with optional 8-digit PINs and separate or shared watch history.
  - **Diagnostics & Tools**: Real-time container CPU/RAM telemetry, endpoint watchdog, copyable redacted diagnostics report, automated backups/restore, cache cleanup, and config import/export.

---

## Services at a Glance

| Service | Port | What it does | Runs |
|---|---|---|---|
| Setup Portal (`aio-portal`) | `8088` | One-page setup, provisioning, health, logs, backups, restarts | Always |
| AIOStreams | `3001` | Aggregates debrid/Usenet/torrent streams, dedupes and ranks them | Always |
| AIOMetadata | `4005` | Catalogs, posters, ratings, and title pages for Stremio/Nuvio | Always |
| Pictorium (Posters+) | `8090` | Poster artwork and metadata enrichment for catalogs | Always |
| Prowlarr | `9696` | Torrent indexer manager feeding stream search | Always |
| Reclassified (FlareSolverr) | `8191` | Cloudflare bypass so protected indexers stay reachable | Always |
| Zilean | `8181` | Local Debrid Media Manager cache — millisecond hash lookups | Always |
| BttrSubs | `7000` | Local subtitles from OpenSubtitles, SubDL, SubSource, and YIFY | Always |
| LumiereDB | `8000` | Fast local metadata search powering catalogs | Always |
| PostgreSQL + Redis (shared) | internal | Databases and cache shared by the core services | Always |
| Yomi API (`jikan-api`) | `8001` | Your own lean Jikan-compatible anime database (SQLite) | Optional — anime |
| Yomi Anime Meta | `7006` | Anime catalogs and rich title pages inside your addon | Optional — anime |
| Cloudflare Tunnel (`cloudflared`) | internal | Publishes AIOStreams/AIOMetadata on your domain with TLS | Optional — tunnel |

---

## Architecture

```mermaid
flowchart LR
  player["Stremio / Nuvio / Web Player"]
  metadata["AIOMetadata (:4005)<br/>Catalogs · Posters+ · LumiereDB"]
  aio["AIOStreams (:3001)<br/>Deduplication · Filtering · Ranking"]
  sources["Local & Debrid Sources<br/>Zilean · Prowlarr + Reclassified · BttrSubs · Debrid/Usenet"]
  portal["Setup Portal (:8088)<br/>Provisioning · Telemetry · Backups · Tunnel"]

  player -->|"browse catalogs"| metadata
  player -->|"fetch & play streams"| aio
  aio --> sources
  sources -->|"cached & indexed results"| aio
  aio -->|"ranked stream URLs"| player
  portal -.->|"configures & monitors"| metadata
  portal -.->|"configures & monitors"| aio
```

---

## Quick Start

**Requirements:** Git and Docker Engine (or Docker Desktop) with Docker Compose v2 (`v2.24+` recommended). A host with **4 GB+ RAM** is recommended for the core stack (~2–3 GB active, with Zilean/LumiereDB headroom).

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
./setup.sh start
```

On Windows PowerShell:

```powershell
.\setup.ps1 -Start
```

1. Both scripts initialize a private `.env` with freshly generated internal secrets and start the always-on core services (with anime and Cloudflare Tunnel off by default until enabled).
2. Open **http://localhost:8088** in your browser.
3. Add your Debrid/Usenet provider key and **TMDB API key** (plus optional domain/Cloudflare settings), then click **Connect my stack**.
4. Copy your **AIOStreams** (and optional **AIOMetadata**) manifest URLs from **Overview** into Stremio or Nuvio.

For manual Compose startup without the helper script:

```sh
SETUP_UID="$(id -u)" SETUP_GID="$(id -g)" docker compose -f compose.setup.yml --profile setup run --rm env-init
docker compose up -d --build
```

### Prebuilt All-In-One Appliance (`docker run`)

Run the entire stack inside a single self-bootstrapping container (requires `--privileged` for nested Docker; use `--env-file` in production so credentials stay out of shell history):

```sh
docker run -d \
  --name aio-stack \
  --privileged \
  --restart unless-stopped \
  -e ADDON_PASSWORD=replace-with-a-unique-password \
  -e BASE_URL=http://localhost:3001 \
  -e AIOMETADATA_HOST=http://localhost:4005 \
  -p 127.0.0.1:8088:8088 \
  -p 3001:3001 \
  -p 4005:4005 \
  -v aio-data:/data \
  ghcr.io/ooflyeyesoo/aiostreams-aio:latest
```

### Proxmox VE LXC (Unprivileged Container)

On **Proxmox VE 8 or 9**, run the standard Source Compose deployment inside an **unprivileged (`unprivileged: 1`) LXC container** rather than the `--privileged` Docker-in-Docker appliance image:

Automated creation: `scripts/proxmox-lxc.sh` (run on the Proxmox host as root) creates the hardened unprivileged LXC with Docker, optional shared GPU passthrough, pre-installed DockTun, and AIOStreams readiness. Preview it first with `bash scripts/proxmox-lxc.sh --non-interactive --dry-run`. DockTun defaults to port 8080; if you also run Wolf Den inside the LXC (it defaults to 8080), pass `--docktun-port 8081` to the installer instead.

Run without `--non-interactive` for the [guided installer](docs/LXC-GUIDED-SETUP.md): accept detected defaults, enter optional provider credentials with hidden input, or import private configuration files. You can skip keys and finish setup in the portal later.

- **LXC features & Docker:** Enable `nesting=1,keyctl=1` (and `firewall=1` if using host/CT firewalling). Pass `/dev/net/tun` if using tunnel/VPN integrations; PVE 8.1+ supports native `overlay2` inside unprivileged LXCs.
- **Shared GPU passthrough (no `vfio-pci`):** Keep the host GPU driver on Proxmox and pass device nodes concurrently into the LXC (`dev[n]` with `video`/`render` GIDs for `/dev/dri` Intel `i915`/`xe` or AMD, or NVIDIA device nodes + `nvidia-container-toolkit` with `no-cgroups=true` / CDI).
- **Isolation:** Keep `INTERNAL_BIND_IP=127.0.0.1` and point any local Nginx/Caddy reverse proxy to `127.0.0.1:3001` / `127.0.0.1:4005`.

---

## Ports & Remote Exposure

| Port | Service | Exposure Recommendation |
|---|---|---|
| **`8088`** | **Setup Portal (`aio-portal`)** | **LAN / VPN / localhost only** — never expose publicly without authentication and firewalling. |
| **`3001`** | **AIOStreams** | Expose via Cloudflare Tunnel or reverse proxy (`BASE_URL`) for remote Stremio / Nuvio playback. |
| **`4005`** | **AIOMetadata** | Expose via Cloudflare Tunnel or reverse proxy (`AIOMETADATA_HOST`) for remote catalog browsing. |
| **`7006` / `8001`** (optional) | **Yomi Anime Meta / Yomi API** | Off unless anime is enabled; expose like `4005` only if you want remote anime catalogs. |
| Internal (`9696`, `8181`, `8191`, `7000`, `8000`, `8090`, `5432`, `6379`) | Supporting Services | Bound to `127.0.0.1` (`INTERNAL_BIND_IP`) by default; accessible safely inside the Portal's Service Viewer. |

---

## Guides & Documentation

- [Documentation Index](docs/README.md)
- [Deployment Options & Manager Stack](DEPLOYMENT.md) · [Deployment Matrix](docs/DEPLOYMENT-MATRIX.md)
- [Compose Services, Replicas & Ports](COMPOSE.md)
- [Cloudflare Tunnel & Remote Access](docs/CLOUDFLARE-AND-WEB-PLAYER.md)
- [Streaming Flow](docs/STREAMING-PATH.md) · [Anime & Optional Services](docs/ANIME-AND-PROFILES.md)
- [Zilean Tuning & Performance](docs/ZILEAN-TUNING.md) · [Safe Benchmarking](docs/BENCHMARKING.md)
- [Operations, Backups & Troubleshooting](docs/OPERATIONS.md)
