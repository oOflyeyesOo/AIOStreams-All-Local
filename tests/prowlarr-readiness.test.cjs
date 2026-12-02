'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { checkProwlarr, profileRequiresProwlarr, waitForProwlarr } = require('../docker/aiostreams/wait-for-prowlarr.js');

test('only profiles containing Prowlarr require readiness', () => {
  for (const profile of ['core', 'scrapers', 'all', 'anime,core']) {
    assert.equal(profileRequiresProwlarr(profile), true, profile);
  }
  for (const profile of ['anime', 'anime-db', 'tunnel', '']) {
    assert.equal(profileRequiresProwlarr(profile), false, profile);
  }
});

test('waits for the Prowlarr health endpoint when enabled', async () => {
  let probes = 0;
  let lookedUp = false;
  const result = await waitForProwlarr({
    profileValue: 'core',
    baseUrl: 'http://prowlarr:9696',
    lookup: async (host) => {
      lookedUp = true;
      assert.equal(host, 'prowlarr');
    },
    probe: async (url) => {
      probes += 1;
      assert.equal(url.pathname, '/ping');
      return probes === 2;
    },
    pause: async () => {},
    log: () => {},
    retryIntervalMs: 0,
  });
  assert.equal(result, 'ready');
  assert.equal(probes, 2);
  assert.equal(lookedUp, false);
});

test('skips quickly when an optional profile has no Prowlarr service', async () => {
  let probes = 0;
  let lookups = 0;
  const result = await waitForProwlarr({
    profileValue: 'anime',
    discoveryAttempts: 2,
    lookup: async (host) => {
      lookups += 1;
      assert.equal(host, 'prowlarr');
      const error = new Error('not found');
      error.code = 'ENOTFOUND';
      throw error;
    },
    probe: async () => {
      probes += 1;
      return false;
    },
    pause: async () => {},
    log: () => {},
    retryIntervalMs: 0,
  });
  assert.equal(result, 'skipped');
  assert.equal(lookups, 2);
  assert.equal(probes, 0);
});

test('still waits when Prowlarr is active through an additional CLI profile', async () => {
  let probes = 0;
  const result = await waitForProwlarr({
    profileValue: 'anime',
    lookup: async (host) => assert.equal(host, 'prowlarr'),
    probe: async () => {
      probes += 1;
      return probes === 1;
    },
    pause: async () => {},
    log: () => {},
    retryIntervalMs: 0,
  });
  assert.equal(result, 'ready');
  assert.equal(probes, 1);
});

test('fails visibly when a required Prowlarr service never becomes ready', async () => {
  await assert.rejects(
    waitForProwlarr({
      profileValue: 'core',
      timeoutMs: 0,
      probe: async () => false,
      pause: async () => {},
      log: () => {},
    }),
    /Prowlarr did not become ready/,
  );
});

test('health probe calls /ping and accepts only HTTP 200', async (context) => {
  let requests = 0;
  const server = http.createServer((request, response) => {
    assert.equal(request.url, '/ping');
    requests += 1;
    response.statusCode = requests === 1 ? 503 : 200;
    response.end();
  });
  await new Promise((resolve) => server.listen(0, 'localhost', resolve));
  context.after(() => new Promise((resolve, reject) => {
    server.close((error) => error ? reject(error) : resolve());
  }));
  const target = new URL(`http://localhost:${server.address().port}/ping`);
  assert.equal(await checkProwlarr(target), false);
  assert.equal(await checkProwlarr(target), true);
  assert.equal(requests, 2);
});
