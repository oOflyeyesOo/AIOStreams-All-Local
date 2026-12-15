const http = require('node:http');
const assert = require('node:assert');

// Integration test against fake Yomi/Kitsu/AniList upstreams: pins the
// anime-kitsu parity surface (id spaces, search/genre/last-videos
// catalogs, rich episode videos) without touching the network.

const FULL_5114 = {
  mal_id: 5114,
  title: 'Fullmetal Alchemist: Brotherhood',
  title_english: 'Fullmetal Alchemist: Brotherhood',
  images: { jpg: { image_url: 'https://cdn.example/s.jpg', large_image_url: 'https://cdn.example/l.jpg' } },
  trailer: { youtube_id: 'abc123' },
  type: 'TV',
  episodes: 64,
  synopsis: 'Two brothers pay the price.',
  score: 9.09,
  year: 2009,
  genres: [{ name: 'Action' }],
  themes: [],
  demographics: [],
};
const FULL_1 = {
  mal_id: 1,
  title: 'Cowboy Bebop',
  title_english: 'Cowboy Bebop',
  images: { jpg: { image_url: 'https://cdn.example/s.jpg', large_image_url: 'https://cdn.example/l.jpg' } },
  trailer: { youtube_id: null },
  type: 'TV',
  episodes: 26,
  synopsis: 'Space western.',
  score: 8.75,
  year: 1998,
  genres: [{ name: 'Action' }],
  themes: [],
  demographics: [],
};

function json(status, body) {
  return (req, res) => {
    res.writeHead(status, { 'content-type': 'application/json' });
    res.end(JSON.stringify(body));
  };
}

const yomi = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const p = url.pathname;
  if (p === '/v4/top/anime' || p === '/v4/seasons/now') {
    return json(200, { data: [{ ...FULL_5114, themes: undefined, demographics: undefined }] })(req, res);
  }
  if (p === '/v4/anime') {
    if (url.searchParams.get('genres') === '1') return json(200, { data: [FULL_5114] })(req, res);
    if ((url.searchParams.get('q') || '').includes('Cowboy')) return json(200, { data: [FULL_1] })(req, res);
    return json(200, { data: [] })(req, res);
  }
  if (p === '/v4/anime/5114/full') return json(200, { data: FULL_5114 })(req, res);
  if (p === '/v4/anime/5114/characters') {
    return json(200, { data: [{ character: { name: 'Elric, Edward' } }] })(req, res);
  }
  if (p === '/v4/anime/1/full') return json(200, { data: FULL_1 })(req, res);
  if (p === '/v4/anime/1/characters') return json(200, { data: [] })(req, res);
  if (p === '/v4/genres/anime') return json(200, { data: [{ mal_id: 1, name: 'Action' }] })(req, res);
  return json(404, { error: 'nf' })(req, res);
});

const kitsu = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const p = url.pathname;
  if (p === '/api/edge/anime/42/mappings') {
    return json(200, {
      data: [
        { attributes: { externalSite: 'myanimelist/anime', externalId: '5114' } },
        { attributes: { externalSite: 'anilist/anime', externalId: '9999' } },
      ],
    })(req, res);
  }
  if (p === '/api/edge/anime/1/mappings') {
    return json(200, { data: [{ attributes: { externalSite: 'myanimelist/anime', externalId: '1' } }] })(req, res);
  }
  if (p === '/api/edge/anime/42/episodes') {
    return json(200, {
      data: [
        { attributes: { number: 1, seasonNumber: 1, canonicalTitle: 'First', airdate: '2009-04-05', length: 24, thumbnail: { original: 'https://cdn.example/ep1.jpg' }, synopsis: 'Ep one.' } },
        { attributes: { number: 2, seasonNumber: 1, canonicalTitle: 'Second', airdate: '2009-04-12', length: 24, thumbnail: { original: 'https://cdn.example/ep2.jpg' }, synopsis: 'Ep two.' } },
      ],
    })(req, res);
  }
  if (p === '/api/edge/anime') return json(200, { data: [{ id: '42' }] })(req, res);
  return json(404, { error: 'nf' })(req, res);
});

const anilist = http.createServer((req, res) => {
  let body = '';
  req.on('data', (c) => (body += c));
  req.on('end', () => json(200, { data: { Media: { idMal: 5114 } } })(req, res));
});

(async () => {
  const listen = (srv) => new Promise((r) => srv.listen(0, '127.0.0.1', () => r(srv.address().port)));
  const [yomiPort, kitsuPort, anilistPort] = [await listen(yomi), await listen(kitsu), await listen(anilist)];

  process.env.YOMI_BASE_URL = `http://127.0.0.1:${yomiPort}/v4`;
  process.env.KITSU_BASE_URL = `http://127.0.0.1:${kitsuPort}/api/edge`;
  process.env.ANILIST_URL = `http://127.0.0.1:${anilistPort}/graphql`;

  const { server } = require('../src/server');
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const get = async (p) => {
    const res = await fetch(base + p);
    return { status: res.status, body: await res.json() };
  };

  // Manifest parity surface
  let r = await get('/manifest.json');
  assert.strictEqual(r.status, 200);
  assert.deepStrictEqual(r.body.idPrefixes, ['kitsu:', 'mal:', 'anilist:']);
  const catalogIds = r.body.catalogs.map((c) => c.id);
  assert.ok(catalogIds.includes('yomi-search') && catalogIds.includes('yomi-last-videos'));
  const popular = r.body.catalogs.find((c) => c.id === 'yomi-popular');
  assert.deepStrictEqual(popular.extra.map((e) => e.name), ['genre', 'skip']);

  // mal: meta — reverse Kitsu lookup enriches videos, ids stay mal:
  r = await get('/meta/series/mal:5114.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.meta.id, 'mal:5114');
  assert.strictEqual(r.body.meta.videos.length, 2);
  assert.strictEqual(r.body.meta.videos[0].id, 'mal:5114:1');
  assert.strictEqual(r.body.meta.videos[0].thumbnail, 'https://cdn.example/ep1.jpg');
  assert.deepStrictEqual(r.body.meta.cast, ['Edward Elric']);

  // kitsu: meta — Kitsu mappings + rich episodes, id space preserved
  r = await get('/meta/series/kitsu:42.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.meta.id, 'kitsu:42');
  assert.strictEqual(r.body.meta.videos[0].id, 'kitsu:42:1');
  assert.strictEqual(r.body.meta.videos[0].title, 'First');

  // anilist: meta — GraphQL resolution
  r = await get('/meta/series/anilist:9999.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.meta.id, 'anilist:9999');
  assert.strictEqual(r.body.meta.name, 'Fullmetal Alchemist: Brotherhood');

  // Unresolvable / unsupported id spaces fall back (404)
  r = await get('/meta/series/anidb:23.json');
  assert.strictEqual(r.status, 404);
  r = await get('/meta/series/kitsu:999.json');
  assert.strictEqual(r.status, 404);

  // Plain catalog, genre catalog and search catalog
  r = await get('/catalog/anime/yomi-popular.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.metas[0].id, 'mal:5114');
  r = await get('/catalog/anime/yomi-popular/genre=Action.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.metas[0].id, 'mal:5114');
  r = await get('/catalog/anime/yomi-search/search=Cowboy.json');
  assert.strictEqual(r.status, 200);
  assert.strictEqual(r.body.metas[0].id, 'mal:1');

  // Last-videos resume catalog preserves requested title ids
  r = await get('/catalog/series/yomi-last-videos/lastVideosIds=kitsu:42:1,mal:1:3.json');
  assert.strictEqual(r.status, 200);
  assert.deepStrictEqual(r.body.metas.map((m) => m.id), ['kitsu:42', 'mal:1']);

  server.close();
  yomi.close();
  kitsu.close();
  anilist.close();
  console.log('server.test.js: OK');
  process.exit(0);
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
