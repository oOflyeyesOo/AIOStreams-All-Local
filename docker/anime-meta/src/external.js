// Best-effort ID resolution + episode enrichment from public APIs.
//
// Yomi speaks MAL IDs only. To serve kitsu:/anilist: meta requests (which
// anime-kitsu handles today) we resolve those IDs to MAL IDs, and to serve
// rich episode videos (titles, air dates, thumbnails) we pull episode data
// from Kitsu when a Kitsu entry can be identified. Every helper degrades
// to null/[] on any failure — enrichment must never break the meta itself.

const KITSU_BASE_URL = (process.env.KITSU_BASE_URL || 'https://kitsu.app/api/edge').replace(/\/+$/, '');
const ANILIST_URL = process.env.ANILIST_URL || 'https://graphql.anilist.co';
const TIMEOUT_MS = 8000;
// Kitsu rejects page[limit] above 20 with a 400; page through instead.
const EPISODE_PAGE_SIZE = 20;
const MAX_EPISODE_PAGES = 100;

async function fetchJson(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    signal: AbortSignal.timeout(TIMEOUT_MS),
    headers: { accept: 'application/json', ...(options.headers || {}) },
  });
  if (!res.ok) throw new Error(`${url} -> ${res.status}`);
  return res.json();
}

function intOrNull(value) {
  const n = Number.parseInt(value, 10);
  return Number.isInteger(n) && n > 0 ? n : null;
}

/** Kitsu anime id -> { malId, anilistId, anidbId } from its mappings. */
async function getMappings(kitsuId) {
  try {
    const json = await fetchJson(`${KITSU_BASE_URL}/anime/${kitsuId}/mappings`, {
      headers: { accept: 'application/vnd.api+json' },
    });
    const out = { malId: null, anilistId: null, anidbId: null };
    for (const item of json.data || []) {
      const attrs = item.attributes || {};
      const site = String(attrs.externalSite || '').toLowerCase();
      const externalId = intOrNull(attrs.externalId);
      if (!externalId) continue;
      if (site.startsWith('myanimelist')) out.malId = externalId;
      else if (site.startsWith('anilist')) out.anilistId = externalId;
      else if (site === 'anidb') out.anidbId = externalId;
    }
    return out;
  } catch (err) {
    console.warn('[anime-meta] kitsu mappings failed:', err.message);
    return null;
  }
}

/** AniList anime id -> MAL id via GraphQL (no auth needed). */
async function getAnilistMalId(anilistId) {
  try {
    const json = await fetchJson(ANILIST_URL, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        query: 'query ($id: Int) { Media(id: $id, type: ANIME) { idMal } }',
        variables: { id: anilistId },
      }),
    });
    return intOrNull(json && json.data && json.data.Media && json.data.Media.idMal);
  } catch (err) {
    console.warn('[anime-meta] anilist lookup failed:', err.message);
    return null;
  }
}

/**
 * Find the Kitsu entry for a MAL id by title search, verified through each
 * candidate's mappings (Kitsu has no reverse mal_id filter). Best-effort:
 * returns the kitsu id or null.
 */
async function findKitsuIdByMalId(malId, titleHint) {
  if (!titleHint) return null;
  try {
    const json = await fetchJson(
      `${KITSU_BASE_URL}/anime?filter[text]=${encodeURIComponent(titleHint)}&page[limit]=10`,
      { headers: { accept: 'application/vnd.api+json' } }
    );
    for (const candidate of json.data || []) {
      const kitsuId = intOrNull(candidate.id);
      if (!kitsuId) continue;
      const mappings = await getMappings(kitsuId);
      if (mappings && mappings.malId === malId) return kitsuId;
    }
    return null;
  } catch (err) {
    console.warn('[anime-meta] kitsu reverse lookup failed:', err.message);
    return null;
  }
}

/** All raw Kitsu episode resources for a kitsu anime id (paginated, capped). */
async function getEpisodes(kitsuId) {
  const episodes = [];
  let offset = 0;
  try {
    for (let page = 0; page < MAX_EPISODE_PAGES; page++) {
      const json = await fetchJson(
        `${KITSU_BASE_URL}/anime/${kitsuId}/episodes?page[limit]=${EPISODE_PAGE_SIZE}&page[offset]=${offset}`,
        { headers: { accept: 'application/vnd.api+json' } }
      );
      const data = Array.isArray(json.data) ? json.data : [];
      episodes.push(...data);
      if (data.length < EPISODE_PAGE_SIZE) break;
      offset += data.length;
    }
  } catch (err) {
    console.warn('[anime-meta] kitsu episodes failed:', err.message);
    return [];
  }
  return episodes;
}

module.exports = { getMappings, getAnilistMalId, findKitsuIdByMalId, getEpisodes };
