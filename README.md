# AIOStreams All-Local

**Your private, self-hosted streaming backend for Stremio, Nuvio, and the built-in Web Player — set up in minutes from one guided portal, without wiring containers or copying API keys by hand.**

Self-hosting a fast streaming setup usually means juggling a dozen dashboards, initializing databases manually, and tweaking settings just to keep playback smooth. **AIOStreams All-Local** brings everything together in one stack and a single **Setup Portal (`http://localhost:8088`)**.

---

## Why AIOStreams All-Local?

- **One setup instead of a dozen dashboards** — Enter your keys once in the Setup Portal and click **Connect my stack**. Every service is configured and linked for you automatically.
- **Fast, private stream discovery** — Combines your Debrid or Usenet accounts with local hash caching (**Zilean**), local torrent indexing (**Prowlarr** + **FlareSolverr**), and local title matching (**LumiereDB**) so you aren't waiting on overloaded public scrapers.
- **Smooth playback during background updates** — Background catalog and index updates are tuned to stay out of the way of active streaming, with a one-click pause switch whenever you need it.
- **Works right away with minimal keys** — Only a Debrid/Usenet account and a free **TMDB API key** are needed to start; optional providers fall back cleanly without errors.
- **Easy remote access & family sharing** — Built-in Cloudflare Tunnel support for streaming away from home, plus isolated Web Player invite links with optional PINs for family or guests.

---

## What's Included

- **Stream Orchestration & Subtitles** — **AIOStreams** deduplicates, filters, and ranks streams from Debrid, Usenet, **Zilean**, and **Prowlarr** (with **FlareSolverr**), paired with **BttrSubs** for synced subtitles.
- **Rich Catalogs & Dynamic Posters** — **AIOMetadata**, **Pictorium**, and **LumiereDB** deliver fast local search, curated catalogs, and dynamic rating/quality poster overlays.
- **Optional Self-Hosted Anime** — Enable the Anime toggle in the Setup Portal (`AIO_ANIME_REPLICAS=1`) to run the lean local anime stack — **Yomi** (your own Jikan-compatible anime database in one small Node + SQLite container) and **Yomi Anime Meta** (rich anime catalogs and title pages built into your existing addon — MAL/Kitsu/AniList/AniDB IDs, logos, and episode lists with IMDb bridging). Dataset lists refresh nightly in the background, so everyday browsing stays fast and mostly offline. No MongoDB, no Typesense — just two small containers. Leave it off on very small VMs.
- **All-in-One Setup Portal (`http://localhost:8088`)** — Manage everything from one place:
  - **Home** — Stack overview, **Connect my stack**, and your Stremio / Nuvio manifest links.
  - **Streaming** — Debrid, Usenet, and indexer connections.
  - **Catalog & playback** — Metadata providers, poster overlays, and subtitle preferences.
  - **Extras** — Optional services such as the lean local anime stack (**Yomi API** and **Yomi Anime Meta**, gated by `AIO_ANIME_REPLICAS=1`).
  - **Access & Network** — Custom domains, reverse-proxy snippets, and Cloudflare Tunnel controls.
  - **Services & Health** — Inspect, restart, or troubleshoot individual services and view live health telemetry.
  - **People** — Create family or guest Web Player profiles with optional PINs.
  - **Tools** — Backups, restore, cache cleanup, memory limits, and config import/export.

### Portal Screenshots

<table>
  <tr>
    <td width="50%">
      <strong>Home — Guided setup &amp; Addon Hub</strong><br>
      <a href="docs/screenshots/portal-home.png"><img src="docs/screenshots/portal-home.png" alt="Portal Home — Guided setup and Addon Hub" width="100%"></a>
    </td>
    <td width="50%">
      <strong>Streaming — Debrid, Usenet &amp; Hybrid</strong><br>
      <a href="docs/screenshots/portal-streaming.png"><img src="docs/screenshots/portal-streaming.png" alt="Portal Streaming — Debrid, Usenet, and Hybrid modes" width="100%"></a>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>Catalog &amp; playback — Metadata, posters &amp; tuning</strong><br>
      <a href="docs/screenshots/portal-catalog.png"><img src="docs/screenshots/portal-catalog.png" alt="Portal Catalog &amp; playback — Metadata presets and tuning" width="100%"></a>
    </td>
    <td width="50%">
      <strong>Services &amp; Health — 13-service fleet &amp; status flow</strong><br>
      <a href="docs/screenshots/portal-services.png"><img src="docs/screenshots/portal-services.png" alt="Portal Services &amp; Health — Service fleet and status flow" width="100%"></a>
    </td>
  </tr>
</table>

---

## Services at a Glance

| Service | Port | What it does | Runs |
|---|---|---|---|
| Setup Portal (`aio-portal`) | `8088` | One-page setup, provisioning, health, logs, backups, restarts | Always |
| AIOStreams | `3001` | Aggregates debrid/Usenet/torrent streams, dedupes and ranks them | Always |
| AIOMetadata | `4005` | Catalogs, posters, ratings, and title pages for Stremio/Nuvio | Always |
| Pictorium | `8090` | Poster artwork and metadata enrichment for catalogs | Always |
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

## Pick Your Install Method

A host with **4 GB+ RAM** is recommended for the core stack.

### Option 1: Proxmox LXC (Guided Installer)

Best if you run **Proxmox VE 8 or 9**. Run the guided installer on your Proxmox host to create a hardened, unprivileged LXC container with Docker ready to go:

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
bash scripts/proxmox-lxc.sh
```

You can skip provider keys during the prompt and finish setup in the Setup Portal later. See the [Guided LXC Setup](docs/LXC-GUIDED-SETUP.md) for unattended installs and GPU passthrough options.

### Option 2: Docker Compose (Linux, macOS, or Windows)

Best if you already have **Git** and **Docker Engine / Docker Desktop** (with Compose v2):

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
./setup.sh start
```

On Windows PowerShell:

```powershell
.\setup.ps1 -Start
```

1. Open **`http://localhost:8088`** in your browser.
2. Add your Debrid/Usenet key and **TMDB API key** (plus any optional extras), then click **Connect my stack**.
3. Copy your **AIOStreams** and **AIOMetadata** manifest URLs from **Home** into Stremio or Nuvio.

### Option 3: Portainer or Dockge (No Git Required)

Best if you manage Docker from a web UI:

1. Create a new Compose stack in Portainer or Dockge and paste the contents of [`compose.manager.yml`](compose.manager.yml).
2. Set `ADDON_PASSWORD` and your internal stack secrets in the stack's environment variables.
3. Deploy the stack and open **`http://YOUR-SERVER:8088`** on your local network to finish setup.

See [Deployment Options](DEPLOYMENT.md) for the required environment variables and step-by-step manager instructions.

---

## Documentation & Deep Dives

Technical details—including port mappings, environment variable tables, architecture, and tuning—live in the docs:

| Port | Service | Exposure Recommendation |
|---|---|---|
| **`8088`** | **Setup Portal (`aio-portal`)** | **LAN / VPN / localhost only** — never expose publicly without authentication and firewalling. |
| **`3001`** | **AIOStreams** | Expose via Cloudflare Tunnel or reverse proxy (`BASE_URL`) for remote Stremio / Nuvio playback. |
| **`4005`** | **AIOMetadata** | Expose via Cloudflare Tunnel or reverse proxy (`AIOMETADATA_HOST`) for remote catalog browsing. |
| **`7006` / `8001`** (optional) | **Yomi Anime Meta / Yomi API** | Off unless anime is enabled; expose like `4005` only if you want remote anime catalogs. |
| Internal (`9696`, `8181`, `8191`, `7000`, `8000`, `8090`, `5432`, `6379`) | Supporting Services | Bound to `127.0.0.1` (`INTERNAL_BIND_IP`) by default; accessible safely inside the Portal's Service Viewer. |

- [Documentation Index](docs/README.md) — Full map of all guides
- [Deployment Options](DEPLOYMENT.md) · [Deployment Matrix](docs/DEPLOYMENT-MATRIX.md) — Compare source, manager, and packaged installs
- [Guided LXC Setup](docs/LXC-GUIDED-SETUP.md) — Proxmox LXC options, unattended flags, and GPU passthrough
- [Cloudflare Tunnel & Web Player](docs/CLOUDFLARE-AND-WEB-PLAYER.md) — Remote access, custom domains, and reverse proxies
- [Compose Services & Ports](COMPOSE.md) — Service roles, internal ports, and optional replicas
- [Streaming Flow](docs/STREAMING-PATH.md) · [Anime Options](docs/ANIME-AND-PROFILES.md) — How requests move through the stack and how to enable anime services
- [Operations & Troubleshooting](docs/OPERATIONS.md) · [Zilean Tuning](docs/ZILEAN-TUNING.md) — Backups, security, logs, and performance tuning
