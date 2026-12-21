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

### Provider matrix in the internal anime addon (superseded by `yomi`)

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

## Addendum 2026-12-14 (3) — multi-outlet comparison: Jellyfin/Kodi patterns + LumiereDB

Primary sources fetched this pass (upgrading earlier search-snippet-only notes):

- **Jellyfin `jellyfin-plugin-anidb`** (GPL-2.0): mapping precedence is
  user `mapping-overrides.json` > AniBridge mappings > Anime-Lists; both
  downloads are cached and refetched only when the publisher signals a
  change; AniDB supplies a daily titles dump for name matching plus
  sequel/prequel relations used to place episodes into seasons (walked
  against library episode counts for split/merged seasons). Options
  include `IgnoreSeason` absolute mode and `PublishMappedIds` (off by
  default: writes TVDB/TMDB ids onto items so artwork providers keyed by
  them can fetch art).
- **Kodi** (TVDB scraper settings + AniDB scraper mod): season order can
  be DVD / Absolute (single season, no fallback when absolute data is
  missing) / Aired (default). The AniDB scraper puts specials in S0 with
  type ranges (OP/ED "C" 101–199, trailers 201–299, parodies 301–399,
  other 401–499) and accepts a personal mapping URL containing only the
  changed mappings. AMSA (Dingmatt, Plex) similarly separates
  episode→AniDB-entry mapping from TVDB season placement.

Decisions against our lean model (unchanged in spirit): our precedence
hand-edits > Fribb > Otaku mirrors Jellyfin's user-overrides > AniBridge >
Anime-Lists, with build-time pinned bundles instead of runtime downloads
— simpler and offline-friendly for a single-box AIO install. A
`PublishMappedIds` analogue (tvdb_id/tmdb_id in meta) stays deferred: no
verified consumer keys off those fields in Stremio meta, while imdb_id
(added earlier) is the one with a real consumer. Runtime personal-
override files stay deferred for the same reason — the build-time edits
overlay covers the curated single-box case at zero runtime cost.
Absolute numbering needs no code: provider videos keep their
season/episode (required for stream matching) and synthesized fallback
videos are already gap-free.

- **LumiereDB (already in this stack)**: the local `lumiere-db` service is
  an IMDb title index. Verified live: `GET /search?query=<title>` returns
  items with only `tconst`, `titleType`, `startYear`, `primaryTitle`,
  `originalTitle`, `akaTitles`, `popularity` (wrong params return an
  empty list, not an error). It is now used by anime-meta (v0.5.0) to
  fill `imdb_id` gaps the crosswalks lack, under a strict rule:
  normalized exact `primaryTitle` match, year as tie-breaker, otherwise
  no id — a sample of 8 gap MALs gave 3 safe exact hits and 4 misses
  (naive first-hit would have picked a wrong 2025 remake for MAL 959).
  Items carry no TVDB/TMDB ids, ratings or genres, so the deferred axes
  are not obtainable there. Env-gated (`LUMIERE_API_BASE`), 1.5s timeout,
  in-memory cache, fails soft to no id.

## Addendum 2026-12-14 (2) — multi-outlet comparison: Kometa, AniBridge, Jellyfin, HAMA

Compared how other outlets solve anime IDs/numbering, to keep our logic
the leanest that still works everywhere (primary sources fetched unless
marked UNVERIFIED):

- **Kometa-Team/Anime-IDs (MIT, fetched):** daily AniDB-keyed JSON from
  Anime-Lists + cedya77 + AnimeAggregations, with a committed hand-edits
  overlay (`anime_id_edits.json`) and multi-value comma-separated IDs for
  merged/split shows. Adopted pattern: hand-edits overlay (below).
  Multi-value IDs themselves noted only — exceeds our 1:1 tuple model.
- **anibridge/anibridge-mappings (MIT, fetched):** episode-level ranges
  across AniDB/AniList/MAL/TMDB/TVDB/IMDb, daily releases. Verified asset
  sizes: `mappings.min.json` 9,360,672 bytes, `.zst` 1,708,850 bytes,
  full JSON 14,912,330 bytes. **Rejected for bundling** — ~10x our 960KB
  crosswalk and episode granularity doesn't fit show-level tuples. A
  runtime download-and-cache (like Jellyfin's AniDB plugin) stays a
  possible future, only with explicit opt-in.
- **Jellyfin (search snippets, UNVERIFIED):** its AniDB plugin applies
  user overrides > AniBridge > Anime-Lists — the same precedence shape we
  now use. Shokofin renumbers episodes gap-free per season; **rejected
  for our Stremio videos** because stream matching keys on episode
  numbers (our synthesized fallback is already gap-free).
- **Plex HAMA (search snippets, UNVERIFIED):** AniDB vs TVDB numbering
  modes and `[anidb-]`-style folder tags that force an ID. Our analogue
  is the profile preset (pinned first) plus ID-prefix routing; nothing
  to adopt for the web player.

Implemented from this comparison: a hand-edits overlay in
`docker/anime-meta/scripts/merge-crosswalk.py`
(`docker/anime-meta/data/crosswalk-edits.json`, seeded empty). Precedence
is now hand edits > Fribb > Otaku-Mappings at image-build time only —
zero runtime cost, output unchanged while the file is empty
(36,356 entries). Otaku-Mappings remains bundled under the owner's
explicit authorization (2026-12-14); its repo carries no license.

## Addendum 2026-12-14 (4) — anime-kitsu parity absorbed into anime-meta (v0.6.0)

Parity inventory against upstream TheBeastLT/stremio-kitsu-anime at our pin
(1420ccb) plus live manifest/meta probes. anime-kitsu ships 31 catalogs,
a subtitles resource (OpenSubtitles by mapped IMDb id), a configurable
/custom-catalogs page, and richer meta: fanart.tv clearlogo, slug,
external links, and per-video imdb_id/imdbSeason/imdbEpisode/
absoluteEpisode. Its ID conversion already runs on the same Yuna
relations service anime-meta uses.

Decisions taken for the lean absorption:
- Subtitles: BttrSubs already serves the subtitles resource for tt: and
  kitsu: ids in this stack, so anime-meta adds no subtitles resource and
  removing the anime-kitsu service loses nothing there.
- The /configure page and 20 custom catalogs are skipped; per-user
  personalization already lives in AIOMetadata profiles. Static
  trending/upcoming/ova/special catalogs were added instead.
- Logo: fanart.tv clearlogo keyed by TVDB id from the nightly AniBridge
  index, gated on FANART_APIKEY and cached in memory; absent without a key.
- slug and IMDb links are derived locally (slugified title; imdb link
  named by score, matching upstream's format).
- absoluteEpisode is the running index across sorted Kitsu seasons,
  i.e. the MAL-entry-global episode number.

Corrected AniBridge finding (verified live against the downloaded
mappings.min.json): there are NO imdb_show edges for shows — the graph
links mal<->tvdb<->tmdb<->anidb<->anilist only (distribution counts sum
exactly to 79,010 descriptors with no imdb_show provider; imdb_movie
exists for movies). Per-video IMDb numbering therefore bridges via TMDB
season scopes on tmdb_show targets (mal ranges -> tmdb season ranges,
which mirror IMDb numbering), combined with the show's IMDb id from the
crosswalk/Lumiere at runtime. The compact index holds 6,888 shows /
542,967 bytes. An earlier note claiming imdb_show targets under mal keys
was wrong and is superseded by this addendum.

Kitsu API caps page[limit] at 20 (limit=25 returns HTTP 400); all Kitsu
catalog fetches now use 20.

Nightly refresher (src/refresh.js): an in-process 24h timer (startup run
when the on-disk crosswalk is older than 20h or the AniBridge index is
missing/empty) rebuilds, into the /app/data volume: the merged crosswalk
(Fribb + Otaku + hand-edits overlay, JS port incl. node:sqlite), the
AniBridge episode index, and Kitsu catalog snapshots. Every step
soft-fails and keeps the last good dataset; /health exposes
datasetUpdatedAt and anibridgeLoaded. Runtime resolution is therefore
mostly local datasets plus local Yomi/Lumiere; live third-party calls
remain only for uncached detail (Kitsu episodes/titles, AniList
catalogs, Yuna fallback, fanart logo).

Live-verified direct (bypassing the player meta cache, which can hold a
pre-refresh response for up to an hour): mal:5114 carries fanart logo,
slug, IMDb link, and videos[0] imdb_id=tt1355642 imdbSeason=1
imdbEpisode=1 absoluteEpisode=1; kitsu:1 likewise; ova catalog populated
(18 metas); /health entries=36356 anibridgeLoaded=true. The separate
anime-kitsu service is removed once parity is verified this way.
