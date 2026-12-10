'use strict';

const http = require('node:http');
const https = require('node:https');
const dns = require('node:dns').promises;
const { setTimeout: sleep } = require('node:timers/promises');

const REQUIRED_VALUES = new Set(['true', '1', 'yes', 'required']);
const DISABLED_VALUES = new Set(['false', '0', 'no', 'off', 'skip']);
const HEALTH_PATH = '/ping';
const WAIT_TIMEOUT_MS = 180_000;
const RETRY_INTERVAL_MS = 1_000;
const DISCOVERY_INTERVAL_MS = 500;
const DISCOVERY_ATTEMPTS = 5;
const AUTO_DISCOVERY_ATTEMPTS = 10;

function profileRequiresProwlarr(value) {
  const normalized = String(value || '').trim().toLowerCase();
  return REQUIRED_VALUES.has(normalized);
}

function checkProwlarr(url, timeoutMs = 3_000) {
  return new Promise((resolve) => {
    try {
      const parsed = typeof url === 'string' ? new URL(url) : url;
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        resolve(false);
        return;
      }
      const client = parsed.protocol === 'https:' ? https : http;
      const request = client.get(parsed, { timeout: timeoutMs }, (response) => {
        response.resume();
        resolve(response.statusCode === 200);
      });
      request.on('timeout', () => request.destroy());
      request.on('error', () => resolve(false));
    } catch {
      resolve(false);
    }
  });
}

async function waitForProwlarr(options = {}) {
  const {
    profileValue = process.env.AIOSTREAMS_PROWLARR_WAIT || 'auto',
    baseUrl = process.env.BUILTIN_PROWLARR_URL || 'http://prowlarr:9696',
    lookup = dns.lookup,
    probe = checkProwlarr,
    pause = sleep,
    timeoutMs = WAIT_TIMEOUT_MS,
    retryIntervalMs = RETRY_INTERVAL_MS,
    discoveryIntervalMs = DISCOVERY_INTERVAL_MS,
    discoveryAttempts,
    log = console.log,
  } = options;
  const normalized = String(profileValue || 'auto').trim().toLowerCase();
  if (DISABLED_VALUES.has(normalized)) {
    log('[AIOStreams] Prowlarr readiness wait disabled; skipping.');
    return 'skipped';
  }
  let url;
  try {
    url = new URL(baseUrl);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
      throw new Error(`Unsupported protocol: ${url.protocol}`);
    }
  } catch (error) {
    if (profileRequiresProwlarr(normalized)) {
      throw new Error(`Invalid BUILTIN_PROWLARR_URL "${baseUrl}": ${error.message}`);
    }
    log(`[AIOStreams] Invalid BUILTIN_PROWLARR_URL (${baseUrl}); skipping readiness wait.`);
    return 'skipped';
  }
  url.pathname = HEALTH_PATH;
  url.search = '';
  url.hash = '';

  if (!profileRequiresProwlarr(normalized)) {
    const attempts = discoveryAttempts
      ?? (normalized === 'auto' ? AUTO_DISCOVERY_ATTEMPTS : DISCOVERY_ATTEMPTS);
    let found = false;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      try {
        await lookup(url.hostname);
        found = true;
        break;
      } catch {
        if (attempt + 1 < attempts) await pause(discoveryIntervalMs);
      }
    }
    if (!found) {
      log('[AIOStreams] Prowlarr is not active in this deployment; skipping readiness wait.');
      return 'skipped';
    }
  }

  log(`[AIOStreams] Waiting for Prowlarr readiness at ${url.origin}${HEALTH_PATH}.`);
  const deadline = Date.now() + timeoutMs;
  do {
    if (await probe(url)) {
      log('[AIOStreams] Prowlarr is ready.');
      return 'ready';
    }
    if (Date.now() >= deadline) break;
    await pause(retryIntervalMs);
  } while (Date.now() <= deadline);

  throw new Error(`Prowlarr did not become ready within ${Math.ceil(timeoutMs / 1000)} seconds.`);
}

if (require.main === module) {
  waitForProwlarr().catch((error) => {
    console.error(`[AIOStreams] ERROR: ${error.message}`);
    process.exitCode = 1;
  });
}

module.exports = { checkProwlarr, profileRequiresProwlarr, waitForProwlarr };
