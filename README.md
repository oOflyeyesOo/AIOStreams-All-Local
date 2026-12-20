# AIOStreams All-Local

![AIOStreams All-Local banner: Setup Portal connecting Debrid, Usenet, AIOMetadata, BttrSubs, Bypassarr, Zilean, and optional Yomi into Stremio, Nuvio, and the built-in Web Player](assets/aio-banner.svg)

**A self-hosted streaming stack for Stremio, Nuvio, and a built-in Web Player — with one Setup Portal to wire everything together.**

Instead of configuring a dozen containers and addon manifests by hand, run one Docker Compose stack and manage providers, catalogs, subtitles, anime, player profiles, health, logs, and backups from a single portal.

> **"All-Local" describes where you run the stack** — not where every stream or metadata source comes from. This is not a content provider: bring your own Debrid, Usenet, and metadata API keys.

**Jump to:** [What you get](#what-you-get) · [Screenshots](#setup-portal-screenshots) · [Quick start](#quick-start) · [Documentation](#documentation--deep-dives)

---

## What you get

- **Unified stream search (Debrid, Usenet, Hybrid).** AIOStreams queries your enabled providers, Prowlarr indexers, and local Zilean cache, then filters, deduplicates, and ranks results.
- **Guided Setup Portal (`:8088`).** Four themes (**Dark, Light, Ocean, Ember**), live readiness checks, container logs, benchmarks, backups, and an embedded **Service Viewer** that auto-logs into AIOStreams, AIOMetadata, BttrSubs, and Prowlarr.
- **Built-in Web Player & People profiles.** Launch `/watch/` straight from the portal or create separate shareable player links with optional PINs for family and guests — without exposing portal admin access.
- **Rich metadata & artwork.** AIOMetadata, Pictorium, and LumiereDB deliver catalogs, ratings, ClearLogos, and fast local title search.
- **Auto-wired subtitles & Cloudflare bypass.** BttrSubs auto-configures from your portal subtitle keys, and **Bypassarr** (drop-in `nodriver` + Chrome FlareSolverr API) keeps Cloudflare-gated indexers reachable.
- **Optional Yomi anime stack.** Toggle **Anime Support** in **Extras** to run one lightweight container (`~256 MiB`) serving both a Jikan v4-compatible API and `anime-meta` Stremio catalogs.
- **Optional remote access.** Publish only your player and metadata endpoints through Cloudflare Tunnel or a reverse proxy while keeping the Setup Portal on your LAN.

---

## Setup portal screenshots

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
      <strong>Services &amp; Health — Fleet status &amp; controls</strong><br>
      <a href="docs/screenshots/portal-services.png"><img src="docs/screenshots/portal-services.png" alt="Portal Services &amp; Health — Service fleet and status flow" width="100%"></a>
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

- [Services & Architecture](docs/SERVICES-AND-ARCHITECTURE.md) — 13-service overview, ports, Yomi/Bypassarr/BttrSubs details, and exposure rules
- [Documentation Index](docs/README.md) — Full map of all guides
- [Deployment Options](DEPLOYMENT.md) · [Deployment Matrix](docs/DEPLOYMENT-MATRIX.md) — Source, manager, and packaged installs
- [Guided LXC Setup](docs/LXC-GUIDED-SETUP.md) · [LXC Update Runbook](docs/LXC-UPDATE-RUNBOOK.md) — Proxmox LXC installs and upgrades
- [Cloudflare Tunnel & Web Player](docs/CLOUDFLARE-AND-WEB-PLAYER.md) — Remote access, custom domains, and reverse proxies
- [Compose Services & Ports](COMPOSE.md) · [Streaming Flow](docs/STREAMING-PATH.md) · [Anime Options](docs/ANIME-AND-PROFILES.md)
- [Operations & Troubleshooting](docs/OPERATIONS.md) · [Zilean Tuning](docs/ZILEAN-TUNING.md) · [Benchmarks](docs/BENCHMARKS.md)
