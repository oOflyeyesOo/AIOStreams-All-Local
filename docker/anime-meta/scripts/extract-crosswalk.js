// Build-time extraction: Fribb anime-lists full JSON -> compact crosswalk.
//
// Input: Fribb/anime-lists `anime-list-full.json` (pinned commit, fetched
// by the Dockerfile). Output: an array of [mal_id, anilist_id, kitsu_id,
// anidb_id] tuples (0 = absent), deduplicated by mal_id.
//
// Fribb carries no LICENSE file in its repository; the stack owner has
// explicitly authorized using it (2026-12-14). Attribution: Fribb
// anime-lists, https://github.com/Fribb/anime-lists
//
// Usage: node extract-crosswalk.js <anime-list-full.json> <crosswalk.json>

const fs = require('node:fs');

const [, , inputPath, outputPath] = process.argv;
if (!inputPath || !outputPath) {
  console.error('usage: node extract-crosswalk.js <input.json> <output.json>');
  process.exit(1);
}

function intOrZero(value) {
  const n = Number.parseInt(value, 10);
  return Number.isInteger(n) && n > 0 ? n : 0;
}

const source = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
if (!Array.isArray(source)) {
  console.error('expected a JSON array');
  process.exit(1);
}

const byMal = new Map();
for (const entry of source) {
  if (!entry || typeof entry !== 'object') continue;
  const malId = intOrZero(entry.mal_id);
  const anilistId = intOrZero(entry.anilist_id);
  const kitsuId = intOrZero(entry.kitsu_id);
  const anidbId = intOrZero(entry.anidb_id);
  if (!malId && !anilistId && !kitsuId && !anidbId) continue;
  const key = malId || anilistId || kitsuId || anidbId;
  if (!byMal.has(key)) byMal.set(key, [malId, anilistId, kitsuId, anidbId]);
}

const tuples = [...byMal.values()];
fs.writeFileSync(outputPath, JSON.stringify(tuples));
console.log(`crosswalk: ${tuples.length} entries -> ${outputPath}`);
