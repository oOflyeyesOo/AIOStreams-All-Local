# AIOStreams All-Local

![AIOStreams All-Local banner: Setup Portal connecting Debrid, Usenet, AIOMetadata, BttrSubs, Bypassarr, Zilean, and optional Yomi into Stremio, Nuvio, and the built-in Web Player](assets/aio-banner.svg)

<div align="center">

**A self-hosted streaming stack for Stremio, Nuvio, and a built-in Web Player — with one Setup Portal to wire everything together.**

![Docker Compose](https://img.shields.io/badge/Docker%20Compose-One%20Stack-2496ED?style=flat-square&logo=docker&logoColor=white)
![Proxmox LXC](https://img.shields.io/badge/Proxmox%20LXC-Guided%20Installer-E57000?style=flat-square&logo=proxmox&logoColor=white)
![Transcoder](https://img.shields.io/badge/Transcoder-NVENC%20%7C%20QSV%20%7C%20VAAPI%20%7C%20CPU-10B981?style=flat-square)
![Portal](https://img.shields.io/badge/Setup%20Portal-4%20Themes-7C3AED?style=flat-square)

[Features](#features) · [Screenshots](#setup-portal-screenshots) · [Quick start](#quick-start) · [Documentation](#documentation--deep-dives)

</div>

Instead of configuring a dozen containers and addon manifests by hand, run one Docker Compose stack and manage providers, catalogs, subtitles, anime, transcoding, player profiles, health, logs, and backups from a single portal.

> **"All-Local" describes where you run the stack** — not where every stream or metadata source comes from. This is not a content provider: bring your own Debrid, Usenet, and metadata API keys.

---

## Features

### Stream search & playback
- **Debrid, Usenet, and Hybrid modes.** Connect Real-Debrid, TorBox, Premiumize, AllDebrid, Debrid-Link, EasyDebrid, Offcloud, Seedr, EasyNews, and direct Usenet/Newznab servers—with optional PAR2 rebuild and configurable connections/SSL—or combine Debrid and Usenet in Hybrid mode.
- **Filtering, ranking & deduplication.** AIOStreams merges results from your providers, Prowlarr indexers, and Zilean's local DMM cache, removes duplicate info-hashes, and ranks streams by preferred resolution, result limits, and scraper timeouts.
- **Built-in Web Player (`/watch/`) & Jellyfin bridge.** Stream straight from your browser or compatible Jellyfin clients with optional root-URL redirect, episode pre-caching, auto-play next episode, failover pre-cache, "Are you still there?" prompts, and on-playback `ffprobe` media-info probing.
- **Built-in GPU/CPU media transcoder (`aio-transcoder`).** Automatically transcodes incompatible browser audio/video codecs (AC3, DTS, TrueHD, HEVC) into browser-ready HLS on port `3001` with **NVENC / Intel QSV / VAAPI** hardware acceleration and automatic `libx264` CPU fallback, HDR-to-SDR tone-mapping, 720p ABR ladder, PGS/VOBSUB bitmap subtitle burn-in, `.vtt` extraction, and live telemetry.
- **Optional Live TV (IPTV).** Enable M3U playlists, XMLTV EPG guides, or Xtream server connections directly in your AIOStreams configuration.
- **Shareable People profiles.** Create separate player links (`/alex`, `/u/alex/manifest.json`) with optional PINs and `Locked` vs. `Customizer` roles for family or guests—without exposing portal admin access.

### Catalogs, artwork & tracking
- **One-click metadata presets.** Switch between Tamtaro Complete (with Anime), Tamtaro Standard, or Grabberhawk presets in AIOMetadata, or customize every catalog, TMDB/TVDB/Fanart/MDBList/RPDB/Gemini AI key, and cache warmup directly inside the portal.
- **Pictorium overlays & LumiereDB search.** Add rating/quality badges to posters with Pictorium and power fast local title search and autocomplete suggestions with LumiereDB.
- **Watch tracking & scrobbling.** Connect **Trakt**, **Simkl**, and **AniList** accounts so playback progress and watch history stay synced across devices.
- **Auto-wired subtitles (BttrSubs).** Save your OpenSubtitles, SubDL, SubSource, or Wyzie keys once in the portal and BttrSubs is automatically configured and wired into AIOStreams.

### Optional anime stack (Yomi)
- **Single-switch local anime pipeline.** Toggle **Anime Support** on the **Extras** page to run one lightweight Yomi container (`~256 MiB`) serving both a Jikan v4-compatible API and `anime-meta` Stremio catalogs, plus optional native anime torrent sources (Anime Tosho, nekoBT, TsukiHime).
- **Cross-ID matching & rich metadata.** Links titles across MAL, Kitsu, AniList, AniDB, TVDB, and IMDb using Fribb crosswalks, Otaku-Mappings, and AniBridge episode mappings, with live crosswalk/cache telemetry in the portal.
- **AniSkip intro & outro timestamps.** Includes a built-in `/api/aniskip` endpoint with an interactive episode tester for MPV and compatible players.

### Indexers & Cloudflare bypass
- **Prowlarr + Bypassarr (`nodriver` + real Chrome).** Drop-in FlareSolverr `/v1` replacement with `cf_clearance`/Turnstile caching, optional `HTTP_PROBE_FIRST` fast path, live `/stats` telemetry, and one-click **Quick Probe ⚡** testing.
- **Zilean DMM cache.** Local Debrid Media Manager hash index with configurable scrape schedules, Lucene search, batch tuning, and CPU/memory controls.

### Portal, operations & remote access
- **4 themes & auto-login Service Viewer.** Switch between **Dark, Light, Ocean, and Ember** and open AIOStreams, AIOMetadata, BttrSubs, Prowlarr, and Pictorium inside the portal without re-entering credentials, with full keyboard shortcut navigation (`?`).
- **Fleet health, logs & benchmarks.** Monitor live container CPU/RAM/latency, inspect redacted logs, run end-to-end playback, reachability & benchmark checks, export diagnostics reports, and tune per-service memory limits.
- **Backups, portability & remote access.** Export/import redacted config JSONs or encrypted bundles, schedule settings snapshots, create manual PostgreSQL/SQLite archives, and optionally publish only your player/metadata endpoints through Cloudflare Tunnel (with DNS/CNAME helpers) or an existing reverse proxy while keeping `:8088` on your LAN.
- **Proxmox LXC appliance features.** Guided installer supports unprivileged containers, GPU passthrough, automatic self-healing watchdog, and hourly disk-usage alerts (with optional Discord webhook notifications).

---

## Maintenance in the portal

- **Streaming** lets you choose a provider mode and check credentials before setup. Recheck saved keys when a provider account changes. A successful check confirms access at that moment. It cannot guarantee playback.
- **Services & Health** shows service availability and live telemetry. Run diagnostics to inspect failures before restarting services.
- **Tools → Maintenance → Backups** schedules daily or weekly snapshots of `.env` and player preferences. Select **Off** to disable them. The first run is one full interval after scheduling. Keep the backup directory private because it contains credentials. Create and verify a full archive separately before database changes.
- **Tools → Maintenance → Updates** lets you run application updates on demand or weekly. Weekly updates start disabled. The controller checks eligible healthy applications against their configured image references, respects release pins, and skips local builds and databases. New major versions or digest changes require updating the deployment references. Before replacing an image it verifies a settings snapshot and tags the current image locally. If startup fails, it attempts to restore the previous image and stops weekly updates. **Roll back images** uses those local tags. It cannot reverse database migrations.

## Setup portal screenshots

Choose a theme in the top-right corner of the portal. Your browser remembers it across pages and visits. Select any screenshot to see it at full size. These examples use sample data.

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>Home · Dark</strong><br>
      <a href="docs/screenshots/portal-home.png"><img src="docs/screenshots/portal-home.png" alt="Home in the Dark theme — Guided setup and playback checks" width="100%"></a>
    </td>
    <td width="50%" valign="top">
      <strong>Streaming · Ember</strong><br>
      <a href="docs/screenshots/portal-streaming.png"><img src="docs/screenshots/portal-streaming.png" alt="Streaming in the Ember theme — Debrid, Usenet and hybrid accounts" width="100%"></a>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Catalog &amp; playback · Light</strong><br>
      <a href="docs/screenshots/portal-catalog.png"><img src="docs/screenshots/portal-catalog.png" alt="Catalog &amp; playback in the Light theme — Metadata presets and provider keys" width="100%"></a>
    </td>
    <td width="50%" valign="top">
      <strong>Services &amp; Health · Ocean</strong><br>
      <a href="docs/screenshots/portal-services.png"><img src="docs/screenshots/portal-services.png" alt="Services &amp; Health in the Ocean theme — Service status, logs and restart controls" width="100%"></a>
    </td>
  </tr>
</table>

---

## Quick start

A host with **4 GB+ RAM** is recommended for the core stack.

### Option 1: Proxmox LXC (Guided Installer)

For **Proxmox VE 8 or 9**, run the guided installer on your Proxmox host to provision an unprivileged LXC container with Docker ready:

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
bash scripts/proxmox-lxc.sh
```

See [Guided LXC Setup](docs/LXC-GUIDED-SETUP.md) for unattended installs and GPU passthrough.

### Option 2: Docker Compose (Linux, macOS, or Windows)

```sh
git clone https://github.com/oOflyeyesOo/AIOStreams-All-Local.git
cd AIOStreams-All-Local
./setup.sh start
```

On Windows PowerShell:

```powershell
.\setup.ps1 -Start
```

Open **`http://localhost:8088`**, add your Debrid/Usenet and **TMDB API** keys, choose **Connect my stack**, and copy your manifest links (or click **Open Player ↗**).

### Option 3: Portainer or Dockge (No Git Required)

Deploy [`compose.manager.yml`](compose.manager.yml) in Portainer or Dockge, set `ADDON_PASSWORD` and your internal stack secrets, and open **`http://YOUR-SERVER:8088`**. See [Deployment Options](DEPLOYMENT.md) for details.

---

## Documentation & deep dives

| Topic | Guide |
| :--- | :--- |
| **Architecture & services** | [Services & Architecture](docs/SERVICES-AND-ARCHITECTURE.md) — service overview, ports, Yomi/Bypassarr/BttrSubs/Transcoder details |
| **Install & deploy** | [Deployment Options](DEPLOYMENT.md) · [Deployment Matrix](docs/DEPLOYMENT-MATRIX.md) · [Compose Services & Ports](COMPOSE.md) |
| **Proxmox LXC** | [Guided LXC Setup](docs/LXC-GUIDED-SETUP.md) · [LXC Update Runbook](docs/LXC-UPDATE-RUNBOOK.md) |
| **Remote access & player** | [Cloudflare Tunnel & Web Player](docs/CLOUDFLARE-AND-WEB-PLAYER.md) · [Streaming Flow](docs/STREAMING-PATH.md) |
| **Anime & operations** | [Anime Options](docs/ANIME-AND-PROFILES.md) · [Operations & Troubleshooting](docs/OPERATIONS.md) · [Zilean Tuning](docs/ZILEAN-TUNING.md) · [Benchmarks](docs/BENCHMARKS.md) |
| **All docs** | [Documentation Index](docs/README.md) |
