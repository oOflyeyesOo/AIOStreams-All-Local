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
- **Fribb/anime-lists has no license file** (GitHub API: `license: null`).
  The stack owner explicitly authorized using it on 2026-12-14 (it is
  widely used by many anime projects), so it is adopted as a pinned,
  build-time dataset with attribution — see provider matrix below.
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
| AniDB (direct) | not used (no registered client); reached via Yuna/Fribb | — |
| Fribb anime-lists | local crosswalk (build-time pinned extract: mal/anilist/kitsu/anidb tuples) | dataset fetched in Docker build |

Every external lookup degrades gracefully (null/[]), so a provider outage
falls back to synthesized episode videos or the next meta candidate
instead of failing the meta.

### Multi-source projects surveyed (the ones originally submitted)

- **DigiZik/animes-season-addon** — an AIOMetadata-tested catalog addon
  built on AniList open data (season catalogs); license `null` on
  GitHub. Catalog *ideas* mirrored (seasonal browsing already covered
  via Yomi seasons + AniList trending); no code/data taken.
- **jaruba/stremio-anime-catalogs** (MIT) — static Stremio catalogs
  sourced from MAL/AniDB/AniList/Kitsu. Catalog-definition reference
  only; our catalogs are generated live from Yomi/AniList instead.
- **anibridge/anibridge-mappings** (MIT) — curated YAML mapping edits
  with versioned generated releases. Viable alternative crosswalk;
  Fribb chosen because its full JSON (7.5 MB, pinned commit in the
  Dockerfile) drops in directly and also carries imdb/livechart/simkl
  IDs for future enrichment.
- **shinkro/shinkrodb** (MIT) — a Go tool that builds its own offline
  anime-DB from upstream APIs. Heavier pipeline than a static dataset;
  not adopted.
- **cedya77/anime-offline-database** (ODbL/DbCL) and **Fribb** remain
  the two drop-in datasets; Fribb is the adopted one per above.
