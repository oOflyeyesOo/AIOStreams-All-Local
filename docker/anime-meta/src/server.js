// Yomi Anime Meta (internal): a Stremio catalog+meta addon backed by the
// local Yomi Jikan-compatible API. Registered in AIOStreams as a custom
// addon (see init/bootstrap/setup_stack.py, instanceId `anime-meta-local`)
// so anime discovery and per-title metadata render in the existing web
// player. It serves no streams and needs no client-side install.
//
// Parity target is the anime-kitsu addon (community.anime.kitsu): same
// catalog/meta surface (top airing/popular/rated with genre filters, a
// required-search catalog, last-videos resume catalog, skip pagination)
// and the same ID spaces (kitsu:/mal:/anilist:) so it can replace
// anime-kitsu without breaking existing library items. Episode videos are
// enriched from Kitsu when a Kitsu entry can be identified; otherwise they
// are synthesized from Yomi's episode count. Subtitles are intentionally
// not served here — BttrSubs owns that resource in this stack.
//
// Dependency-free on purpose: node:http + global fetch only.

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { toPreview, toMeta, kitsuEpisodeVideos, anilistPreview } = require('./mapping');
const { loadCrosswalk } = require('./crosswalk');
const { startNightlyRefresh, makeEpisodeLookup } = require('./refresh');

const DATA_DIR = process.env.ANIME_META_DATA_DIR || '/app/data';

function readJsonIfExists(filePath) {
  try {
    return JSON.parse(fs.readFileSync(filePath, 'utf8'));
  } catch {
    return null;
  }
}

const dataCrosswalkPath = path.join(DATA_DIR, 'crosswalk.json');
let crosswalk = fs.existsSync(dataCrosswalkPath) ? loadCrosswalk(dataCrosswalkPath) : loadCrosswalk();
let episodeIndex = readJsonIfExists(path.join(DATA_DIR, 'anibridge-index.json')) || {};
let kitsuSnapshots = readJsonIfExists(path.join(DATA_DIR, 'kitsu-catalogs.json')) || null;
let datasetUpdatedAt = null;
try {
  datasetUpdatedAt = fs.statSync(dataCrosswalkPath).mtime.toISOString();
} catch {
  datasetUpdatedAt = null;
}
const {
  getMappings,
  getAnilistMalId,
  findKitsuIdByMalId,
  getEpisodes,
  getRelations,
  getByAnidbId,
  getAnilistCatalog,
  findImdbIdByTitle,
  getKitsuCatalog,
  findLogoByTvdbId,
} = require('./external');

startNightlyRefresh({
  onCrosswalk: (idx) => {
    crosswalk = idx;
    datasetUpdatedAt = new Date().toISOString();
  },
  onEpisodeIndex: (idx) => {
    episodeIndex = idx;
  },
  onSnapshots: (snapshots) => {
    kitsuSnapshots = snapshots;
  },
});

const PORT = Number.parseInt(process.env.PORT, 10) || 7006;
const YOMI_BASE_URL = (process.env.YOMI_BASE_URL || 'http://jikan-api:8080/v4').replace(/\/+$/, '');
const UPSTREAM_TIMEOUT_MS = 10000;
const CATALOG_PAGE_SIZE = 25;

const GENRE_EXTRA = [{ name: 'genre' }, { name: 'skip' }];
const SKIP_EXTRA = [{ name: 'skip' }];

const CATALOGS = [
  {
    id: 'yomi-top-airing',
    name: 'Yomi Top Airing',
    type: 'anime',
    extra: GENRE_EXTRA,
    path: (page) => `/seasons/now?page=${page}&limit=${CATALOG_PAGE_SIZE}`,
  },
  {
    id: 'yomi-popular',
    name: 'Yomi Most Popular',
    type: 'anime',
    extra: GENRE_EXTRA,
    path: (page) => `/top/anime?filter=bypopularity&page=${page}&limit=${CATALOG_PAGE_SIZE}`,
  },
  {
    id: 'yomi-rating',
    name: 'Yomi Highest Rated',
    type: 'anime',
    extra: GENRE_EXTRA,
    path: (page) => `/top/anime?page=${page}&limit=${CATALOG_PAGE_SIZE}`,
  },
  {
    id: 'yomi-top-movie',
    name: 'Yomi Top Movies',
    type: 'movie',
    extra: GENRE_EXTRA,
    path: (page) => `/top/anime?type=movie&page=${page}&limit=${CATALOG_PAGE_SIZE}`,
  },
  {
    id: 'yomi-search',
    name: 'Yomi Anime Search',
    type: 'anime',
    extra: [{ name: 'search', isRequired: true }, { name: 'skip' }],
    searchPath: (term, page) =>
      `/anime?q=${encodeURIComponent(term)}&page=${page}&limit=${CATALOG_PAGE_SIZE}`,
  },
  {
    id: 'yomi-last-videos',
    name: 'Last videos',
    type: 'series',
    extra: [{ name: 'lastVideosIds', isRequired: true }],
    lastVideos: true,
  },
  {
    id: 'anilist-trending',
    name: 'AniList Trending',
    type: 'anime',
    extra: SKIP_EXTRA,
    anilistSort: 'TRENDING_DESC',
  },
  {
    id: 'anilist-popular',
    name: 'AniList Most Popular',
    type: 'anime',
    extra: SKIP_EXTRA,
    anilistSort: 'POPULARITY_DESC',
  },
  {
    id: 'yomi-trending',
    name: 'Yomi Trending',
    type: 'anime',
    extra: GENRE_EXTRA,
    kitsuKind: 'trending',
  },
  {
    id: 'yomi-upcoming',
    name: 'Yomi Upcoming',
    type: 'anime',
    extra: GENRE_EXTRA,
    kitsuKind: 'upcoming',
  },
  {
    id: 'yomi-ova',
    name: 'Yomi OVAs',
    type: 'movie',
    extra: GENRE_EXTRA,
    kitsuKind: 'ova',
  },
  {
    id: 'yomi-special',
    name: 'Yomi Specials',
    type: 'movie',
    extra: GENRE_EXTRA,
    kitsuKind: 'special',
  },
];

const MANIFEST = {
  id: 'yomi.anime-meta',
  version: '0.6.0',
  name: 'Yomi Anime (Local)',
  description: 'Self-hosted anime catalogs and rich per-title metadata from the local Yomi API (Jikan-compatible), with Kitsu/AniList/AniDB ID resolution.',
  resources: ['catalog', 'meta'],
  types: ['anime', 'series', 'movie'],
  idPrefixes: ['kitsu:', 'mal:', 'anilist:', 'anidb:'],
  catalogs: CATALOGS.map((c) => ({
    type: c.type,
    id: c.id,
    name: c.name,
    extra: c.extra,
  })),
  behaviorHints: { configurable: false },
};

async function getJson(pathname) {
  const res = await fetch(`${YOMI_BASE_URL}${pathname}`, {
    signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    headers: { accept: 'application/json' },
  });
  if (!res.ok) {
    const err = new Error(`Yomi ${pathname} -> ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function sendJson(res, status, body, cacheControl) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json',
    'cache-control': cacheControl || 'no-store',
  });
  res.end(payload);
}

function parseExtras(extraSegment) {
  const out = {};
  if (!extraSegment) return out;
  for (const [key, value] of new URLSearchParams(decodeURIComponent(extraSegment))) {
    out[key] = value;
  }
  return out;
}

function pageOf(extras) {
  const skip = Number.parseInt(extras.skip, 10);
  const safeSkip = Number.isInteger(skip) && skip > 0 ? skip : 0;
  return Math.floor(safeSkip / CATALOG_PAGE_SIZE) + 1;
}

// Genre name -> MAL genre/theme/demographic id, cached on first use.
let genreCache = null;
async function resolveGenreId(name) {
  if (!genreCache) {
    genreCache = (async () => {
      const map = new Map();
      for (const filter of ['genres', 'themes', 'demographics']) {
        try {
          const json = await getJson(`/genres/anime?filter=${filter}`);
          for (const g of json.data || []) {
            if (g && g.name && Number.isInteger(g.mal_id)) {
              map.set(String(g.name).toLowerCase(), g.mal_id);
            }
          }
        } catch {
          // A failed group just leaves those names unresolvable.
        }
      }
      return map;
    })();
  }
  const map = await genreCache;
  return map.get(String(name || '').trim().toLowerCase()) || null;
}

async function resolveKitsuToMal(kitsuId) {
  const record = crosswalk.byKitsuId(kitsuId);
  if (record && record.malId) return record.malId;
  const relations = await getRelations('kitsu', kitsuId, 'myanimelist');
  const malId = relations && Number.parseInt(relations.myanimelist, 10);
  return malId > 0 ? malId : null;
}

async function handleKitsuCatalog(res, catalog, type, page, extras) {
  const snapshot = kitsuSnapshots && kitsuSnapshots[catalog.kitsuKind];
  if (Array.isArray(snapshot) && snapshot.length) {
    let metas = snapshot;
    if (extras.genre) {
      const wanted = String(extras.genre).toLowerCase();
      metas = metas.filter(
        (m) => Array.isArray(m.genres) && m.genres.some((g) => String(g).toLowerCase() === wanted)
      );
    }
    const start = (page - 1) * CATALOG_PAGE_SIZE;
    return sendJson(
      res,
      200,
      { metas: metas.slice(start, start + CATALOG_PAGE_SIZE) },
      'public, max-age=1800, stale-while-revalidate=86400'
    );
  }
  const entries = await getKitsuCatalog(catalog.kitsuKind, page);
  const metas = [];
  for (const entry of entries) {
    const malId = await resolveKitsuToMal(entry.kitsuId);
    if (!malId) continue;
    const preview = {
      id: `mal:${malId}`,
      type,
      name: entry.name,
      posterShape: 'poster',
    };
    if (entry.poster) preview.poster = entry.poster;
    if (entry.year) preview.releaseInfo = String(entry.year);
    if (entry.rating) preview.imdbRating = entry.rating;
    if (entry.genres && entry.genres.length) preview.genres = entry.genres;
    metas.push(preview);
  }
  return sendJson(res, 200, { metas }, 'public, max-age=1800, stale-while-revalidate=86400');
}

async function handleCatalog(res, type, id, extraSegment) {
  const catalog = CATALOGS.find((c) => c.id === id && c.type === type);
  if (!catalog) return sendJson(res, 404, { metas: [] });
  const extras = parseExtras(extraSegment);
  const page = pageOf(extras);

  try {
    if (catalog.lastVideos) {
      return await handleLastVideos(res, extras.lastVideosIds || '');
    }
    if (catalog.anilistSort) {
      const media = await getAnilistCatalog(catalog.anilistSort, page);
      const metas = media.map((m) => anilistPreview(m, type)).filter(Boolean);
      return sendJson(res, 200, { metas }, 'public, max-age=1800, stale-while-revalidate=86400');
    }
    if (catalog.kitsuKind) {
      return await handleKitsuCatalog(res, catalog, type, page, extras);
    }

    let pathname;
    if (catalog.searchPath) {
      const term = String(extras.search || '').trim();
      if (!term) return sendJson(res, 200, { metas: [] });
      pathname = catalog.searchPath(term, page);
    } else if (extras.genre) {
      const genreId = await resolveGenreId(extras.genre);
      if (!genreId) return sendJson(res, 200, { metas: [] });
      pathname =
        `/anime?genres=${genreId}&order_by=members&sort=desc` +
        `&page=${page}&limit=${CATALOG_PAGE_SIZE}`;
    } else {
      pathname = catalog.path(page);
    }

    const { data } = await getJson(pathname);
    const metas = (Array.isArray(data) ? data : []).map((e) => toPreview(e, type)).filter(Boolean);
    return sendJson(res, 200, { metas }, 'public, max-age=1800, stale-while-revalidate=86400');
  } catch (err) {
    // A bad upstream query (e.g. a too-short search term) is an empty
    // catalog, not a 502 — the player renders "no results" either way.
    if (err && err.status === 400) return sendJson(res, 200, { metas: [] });
    throw err;
  }
}

/** Split a Stremio video id (prefix:id[:episode]) into its title id. */
function titleIdOf(videoId) {
  const parts = String(videoId || '').split(':');
  if (parts.length < 2) return null;
  const numeric = Number.parseInt(parts[1], 10);
  if (!Number.isInteger(numeric) || numeric <= 0) return null;
  return `${parts[0]}:${numeric}`;
}

async function resolveTitleId(titleId) {
  const match = /^(kitsu|mal|anilist|anidb):(\d+)$/.exec(titleId || '');
  if (!match) return null;
  const [, prefix, raw] = match;
  const id = Number.parseInt(raw, 10);
  if (prefix === 'mal') {
    const record = crosswalk.byMalId(id);
    return { malId: id, kitsuId: record ? record.kitsuId : null };
  }
  if (prefix === 'anidb') {
    // Local Fribb crosswalk first, then Yuna relations (AniList GraphQL
    // has no idAnidb and Kitsu rejects external-id filters — verified).
    const record = crosswalk.byAnidbId(id);
    if (record && record.malId) return { malId: record.malId, kitsuId: record.kitsuId };
    return getByAnidbId(id);
  }
  if (prefix === 'kitsu') {
    const record = crosswalk.byKitsuId(id);
    if (record && record.malId) return { malId: record.malId, kitsuId: id };
    const mappings = await getMappings(id);
    if (mappings && mappings.malId) return { malId: mappings.malId, kitsuId: id };
    const relations = await getRelations('kitsu', id, 'myanimelist');
    const malId = relations && Number.parseInt(relations.myanimelist, 10);
    return malId > 0 ? { malId, kitsuId: id } : null;
  }
  const anilistRecord = crosswalk.byAnilistId(id);
  if (anilistRecord && anilistRecord.malId) {
    return { malId: anilistRecord.malId, kitsuId: anilistRecord.kitsuId };
  }
  const malId = await getAnilistMalId(id);
  if (malId) return { malId, kitsuId: null };
  const relations = await getRelations('anilist', id, 'myanimelist,kitsu');
  const viaYuna = relations && Number.parseInt(relations.myanimelist, 10);
  return viaYuna > 0 ? { malId: viaYuna, kitsuId: Number.parseInt(relations.kitsu, 10) || null } : null;
}

async function handleLastVideos(res, lastVideosIds) {
  const titleIds = [...new Set(String(lastVideosIds).split(',').map(titleIdOf).filter(Boolean))];
  const metas = [];
  for (const titleId of titleIds.slice(0, 20)) {
    try {
      const resolved = await resolveTitleId(titleId);
      if (!resolved || !resolved.malId) continue;
      const { data: full } = await getJson(`/anime/${resolved.malId}/full`);
      const preview = toPreview(full, 'series');
      if (!preview) continue;
      preview.id = titleId;
      metas.push(preview);
    } catch {
      // One stale library id must not break the whole resume row.
    }
  }
  return sendJson(res, 200, { metas }, 'public, max-age=300, stale-while-revalidate=3600');
}

async function handleMeta(res, type, id) {
  const resolved = await resolveTitleId(id);
  if (!resolved || !resolved.malId) return sendJson(res, 404, { meta: {} });
  const { malId } = resolved;

  const [fullResult, charsResult] = await Promise.allSettled([
    getJson(`/anime/${malId}/full`),
    getJson(`/anime/${malId}/characters`),
  ]);
  if (fullResult.status === 'rejected') throw fullResult.reason;
  const full = fullResult.value && fullResult.value.data;
  if (!full || !Number.isInteger(full.mal_id)) return sendJson(res, 404, { meta: {} });
  const characters =
    charsResult.status === 'fulfilled' && Array.isArray(charsResult.value.data)
      ? charsResult.value.data
      : [];

  const record = crosswalk.byMalId(malId);
  let imdbId = record ? record.imdbId : null;
  if (!imdbId) {
    const yearMatch = /^(\d{4})/.exec(String((full.aired && full.aired.from) || ''));
    imdbId = await findImdbIdByTitle(full.title_english || full.title, yearMatch ? Number(yearMatch[1]) : null);
  }
  const imdbLookup = makeEpisodeLookup(episodeIndex, malId, imdbId);

  // Rich episode videos from Kitsu when identifiable; synthesized otherwise.
  let videos = null;
  let kitsuId = resolved.kitsuId;
  if (!kitsuId && String(full.type || '').toLowerCase() !== 'movie') {
    kitsuId = await findKitsuIdByMalId(malId, full.title_english || full.title);
  }
  if (kitsuId) {
    const episodes = await getEpisodes(kitsuId);
    const mapped = kitsuEpisodeVideos(episodes, id, imdbLookup);
    if (mapped.length) videos = mapped;
  }
  const epEntry = episodeIndex ? episodeIndex[String(malId)] : null;
  const logo = epEntry && epEntry.tvdbId ? await findLogoByTvdbId(epEntry.tvdbId) : null;
  const meta = toMeta(full, characters, { metaId: id, videos, imdbId, logo, imdbLookup });
  return sendJson(res, 200, { meta }, 'public, max-age=3600, stale-while-revalidate=86400');
}

const server = http.createServer(async (req, res) => {
  try {
    const { pathname } = new URL(req.url, 'http://localhost');
    const segments = pathname.split('/').filter(Boolean).map(decodeURIComponent);

    if (req.method === 'GET' && pathname === '/health') {
      return sendJson(res, 200, { status: 'ok', name: 'anime-meta', crosswalkEntries: crosswalk.entries, datasetUpdatedAt, anibridgeLoaded: Object.keys(episodeIndex).length > 0 });
    }
    if (req.method === 'GET' && pathname === '/manifest.json') {
      return sendJson(res, 200, MANIFEST);
    }
    // /catalog/:type/:id.json and /catalog/:type/:id/:extra.json
    if (req.method === 'GET' && segments[0] === 'catalog' && segments.length >= 3) {
      const idSegment = segments[2].replace(/\.json$/, '');
      const extraSegment = segments.slice(3).join('/').replace(/\.json$/, '') || null;
      return await handleCatalog(res, segments[1], idSegment, extraSegment);
    }
    // /meta/:type/:id.json
    if (req.method === 'GET' && segments[0] === 'meta' && segments.length >= 3) {
      const idSegment = segments.slice(2).join('/').replace(/\.json$/, '');
      return await handleMeta(res, segments[1], idSegment);
    }
    return sendJson(res, 404, { error: 'not found' });
  } catch (err) {
    const status = err && err.status === 404 ? 404 : 502;
    console.error('[anime-meta]', err && err.message ? err.message : err);
    return sendJson(res, status, { error: 'upstream failure' });
  }
});

if (require.main === module) {
  server.listen(PORT, () => {
    console.log(`[anime-meta] listening on ${PORT}, YOMI_BASE_URL=${YOMI_BASE_URL}`);
  });
}

module.exports = { server, MANIFEST, CATALOGS };
