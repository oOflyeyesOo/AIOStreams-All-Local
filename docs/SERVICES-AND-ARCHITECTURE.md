# Services & Architecture

This guide explains how the containers in **AIOStreams All-Local** work together, what each service does, and which ports should stay private vs. exposed.

## How the pieces work together

1. **Set up the stack.** Open the Setup Portal at `http://localhost:8088`, enter your Debrid/Usenet and metadata keys, then choose **Connect my stack** to save and apply the configuration.
2. **Connect a player.** Copy your generated **AIOStreams** manifest URL into Stremio or Nuvio, or launch the built-in **Web Player** (`/watch/`) directly from the portal. Add the **AIOMetadata** manifest URL when you want its catalogs as a standalone addon.
3. **Browse and search.** Players fetch catalogs, artwork, and title pages from AIOMetadata (enriched by Pictorium, LumiereDB, and optional Yomi anime catalogs), then query AIOStreams for streams.
4. **Resolve and play.** AIOStreams searches your enabled Debrid, Usenet, and indexer sources, deduplicates and ranks the results, and hands the chosen stream to your player alongside subtitles from **BttrSubs**.

> A successful search does not guarantee that every result will play. Playback availability depends on the title, your configured providers, and the upstream source.

---

## Services at a glance

| Service | Host Port | What it does | Runs |
|---|---:|---|---|
| Setup Portal (`aio-portal`) | `8088` | Guided setup, auto-login Service Viewer, health, logs, backups, restarts | Always |
| AIOStreams | `3001` | Aggregates Debrid/Usenet/torrent streams, deduplicates and ranks results, serves `/watch/` Web Player | Always |
| AIOMetadata | `4005` | Catalogs, posters, ratings, and title pages for Stremio and Nuvio | Always |
| Pictorium | `8090` | Poster artwork and rating/quality badge enrichment | Always |
| Prowlarr | `9696` | Torrent indexer manager feeding stream search | Always |
| Bypassarr (`flaresolverr`) | `8191` | Real Chrome (`nodriver`) Cloudflare solver compatible with the FlareSolverr `/v1` API | Always |
| Zilean | `8181` | Local Debrid Media Manager cache for fast hash lookups | Always |
| BttrSubs | `7000` | Subtitle addon auto-wired with your portal keys (OpenSubtitles, SubDL, SubSource, Wyzie) | Always |
| LumiereDB | `8000` | Local title-search database powering fast metadata lookups | Always |
| PostgreSQL + Redis (shared) | internal | Shared database and cache backend for core services | Always |
| Yomi API (`yomi`) | `8001` | Self-hosted Jikan v4-compatible anime API (SQLite + daily crosswalk refresh) | Optional (`AIO_ANIME_REPLICAS=1`) |
| Yomi Anime Meta | `7006` | Anime catalogs and rich title pages served from the same `yomi` container (`anime-meta:8080`) | Optional (`AIO_ANIME_REPLICAS=1`) |
| Cloudflare Tunnel (`cloudflared`) | internal | Publishes AIOStreams/AIOMetadata on your custom domain with TLS | Optional (`AIO_TUNNEL_REPLICAS=1`) |

---

## Optional integrations in depth

### Yomi (Anime API & Anime Meta)

Enabling **Anime Support** on the portal's **Extras** page starts [`ghcr.io/ooflyeyesoo/yomi`](https://github.com/oOflyeyesOo/yomi) (`AIO_ANIME_REPLICAS=1`). One Node + SQLite container serves both:
- **Jikan v4-compatible API** on host port `8001` (`/v4/*`, `/health`).
- **Stremio anime addon** on host port `7006` (`/manifest.json`, `/catalog/*`, `/meta/*`, also aliased internally as `anime-meta:8080`).

Yomi links titles across **MAL, Kitsu, AniList, and AniDB** using Fribb crosswalks, Otaku-Mappings gap-fills, and AniBridge episode mappings (refreshed daily in the background).

> **TMDB keys:** `TMDB_API_KEY` is a TMDB **v3 API key**, whereas `YOMI_TMDB_TOKEN` is an optional TMDB **v4 Read Access Token** (`Authorization: Bearer <token>`). Leave `YOMI_TMDB_TOKEN` blank unless you specifically want Yomi to call TMDB v4 with a Bearer token.

**Measured local baseline (Yomi):** image **217 MB** · **~1 s** container start to healthy · warm **manifest ~3 ms** · warm **title page (`kitsu:1`) ~258 ms** (see [BENCHMARKS.md](BENCHMARKS.md)).

### Bypassarr (FlareSolverr API)

Bypassarr (`flaresolverr`, host port `8191`) replaces stock Selenium-based FlareSolverr with `nodriver` + real Chrome, exposes `/stats` (`/stats?format=json`), and can be tested directly from the portal's **Services & Health** page via **Quick Probe ⚡** or tuned via `BYPASSARR_HTTP_PROBE_FIRST`.

### BttrSubs (Subtitles)

When you save subtitle API keys (`OPENSUBTITLES_API_KEY`, `SUBDL_API_KEY`, `SUBSOURCE_API_KEY`, `WYZIE_API_KEY`) in the portal, bootstrap automatically logs into BttrSubs, generates `BTTRSUBS_MANIFEST_URL`, and wires it into AIOStreams. Opening BttrSubs from **Services & Health → Open UI** auto-authenticates through the portal proxy.

---

## Port exposure & security recommendations

| Port | Service | Exposure recommendation |
|---|---|---|
| **`8088`** | Setup Portal (`aio-portal`) | **LAN / VPN / localhost only** — never expose publicly without authentication and firewalling. |
| **`3001`** | AIOStreams | Expose via Cloudflare Tunnel or reverse proxy (`BASE_URL`) for remote Stremio / Nuvio playback. |
| **`4005`** | AIOMetadata | Expose via Cloudflare Tunnel or reverse proxy (`AIOMETADATA_HOST`) for remote catalog browsing. |
| **`7006` / `8001`** | Yomi Anime Meta / Yomi API | Off unless anime is enabled; expose only if you want remote anime catalogs. |
| `9696`, `8181`, `8191`, `7000`, `8000`, `8090`, `5432`, `6379` | Supporting services | Bound to `127.0.0.1` (`INTERNAL_BIND_IP`) by default; manage safely inside the Portal's **Service Viewer**. |
