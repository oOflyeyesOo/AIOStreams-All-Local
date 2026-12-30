const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('index.html', 'utf8');
const source = fs.readFileSync('assets/app.js', 'utf8');
// Shared UI helpers (setPill / setBusy / withBusy / setTestStep*) that
// extracted functions such as runOperations depend on.
const sharedHelpers = source.slice(source.indexOf('function setPill('), source.indexOf('let usenetPasswordSaved'));
// Provider field tables — handleImportConfig, defined inside
// runOperations, derives its import key list from `fields`.
const fieldTables = source.slice(source.indexOf('const providers'), source.indexOf('function escapeHtml'));

function makeElement(tagName = 'div', id = '') {
  const el = {
    tagName: tagName.toUpperCase(),
    id,
    className: '',
    style: {},
    dataset: {},
    attributes: {},
    handlers: {},
    children: [],
    value: '',
    checked: false,
    disabled: false,
    _text: '',
    _html: '',
    get innerHTML() {
      return this._html;
    },
    set innerHTML(v) {
      this._html = String(v ?? '');
      this._text = '';
      this.children = [];
    },
    get textContent() {
      if (this.children.length > 0) {
        return this._text + this.children.map(c => c.textContent || '').join('');
      }
      if (this._text) return this._text;
      if (this._html) return this._html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
      return '';
    },
    set textContent(v) {
      this._text = String(v ?? '');
      this._html = '';
      this.children = [];
    },
    get classList() {
      return {
        add: (...cls) => {
          const set = new Set((el.className || '').split(/\s+/).filter(Boolean));
          cls.forEach(c => set.add(c));
          el.className = Array.from(set).join(' ');
        },
        remove: (...cls) => {
          const set = new Set((el.className || '').split(/\s+/).filter(Boolean));
          cls.forEach(c => set.delete(c));
          el.className = Array.from(set).join(' ');
        },
        contains: c => (el.className || '').split(/\s+/).includes(c),
      };
    },
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k] ?? null; },
    removeAttribute(k) { delete this.attributes[k]; },
    addEventListener(type, fn) { this.handlers[type] = fn; },
    append(...nodes) {
      for (const n of nodes) {
        if (n && typeof n === 'object') {
          n.parentNode = this;
          this.children.push(n);
        }
      }
    },
    appendChild(node) {
      this.append(node);
      return node;
    },
    closest(selector) {
      if (selector === '.op-card' && this._card) return this._card;
      return null;
    },
  };
  return el;
}

function createDiagnosticsEnv(options = {}) {
  const nodes = new Map();
  const notices = [];
  const copied = [];

  const getOrCreate = (id) => {
    if (!nodes.has(id)) {
      const el = makeElement(id.startsWith('btn-') || id.startsWith('run-') ? 'button' : 'div', id);
      if (id.endsWith('-state-pill')) {
        el._card = makeElement('div', `card-for-${id}`);
      }
      nodes.set(id, el);
    }
    return nodes.get(id);
  };

  const document = {
    hidden: false,
    createElement: tag => makeElement(tag),
    getElementById: id => (options.missingIds?.has(id) ? null : getOrCreate(id)),
    querySelectorAll: selector => selector === '[data-zilean-badge]' ? [getOrCreate('zilean-badge')] : [],
    addEventListener: () => {},
  };

  const escapeFn = source.match(/function escapeHtml\(str\) \{[\s\S]*?\n\}/)[0];
  const telemetrySlice = source.slice(
    source.indexOf('function resourceThresholdLevel('),
    source.indexOf('function startHealthStream()')
  );
  const reachabilitySlice = source.slice(
    source.indexOf('function renderReachabilityResults('),
    source.lastIndexOf("document.getElementById('btn-test-cf-reachability')")
  );
  const opsFn = source.match(/async function runOperations\(\) \{[\s\S]*?\n\}/)[0];

  const context = vm.createContext({
    document,
    window: {},
    URL,
    Date,
    console,
    cachedEnv: options.cachedEnv || {},
    lastCardResources: null,
    lastZileanStats: null,
    cachedCloudflareStatus: null,
    pollTimer: null,
    readinessTimer: null,
    startHealthStream: () => {},
    pollSetup: () => {},
    pollPlaybackReadiness: () => {},
    refreshMaintenance: async () => {},
    pruneBackups: async () => {},
    api: options.api || (async () => ({ success: true })),
    notify: (msg, isError) => notices.push({ msg, isError: Boolean(isError) }),
    copyToClipboard: async (text, msg, btn) => {
      copied.push({ text, msg, btn });
      if (btn) btn.textContent = 'Copied! ✓';
      return true;
    },
    setTimeout,
    clearTimeout,
    setInterval: () => 1,
    clearInterval: () => {},
  });

  vm.runInContext(escapeFn + '\n' + sharedHelpers + '\n' + fieldTables + '\n' + telemetrySlice + '\n' + reachabilitySlice + '\n' + opsFn, context);
  return { context, nodes, document, notices, copied, getOrCreate };
}

test('index.html preserves all Diagnostics IDs and exposes new QoL elements', () => {
  const requiredIds = [
    'telemetry', 'health-last-updated', 'auto-refresh-select', 'refresh-health', 'run-watchdog-probe',
    'health-fleet-count', 'health-mem-used', 'health-mem-host', 'health-mem-fill',
    'health-cpu-load', 'health-cpu-fill', 'health-watchdog-state', 'health-backup-summary',
    'zilean-cache-card', 'zilean-scraping-badge', 'zilean-dmm-availability',
    'zilean-torrent-hash-count', 'zilean-last-sync-status', 'zilean-schedule-hint',
    'fleet-details', 'telemetry-table-body', 'backup-schedule-select', 'btn-prune-backups',
    'operations', 'btn-copy-diagnostics',
    'run-diagnostics', 'btn-download-diagnostics', 'diagnostics-output', 'diagnostics-state-pill',
    'card-reachability', 'btn-test-reachability', 'reachability-summary', 'reachability-results',
    'reachability-state-pill', 'reachability-status-dot',
    'run-smoke-test', 'smoke-kind', 'smoke-id', 'smoke-output', 'smoke-state-pill',
    'validate-provider', 'provider-check', 'provider-key', 'provider-output', 'provider-state-pill',
    'btn-probe-flaresolverr', 'flaresolverr-output', 'flaresolverr-state-pill',
    'btn-run-benchmark', 'benchmark-output', 'benchmark-state-pill',
    'recommend-profile', 'profile-output', 'profile-state-pill',
    'show-update-plan', 'update-output', 'update-state-pill',
  ];
  for (const id of requiredIds) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected Diagnostics element id="${id}" in index.html`);
  }
});

test('refreshHealthTelemetry updates last-updated badge, threshold bar levels, and fleet RAM/CPU coding', async () => {
  const evilName = '<img src=x onerror=alert(1)>';
  const env = createDiagnosticsEnv({
    api: async (path) => {
      if (path === '/api/health-stats') {
        return {
          success: true,
          timestamp: '2026-12-03T18:30:15.000Z',
          resources: {
            container_count: 3,
            total_mem_gb: 13.6,
            host_limit_gb: 16,
            host_mem_percent: 86,
            total_cpu_percent: 62,
            containers: [
              { name: 'aiostreams', cpu_percent: 12.4, mem_used_mb: 256, mem_limit_mb: 1024, mem_percent: 25, net_io: '1MB / 2MB', status: 'running' },
              { name: 'zilean', cpu_percent: 45.0, mem_used_mb: 750, mem_limit_mb: 1000, mem_percent: 75, net_io: '4MB / 1MB', status: 'restarting' },
              { name: evilName, cpu_percent: 78.2, mem_used_mb: 900, mem_limit_mb: 1000, mem_percent: 90, net_io: '0B / 0B', status: 'unhealthy' },
            ],
          },
          watchdog: { healthy_count: 13, total_services: 14, overall: 'degraded' },
          backup: { count: 4, total_size_mb: 32.5 },
          zilean: { healthy: true, cached_hashes: 420000, latency_ms: 9.2 },
          indexer_health: { healthy_indexers: 3, total_indexers: 4 },
        };
      }
      return { success: true };
    },
  });

  await vm.runInContext('refreshHealthTelemetry()', env.context);

  const updatedBadge = env.nodes.get('health-last-updated');
  assert.equal(updatedBadge.dataset.state, 'ok');
  assert.match(updatedBadge.textContent, /^Updated: /);

  const memFill = env.nodes.get('health-mem-fill');
  assert.equal(memFill.style.width, '86%');
  assert.equal(memFill.dataset.level, 'high');
  assert.match(env.nodes.get('health-mem-used').className, /text-red/);

  const cpuFill = env.nodes.get('health-cpu-fill');
  assert.equal(cpuFill.style.width, '62%');
  assert.equal(cpuFill.dataset.level, 'warn');
  assert.match(env.nodes.get('health-cpu-load').className, /text-amber/);

  const rows = env.nodes.get('telemetry-table-body').children;
  assert.equal(rows.length, 3);
  assert.match(rows[0].innerHTML, /text-green/);
  assert.match(rows[0].innerHTML, /badge-healthy/);
  assert.match(rows[1].innerHTML, /text-amber/);
  assert.match(rows[1].innerHTML, /badge-warn/);
  assert.match(rows[2].innerHTML, /text-red/);
  assert.match(rows[2].innerHTML, /badge-danger/);
  assert.doesNotMatch(rows[2].innerHTML, /<img/);
  assert.match(rows[2].innerHTML, /&lt;img/);
});

test('refreshHealthTelemetry handles empty container list and API failures cleanly', async () => {
  const env = createDiagnosticsEnv({
    api: async () => { throw new Error('telemetry timeout'); },
  });
  await vm.runInContext('refreshHealthTelemetry()', env.context);
  assert.equal(env.nodes.get('health-last-updated').dataset.state, 'error');
  assert.equal(env.nodes.get('health-last-updated').textContent, 'Update failed');

  env.context.api = async () => ({
    success: true,
    timestamp: '2026-12-03T18:35:00.000Z',
    resources: { container_count: 0, host_mem_percent: 20, total_cpu_percent: 5, containers: [] },
    watchdog: { healthy_count: 0, total_services: 0, overall: 'healthy' },
    backup: { count: 0, total_size_mb: 0 },
    zilean: { healthy: false },
  });
  await vm.runInContext('refreshHealthTelemetry()', env.context);
  assert.equal(env.nodes.get('health-mem-fill').dataset.level, 'ok');
  assert.equal(env.nodes.get('health-cpu-fill').dataset.level, 'ok');
  assert.match(env.nodes.get('telemetry-table-body').children[0].innerHTML, /No active containers reported/);
  assert.match(env.nodes.get('zilean-badge').textContent, /offline/);
});

test('Zilean Cache Card indicator reflects ZILEAN_ENABLE_SCRAPING active, paused, and off states with schedule hint', async () => {
  const env = createDiagnosticsEnv({
    missingIds: new Set(['enable-dmm', 'zilean-pause-scraping', 'zilean-scrape-schedule', 'stack-tz']),
    cachedEnv: {
      ENABLE_DMM: 'true',
      ZILEAN_ENABLE_SCRAPING: 'true',
      ZILEAN_SCRAPE_SCHEDULE: '0 4 * * *',
      TZ: 'America/Chicago',
    },
  });

  await vm.runInContext('updateZileanCacheStats({ healthy: true, cached_hashes: 123456, latency_ms: 8 })', env.context);
  const badge = env.nodes.get('zilean-scraping-badge');
  const hint = env.nodes.get('zilean-schedule-hint');
  assert.equal(badge.dataset.state, 'active');
  assert.equal(badge.textContent, 'Scraping active');
  assert.match(hint.textContent, /0 4 \* \* \* \(America\/Chicago\)/);
  assert.equal(env.nodes.get('zilean-cache-card').dataset.zileanState, 'active');

  env.context.cachedEnv.ZILEAN_ENABLE_SCRAPING = 'false';
  await vm.runInContext('updateZileanCacheStats({ healthy: true, cached_hashes: 123456 })', env.context);
  assert.equal(badge.dataset.state, 'paused');
  assert.equal(badge.textContent, 'Scraping paused');
  assert.match(hint.textContent, /Schedule paused \(0 4 \* \* \* America\/Chicago\)/);

  env.context.cachedEnv.ENABLE_DMM = 'false';
  await vm.runInContext('updateZileanCacheStats({ healthy: false })', env.context);
  assert.equal(badge.dataset.state, 'off');
  assert.equal(badge.textContent, 'Search off');
  assert.match(hint.textContent, /DMM search disabled/);
});

test('Troubleshooting action buttons manage loading state pills and always release busy state on errors', async () => {
  let rejectDiag;
  const env = createDiagnosticsEnv({
    api: async (path) => {
      if (path === '/api/diagnostics') {
        return new Promise((_, rej) => { rejectDiag = rej; });
      }
      if (path === '/api/benchmark') {
        return {
          internal_latencies: {
            aiostreams: { status: 'ok', latency_ms: 4.2 },
            zilean: { status: 'error', error: 'timeout' },
          },
          debrid_latencies: { realdebrid: { status: 'ok', latency_ms: 52.1 } },
        };
      }
      if (path === '/api/flaresolverr') {
        return { status: 'ok', message: 'Bypassarr session active' };
      }
      if (path === '/api/validate-provider') {
        return { status: 'valid', detail: 'TMDB key verified' };
      }
      if (path === '/api/smoke-test') {
        return { success: true, streams: 3 };
      }
      if (path === '/api/profile-recommendation') {
        return { recommended: 'all', ram_gb: 32 };
      }
      if (path === '/api/update-plan') {
        return { up_to_date: true };
      }
      return { success: true };
    },
  });

  await vm.runInContext('runOperations()', env.context);

  const diagBtn = env.nodes.get('run-diagnostics');
  diagBtn.textContent = 'Run diagnostics 🔍';
  const pendingDiag = diagBtn.handlers.click({ currentTarget: diagBtn });
  assert.equal(diagBtn.disabled, true);
  assert.equal(diagBtn.getAttribute('aria-busy'), 'true');
  assert.equal(env.nodes.get('diagnostics-state-pill').dataset.state, 'running');
  assert.equal(env.nodes.get('diagnostics-state-pill').textContent, 'Running…');

  rejectDiag(new Error('502 Bad Gateway'));
  await pendingDiag;
  assert.equal(diagBtn.disabled, false);
  assert.equal(diagBtn.getAttribute('aria-busy'), null);
  assert.equal(env.nodes.get('diagnostics-state-pill').dataset.state, 'error');
  assert.equal(env.nodes.get('diagnostics-state-pill').textContent, 'Failed');
  assert.equal(env.nodes.get('diagnostics-output').textContent, '502 Bad Gateway');

  const benchBtn = env.nodes.get('btn-run-benchmark');
  await benchBtn.handlers.click({ currentTarget: benchBtn });
  assert.equal(env.nodes.get('benchmark-state-pill').dataset.state, 'warn');
  assert.equal(env.nodes.get('benchmark-state-pill').textContent, 'Partial');
  assert.match(env.nodes.get('benchmark-output').textContent, /4\.2 ms \(OK\)/);

  const flaresolverrBtn = env.nodes.get('btn-probe-flaresolverr');
  await flaresolverrBtn.handlers.click({ currentTarget: flaresolverrBtn });
  assert.equal(env.nodes.get('flaresolverr-state-pill').dataset.state, 'ok');
  assert.equal(env.nodes.get('flaresolverr-state-pill').textContent, 'Online');

  env.nodes.get('provider-check').value = 'tmdb';
  env.nodes.get('provider-key').value = 'secret-test-key';
  const provBtn = env.nodes.get('validate-provider');
  await provBtn.handlers.click({ currentTarget: provBtn });
  assert.equal(env.nodes.get('provider-state-pill').dataset.state, 'ok');
  assert.equal(env.nodes.get('provider-key').value, '');

  for (const [btnId, pillId, expectedState] of [
    ['run-smoke-test', 'smoke-state-pill', 'ok'],
    ['recommend-profile', 'profile-state-pill', 'ok'],
    ['show-update-plan', 'update-state-pill', 'ok'],
  ]) {
    const b = env.nodes.get(btnId);
    await b.handlers.click({ currentTarget: b });
    assert.equal(env.nodes.get(pillId).dataset.state, expectedState);
  }
});

test('Reachability pill updates only for Troubleshooting reachability and Copy Diagnostics Summary copies telemetry + outputs safely', async () => {
  const env = createDiagnosticsEnv({
    api: async (path) => {
      if (path === '/api/reachability') {
        return {
          success: true,
          ok: true,
          checks: [{ id: 'internal:aio', name: 'AIOStreams', category: 'internal', status: 'ok', ok: true, latency_ms: 2.3 }],
        };
      }
      if (path === '/api/diagnostics') {
        return {
          checks: [{ name: 'docker', status: 'ready', detail: 'Socket reachable' }],
          integrations: [{ name: 'AIOStreams', reachable: true }],
          configuredKeys: ['TMDB_API_KEY'],
        };
      }
      return { success: true };
    },
  });

  await vm.runInContext('runOperations()', env.context);

  // Setup CF reachability test should NOT overwrite Troubleshooting's #reachability-state-pill
  const reachPill = env.getOrCreate('reachability-state-pill');
  reachPill.dataset.state = 'idle';
  reachPill.textContent = 'Not tested';
  await vm.runInContext("runReachabilityCheck({ resultsId: 'cf-reachability-results' })", env.context);
  assert.equal(reachPill.dataset.state, 'idle');
  assert.equal(reachPill.textContent, 'Not tested');

  // Troubleshooting reachability button updates #reachability-state-pill
  const reachBtn = env.nodes.get('btn-test-reachability');
  await reachBtn.handlers.click({ currentTarget: reachBtn });
  assert.equal(env.nodes.get('reachability-state-pill').dataset.state, 'ok');
  assert.equal(env.nodes.get('reachability-state-pill').textContent, 'Healthy');

  // Populate diagnostics & sensitive key input (which must never be copied)
  const diagBtn = env.nodes.get('run-diagnostics');
  await diagBtn.handlers.click({ currentTarget: diagBtn });
  env.getOrCreate('health-fleet-count').textContent = '10 Containers';
  env.getOrCreate('health-last-updated').textContent = 'Updated: 12:00:00';
  env.getOrCreate('provider-key').value = 'DO-NOT-COPY-RAW-SECRET';

  const copyBtn = env.nodes.get('btn-copy-diagnostics');
  await copyBtn.handlers.click({ currentTarget: copyBtn });
  assert.equal(env.copied.length, 1);
  const summary = env.copied[0].text;
  assert.match(summary, /AIO PORTAL DIAGNOSTICS SUMMARY/);
  assert.match(summary, /10 Containers/);
  assert.match(summary, /DOCKER: Socket reachable/);
  assert.match(summary, /Checked connections are healthy/);
  assert.doesNotMatch(summary, /DO-NOT-COPY-RAW-SECRET/);
});

test('Run diagnostics renders setup warnings surfaced by /api/diagnostics', async () => {
  const env = createDiagnosticsEnv({
    api: async (path) => {
      if (path === '/api/diagnostics') {
        return {
          checks: [{ name: 'docker', status: 'ready', detail: 'Socket reachable' }],
          integrations: [{ name: 'AIOStreams', reachable: true }],
          configuredKeys: ['TMDB_API_KEY'],
          warnings: ['Warning: SubSense could not start. Setup can continue without SubSense.'],
        };
      }
      return { success: true };
    },
  });

  await vm.runInContext('runOperations()', env.context);

  const diagBtn = env.nodes.get('run-diagnostics');
  await diagBtn.handlers.click({ currentTarget: diagBtn });
  const output = env.nodes.get('diagnostics-output').textContent;
  assert.match(output, /=== SETUP WARNINGS ===/);
  assert.match(output, /SubSense could not start/);
  assert.match(output, /SAVED CREDENTIALS/);
});

test('refreshEngineStatus renders Running, Stopped, Unavailable, and error states safely', async () => {
  let nextEngineResponse = {
    available: true,
    program: { running: true, version: 'v2.1.0', uptimeMs: 180000 },
    engines: {
      usenet: { state: 'ready', via: 'direct' },
      torrent: { state: 'standby', via: null },
    },
    library: {
      usenet: { total: 42 },
      torrent: { total: 7 },
    },
  };
  let shouldThrow = false;

  const env = createDiagnosticsEnv({
    api: async (path) => {
      if (path === '/api/engine-status') {
        if (shouldThrow) throw new Error('network down');
        return nextEngineResponse;
      }
      return { success: true };
    },
  });

  await vm.runInContext('refreshEngineStatus()', env.context);
  const valEl = env.nodes.get('engine-status-val');
  const subEl = env.nodes.get('engine-status-sub');
  assert.equal(valEl.textContent, 'Running');
  assert.equal(valEl.className, 'stat-val text-green');
  assert.match(subEl.textContent, /v2\.1\.0/);
  assert.match(subEl.textContent, /up 3m/);
  assert.match(subEl.textContent, /usenet: ready via direct/);
  assert.match(subEl.textContent, /usenet library 42/);
  assert.match(subEl.textContent, /torrent: standby/);

  nextEngineResponse = { available: true, program: { running: false }, engines: {}, library: {} };
  await vm.runInContext('refreshEngineStatus()', env.context);
  assert.equal(valEl.textContent, 'Stopped');
  assert.equal(valEl.className, 'stat-val text-amber');
  assert.equal(subEl.textContent, 'Engine idle');

  nextEngineResponse = { available: false };
  await vm.runInContext('refreshEngineStatus()', env.context);
  assert.equal(valEl.textContent, 'Unavailable');
  assert.equal(subEl.textContent, 'Engine API not reachable');

  shouldThrow = true;
  await vm.runInContext('refreshEngineStatus()', env.context);
  assert.equal(valEl.textContent, 'Unavailable');
  assert.equal(subEl.textContent, 'Engine API not reachable');
});
