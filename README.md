# AIOStreams All-Local

**A self-hosted streaming stack for Stremio, Nuvio, and a built-in Web Player—with one guided portal to help bring the pieces together.**

Instead of configuring every addon and helper by hand, run the AIOStreams stack
and use its Setup Portal to connect your services, choose catalogs, and get the
links your players need. The stack combines stream search, metadata, subtitles,
local indexes, and optional anime support in one Docker Compose installation.

> “All-Local” describes where you run the stack—not where every stream or data
> source comes from. This is not a content provider: bring your own accounts and
> keys. Some catalogs, metadata, indexers, and playback sources rely on outside
> services.

**Jump to:** [How it works](#how-the-pieces-work-together) ·
[Anime support](#optional-anime-yomi-in-the-stack) ·
[Services](#services-at-a-glance) ·
[Install options](#pick-your-install-method)

## What you can do with it

- **Bring your own sources together.** AIOStreams searches the Debrid, Usenet,
  and indexer sources enabled in your setup, then filters, ranks, and removes
  duplicate results so you can choose what to play.
- **Browse a richer catalog.** AIOMetadata provides catalog and title details;
  Pictorium can add artwork and rating or quality overlays, while LumiereDB
  supplies a local title-search index.
- **Add subtitles.** BttrSubs is a subtitle addon in the stack. Connect the
  subtitle sources you use and install its manifest where you want subtitles.
- **Switch anime support on only when you want it.** The optional Yomi anime
  stack adds a Jikan-compatible API and a built-in anime catalog addon, without
  requiring the older MongoDB or Typesense sidecars.
- **Share a player without sharing portal access.** Create separate Web Player
  profiles with their own links and optional PINs for family or guests.
- **Reach your player from away.** Use the optional Cloudflare Tunnel or an
  existing reverse proxy for the player/addon endpoints you need. Keep the
  administration portal on a trusted network.

## How the pieces work together

1. **Set up the stack.** Open the portal at `http://localhost:8088`, enter the
   provider details you want to use, then choose **Connect my stack** to save and
   apply the settings.
2. **Add it to a player.** Copy the generated AIOStreams manifest link into
   Stremio or Nuvio. Add the AIOMetadata link too when you want its catalogs as
   a separate addon. The built-in Web Player is available through AIOStreams.
3. **Browse and search.** The player can request catalogs and title details from
   AIOMetadata, then ask AIOStreams to find streams for a selected title.
4. **Choose what to play.** AIOStreams searches the sources enabled in your
   profile and applies your filters and ranking. Playback uses the URL returned
   by the selected source; subtitles can be supplied by BttrSubs.

A successful search does not guarantee that every result will play. Availability
depends on the title, the configured provider, and the service returning it.

### What the supporting services do

- **AIOStreams** is the stream resolver and player/addon entry point. It combines
  enabled sources and applies your AIOStreams profile's filtering and ranking.
- **Prowlarr** manages torrent indexers; **Bypassarr (FlareSolverr API)** helps
  connect to indexers that use browser checks. **Zilean** provides local Debrid
  hash lookups, and **LumiereDB** supports local title search.
- **AIOMetadata** serves catalogs and metadata. **Pictorium** supplies poster
  artwork and overlays. Use the standalone metadata manifest when a player needs
  to reach catalogs directly; the portal also gives you the AIOStreams link.
- **BttrSubs** supplies subtitle search through its addon manifest. It is an
  optional part of the viewing experience, not a stream source.

You do not need to configure every service separately before trying the stack.
The portal is the normal place to connect providers and apply settings; the
services work together over the stack's private Docker network.

## Optional anime: Yomi in the stack

The **Anime Support** switch in the portal's Extras page enables Yomi-based
anime support. It starts the self-hosted Yomi Jikan-compatible API and makes
the integrated anime-meta Stremio addon available. Leave the switch off if you
do not need anime-specific catalogs or sources.

Yomi's API and addon use the same published image—
[`ghcr.io/ooflyeyesoo/yomi-api`](https://github.com/oOflyeyesOo/yomi-api)—and
one container. In the stack, the API is exposed on host port `8001` and the
addon on `7006`; internally, both are routes on the same service, also
reachable through the `anime-meta:8080` network alias.

Yomi provides the Jikan-compatible API, building on the
[AN0NCER/kagami-api](https://github.com/AN0NCER/kagami-api) fork. Its integrated
anime-meta addon brings anime-kitsu-inspired catalog browsing and cross-source
metadata into the same image—there is no separate anime-kitsu or anime-meta
container to install. It connects titles across **MAL, Kitsu, AniList, and
AniDB** IDs when a match is available, and can show trending, upcoming, OVA,
and special lists alongside AniList trending/popular catalogs. Title pages can
include episodes and IMDb season/episode references, plus a logo when the
mapping is available.

Fribb crosswalk data, Otaku-Mappings gap-fills, and AniBridge episode mappings
refresh in the background about once a day. Saved catalog snapshots and ID
links reduce repeat lookups, but this does not make anime browsing fully
offline: fresh API data and some optional metadata still need external sources.

### A quick comparison

| Approach | What you gain | What you take on |
| --- | --- | --- |
- **AIOStreams All-Local:** a guided portal and Compose stack connect the
  streaming, metadata, subtitle, and optional anime pieces. You still run and
  update it, provide accounts and keys, and rely on upstream services for data.
- **Assemble the same pieces yourself:** choose each component and how it fits.
  You also handle the networking, manifests, keys, storage, updates, and health
  checks across those separate pieces.
- **Use hosted services:** less infrastructure for you to install and maintain.
  In return, you rely on each provider's availability, policies, and feature set.

This project is for people who want the services under their own Docker host
and value one place to configure them. If you would rather not maintain a
server, a hosted option may be a better fit.

**Measured basics (Yomi, local):** image **217 MB** · **≈1 s** from container
start to healthy on an already-pulled image with an empty volume · warm
**manifest ≈3 ms** and warm **title page (kitsu:1) ≈258 ms** (medians of 5; a
cold title page took ≈2.6 s). Full comparison benchmarks:
[docs/BENCHMARKS.md](docs/BENCHMARKS.md)

---

## Setup portal screenshots

The portal brings setup, streaming connections, catalog choices, and service
health into one interface:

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
| Bypassarr (FlareSolverr API) | `8191` | Cloudflare bypass so protected indexers stay reachable | Always |
| Zilean | `8181` | Local Debrid Media Manager cache for hash lookups | Always |
| BttrSubs | `7000` | Local subtitles from OpenSubtitles, SubDL, SubSource, and YIFY | Always |
| LumiereDB | `8000` | Fast local metadata search powering catalogs | Always |
| PostgreSQL + Redis (shared) | internal | Databases and cache shared by the core services | Always |
| Yomi API (`jikan-api`) | `8001` | Your own lean Jikan-compatible anime database (SQLite) | Optional — anime |
| Yomi Anime Meta | `7006` | Anime catalogs and rich title pages inside your addon | Optional — anime |
| Cloudflare Tunnel (`cloudflared`) | internal | Publishes AIOStreams/AIOMetadata on your domain with TLS | Optional — tunnel |

---

Yomi API and Yomi Anime Meta are served by the same pulled Yomi image when the
optional anime toggle is enabled. PostgreSQL and Redis are shared internal
services; `cloudflared` is optional and is not required for local playback.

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
