# Benchmarks & comparisons

Honest numbers and a fair feature comparison to help you choose. Every cell is
marked **V** (verified against a named source) or **U** (unverified in this
document). Documented ≠ measured: nothing here was measured against a hosted
service, and no speed headline is claimed against tools we did not run.

Comparator set (main tools/upstream only): **Yomi** (this stack), **hosted
Jikan / Tenrai**, upstream **kagami-api**, **TheBeastLT stremio-kitsu-anime**,
and **AIOMetadata**.

## Measured basics (Yomi, local, 2026-12-15)

Measured on this development host against the pulled image
`ghcr.io/ooflyeyesoo/yomi-api:latest` (digest
`sha256:3d99e86304b166cf7095556d21e97a019accd60c82f4c5b48ae1f6333fb40273`),
empty temp data volume, `PORT=8080` (as in `compose.manager.yml`; the image
itself defaults to port 3000 when unset). Temp containers/volumes were removed
after each run.

| What | Result | Conditions |
| --- | --- | --- |
| Image size | **217 MB** (216,658,549 bytes) | `docker pull` + `docker image inspect`, exit 0 |
| Startup to healthy | **1.19 s / 0.97 s** (n=2) | Stopwatch before `docker run`, polls `/health` every 500 ms until 200; image already pulled, empty volume. Not merged with create-to-start. |
| `/manifest.json` warm latency | **3.09 ms** median | 5 sequential samples, 1 warmup excluded, 4 s timeout |
| Title page `kitsu:1` warm latency | **257.70 ms** median | 5 sequential samples, 1 warmup excluded |
| Title page `kitsu:1` cold (first hit) | **≈2.6 s** (2636 ms / 2661 ms, n=2 fresh containers) | Reported separately, never averaged with warm values |

The cold title-page cost is an upstream fetch on first request; the Jikan API
cache (7-day TTL + stale grace) makes repeat views warm. One unexplained note:
the `kitsu:1` meta body differed between runs (11,852 vs 13,247 bytes) —
cause unverified (async enrichment timing suspected), so no size claim is made.

Full in-stack suite (all services, medians, container snapshot) — run to
populate:

```sh
docker exec aio-portal python3 /app/tests/benchmark_system.py --runs 5 --timeout 4
```

See [BENCHMARKING.md](BENCHMARKING.md) for methodology. Rules kept here:
bounded runs/timeouts, local-only by default, first-hit and cached values
never averaged, startup-to-healthy never merged with create-to-start.

## Feature comparison

| Deciding feature | Yomi (ours) | Hosted Jikan / Tenrai | kagami-api (upstream) | stremio-kitsu-anime | AIOMetadata |
| --- | --- | --- | --- | --- | --- |
| Install pieces | V — 1 container; API + addon in the same image | V (documented) — hosted, 0 local | V — self-hosted Node app (`npm start`, :3000) | V — 1 addon app | V — 1 service in this stack |
| Data sources | V — MAL via Jikan-compatible API + Kitsu/AniList/AniDB resolution | V (documented) — MAL anime/manga | V — direct MAL scraping, no dependency on api.jikan.moe | V — Kitsu + anime-offline-database synonyms | U — beyond its stack role |
| Catalogs | V — 12 addon catalogs (top-airing/popular/rating/top-movie, search, last-videos, AniList trending/popular, Kitsu trending/upcoming/OVA/special) | U | V — REST only, Tunime endpoints (not a full Jikan v4 port) | V — All / Top Rated / Most Popular / Trending | U — not inspected here |
| Search | V — required-`search` catalog over the API | U | V — `GET /v4/anime?q=…` full filter set | V — in-memory index of every Kitsu title, rebuilt weekly | U |
| ID spaces | V — `kitsu:` `mal:` `anilist:` `anidb:` | U | V — MAL IDs (Jikan v4 paths) | V — `kitsu:{id}`, episodes `kitsu:{id}:{ep}` | U |
| Episode IMDb bridging | V — title pages can carry IMDb season/episode refs | U | U | U | U |
| Logos / artwork | V — logo when a mapping is available; optional Fanart key | U | U | U | V — posters/ratings in its stack role |
| Watchlist / tracking | U — no account sync claimed | U | U | U | U |
| Freshness | V — Fribb/Otaku/AniBridge datasets refresh ~daily in the background; API cache 7-day TTL + stale grace | U | V — per-endpoint TTLs (static 7d, search 1d, seasons/now 6h) | V — search index weekly; configurable TTLs | U |
| Offline behavior | V — snapshots reduce repeat lookups; **not** fully offline | U (hosted ⇒ network needed) | V — stale-on-error serves last cached copy | U | U |
| Browse-time external calls | V (measured) — cold meta ≈2.6 s upstream fetch; warm ≈258 ms | U — not probed (needs your approval) | V (documented) — request coalescing + cache; timing U | U | U |
| Keys needed | V — none required for core; optional Fanart key | U | V — none stated | V — none stated; optional Mongo URI | U |
| Maintenance | V — you run/update 1 container; optional in this stack | V (documented) — provider-run | V — you run it | V — you run/host it | V — part of the stack you run |
| License | V — MIT | U | V — MIT | V — Apache-2.0 | U |

Sources: Yomi rows from `yomi-api` source (`src/addon/router.js`) and this
repo's compose/README; kagami-api and stremio-kitsu-anime rows from their
GitHub READMEs (fetched 2026-12-15); Tenrai rows from tenrai.org
documentation (no WAN/API probe was made).

Tenrai note: its docs give base URL `https://api.tenrai.org/v1` (claimed Jikan
v1-compatible, 120 req/min/IP, 4 req/s — documented claims). This repo's
compose defaults `JIKAN_API_BASE` to `https://api.tenrai.org/v4`; whether
Tenrai aliases `/v4` is **unverified** — treat Tenrai as `/v1` until checked.
Hosted `api.jikan.moe` was discontinued 2026-10-01 (verified via AIOMetadata
docs).

## Where the others beat Yomi

- **kagami-api** documents stale-on-error serving, per-endpoint TTLs, request
  coalescing, and an `X-Cache` header — aimed exactly at the slow first-hit
  problem measured above (~2.6 s cold title page). Kagami was not measured
  here, so no speed headline vs Yomi is claimed.
- **stremio-kitsu-anime** ships a weekly-rebuilt in-memory search index over
  every Kitsu title, with synonym data.
- **Tenrai / hosted Jikan** removes local install and upkeep entirely.
- **AIOMetadata** is broader than anime-only: general catalogs, posters, and
  ratings for the whole stack.

Yomi's edge is integration: one pulled image serves both the
Jikan-compatible API and the Stremio addon inside the existing Compose stack,
with cross-source MAL/Kitsu/AniList/AniDB IDs — not raw cold-cache speed.

## Explicitly not benchmarked

- Public `api.jikan.moe` (discontinued), kagami-vs-Yomi headline speed,
  concurrency/throughput, and any Tenrai WAN figures (design-only until you
  approve probing it; any future probe would be low-rate, sequential, and
  labelled "not comparable to LAN medians").
- The full in-stack `benchmark_system.py` suite was not run for this document;
  its rows stay "run … to populate" above.
