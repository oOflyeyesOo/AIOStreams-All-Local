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
