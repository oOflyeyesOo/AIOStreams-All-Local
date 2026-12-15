# Anime Metadata Super-Addon Research — Superseded

**Status: superseded 2026-12-14.** The original version of this file was
corrupted during generation (duplicate headings, truncated sections,
unverifiable claims). It has been replaced with this short note. Do not
cite the original text; no copy of it is retained in the repo.

## What was actually verified (in-session, against local source/runtimes)

- AIOStreams routes `catalog` and `meta` requests to configured addons by
  advertised resource, type and ID prefix. `getMetaCandidates()` tries
  matching-prefix addons first, then general type support as fallback;
  `Wrapper.getMeta()` validates the first successful `{meta}` payload
  against `MetaSchema`. Metadata providers are not merged.
- AIOMetadata 4.2.3's general per-title metadata path (`getMeta.js` /
  `getAnimeMeta`) is hard-coded: preferred providers TMDB/TVDB/TVMaze/IMDb
  with Kitsu/Jikan fallback, no AniList detail branch and no general
  custom external meta hook. Custom *catalogs* are supported; AniList
  discovery exists (`anilist.fetchDiscover()`) but normalization requires
  a positive numeric `mal_id`, dropping AniList-only rows.
- The local AIOStreams manifest advertises `stream`, `catalog`, `meta`
  and `subtitles`; `stream` does not accept AniList IDs, so
  playback-compatible catalog IDs should prefer Kitsu/MAL/IMDb.
- Baseline web-player flow verified: `meta/anime/kitsu:1` returns Cowboy
  Bebop (series, 26 videos) before and after the Yomi switch.
- Yomi (Node/SQLite Jikan v4-compatible fork) replaced the PHP
  Jikan/Mongo/Typesense services as `jikan-api` in the local stack
  (AIO commit `2433008`, local branch only). Its `/v4/top/anime`
  pagination was corrected to MAL's `?limit=<offset>` contract.

## Explicitly not verified (do not reuse as facts)

- Dataset/license/provenance claims about third-party mapping projects
  (Anime_DB, Fribb anime-lists, anime-offline-database, Otaku-Mappings,
  ARM, shinkrodb, AniBridge, catalog addons, etc.). Any future work
  from those sources needs fresh, source-by-source verification
  (license first) before bundling or redistributing anything.

## Direction this enables

Richer anime catalogs + per-title metadata inside the existing AIO stack
only: an internal Yomi-backed catalog/meta addon configured into
AIOStreams (no client install, no new stream sources), validated
end-to-end through the local web player. See
`docs/superpowers/specs/2026-12-14-yomi-aio-integration-design.md`.

## Addendum 2026-12-14 — AniDB resolution + provider matrix (verified live)

Question: how to resolve `anidb:` IDs without anime-kitsu, from primary
sources only? Findings, each tested against the live service:

- **AniList GraphQL cannot do it.** `Media(idAnidb: 23)` and the
  `idAnidb` field both return HTTP 400 (`Unknown argument "idAnidb"` /
  `Cannot query field "idAnidb"`). AniList has no AniDB surface.
- **Kitsu filters cannot do it.** `filter[anidb_id]`, `filter[anidb]`,
  `filter[external_id]` and `filter[myanimelist_id]` all return 400
  "Filter not allowed". Kitsu mappings are one-way from a Kitsu ID.
- **Fribb/anime-lists must not be bundled.** The GitHub API reports
  `license: null` and there is no LICENSE file — no redistribution
  rights are granted, whatever the data quality.
- **cedya77/anime-offline-database is ODbL 1.0 + DbCL** (LICENSE read
  direct from the repo). Share-alike on derivative databases plus
  produced-work notices make bundling a derived mapping costlier than
  resolving at runtime. Not bundled.
- **Yuna relations API works for every direction** and is the same
  service the upstream anime-kitsu addon (`lib/id_convert.js`
  @1420ccb) uses for ID conversion:
  `GET relations.yuna.moe/api/v2/ids?source=anidb&id=23&include=kitsu,myanimelist,anilist`
  → `{"kitsu":1,"myanimelist":1,"anilist":1}` (verified live, along
  with myanimelist→kitsu and anilist→kitsu/myanimelist lookups).
- Direct AniDB API use needs a registered client; not used.

### Provider matrix in the internal addon (`docker/anime-meta`)

| Provider | Role | Verified |
|---|---|---|
| MAL via Yomi (local) | catalogs, full meta, characters | live stack |
| Kitsu API | mappings, rich episodes (title/airdate/thumbnail/runtime; `page[limit]` caps at 20) | live |
| AniList GraphQL | `anilist:`→MAL, trending/popular catalogs | live |
| Yuna relations | universal ID crosswalk incl. `anidb:` | live |
| AniDB (direct) | not used (no registered client); reached via Yuna | — |

Every external lookup degrades gracefully (null/[]), so a provider outage
falls back to synthesized episode videos or the next meta candidate
instead of failing the meta.
