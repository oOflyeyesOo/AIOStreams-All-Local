'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { checkProwlarr, profileRequiresProwlarr, waitForProwlarr } = require('../docker/aiostreams/wait-for-prowlarr.js');

test('explicit wait values control readiness requirement while auto uses DNS discovery', () => {
  for (const val of ['true', '1', 'yes', 'required', 'TRUE']) {
    assert.equal(profileRequiresProwlarr(val), true, val);
  }
  for (const val of ['auto', 'false', '0', 'no', 'off', 'skip', '']) {
    assert.equal(profileRequiresProwlarr(val), false, val);
  }
});

test('waits for the Prowlarr health endpoint when explicitly enabled', async () => {
  let probes = 0;
  let lookedUp = false;
  const result = await waitForProwlarr({
    profileValue: 'true',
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

test('skips immediately when Prowlarr wait is disabled', async () => {
  let probes = 0;
  let lookups = 0;
  const result = await waitForProwlarr({
    profileValue: 'false',
    lookup: async () => { lookups += 1; },
    probe: async () => { probes += 1; return false; },
    pause: async () => {},
    log: () => {},
    retryIntervalMs: 0,
  });
  assert.equal(result, 'skipped');
  assert.equal(lookups, 0);
  assert.equal(probes, 0);
});

test('skips quickly in auto mode when Prowlarr service is absent from DNS', async () => {
  let probes = 0;
  let lookups = 0;
  const result = await waitForProwlarr({
    profileValue: 'auto',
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

test('waits for Prowlarr in auto mode when DNS resolves it', async () => {
  let probes = 0;
  const result = await waitForProwlarr({
    profileValue: 'auto',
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
      profileValue: 'true',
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

test('handles https URLs and invalid BUILTIN_PROWLARR_URL gracefully', async () => {
  assert.equal(await checkProwlarr('not-a-valid-url'), false);
  assert.equal(await checkProwlarr('ftp://prowlarr:9696/ping'), false);
  assert.equal(await checkProwlarr('https://127.0.0.1:1/ping', 50), false);

  const logs = [];
  const skipped = await waitForProwlarr({
    profileValue: 'auto',
    baseUrl: 'not-a-valid-url',
    log: (msg) => logs.push(msg),
  });
  assert.equal(skipped, 'skipped');
  assert.ok(logs.some((line) => line.includes('Invalid BUILTIN_PROWLARR_URL')));

  await assert.rejects(
    waitForProwlarr({
      profileValue: 'true',
      baseUrl: 'ftp://prowlarr:9696',
      log: () => {},
    }),
    /Invalid BUILTIN_PROWLARR_URL/,
  );

  let seenProtocol;
  const httpsReady = await waitForProwlarr({
    profileValue: 'true',
    baseUrl: 'https://prowlarr.internal:9696',
    probe: async (url) => {
      seenProtocol = url.protocol;
      return true;
    },
    log: () => {},
  });
  assert.equal(httpsReady, 'ready');
  assert.equal(seenProtocol, 'https:');
});
