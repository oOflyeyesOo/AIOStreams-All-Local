const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('index.html', 'utf8');
const source = fs.readFileSync('assets/app.js', 'utf8');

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
    hidden: false,
    disabled: false,
    _text: '',
    href: '',
    title: '',
    src: '',
    open: false,
    get textContent() {
      if (this.children.length > 0) {
        return this._text + this.children.map(c => c.textContent || '').join('');
      }
      return this._text;
    },
    set textContent(v) {
      this._text = String(v ?? '');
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
        toggle: (c, force) => {
          const set = new Set((el.className || '').split(/\s+/).filter(Boolean));
          const shouldAdd = force !== undefined ? Boolean(force) : !set.has(c);
          if (shouldAdd) set.add(c);
          else set.delete(c);
          el.className = Array.from(set).join(' ');
          return shouldAdd;
        },
        contains: (c) => (el.className || '').split(/\s+/).includes(c),
      };
    },
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k] ?? null; },
    removeAttribute(k) { delete this.attributes[k]; },
    addEventListener(type, fn) { this.handlers[type] = fn; },
    removeEventListener(type) { delete this.handlers[type]; },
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
    replaceChildren(...nodes) {
      this.children = [];
      this.append(...nodes);
    },
    remove() {
      if (this.parentNode && Array.isArray(this.parentNode.children)) {
        this.parentNode.children = this.parentNode.children.filter(c => c !== this);
      }
    },
    closest(selector) {
      if (!selector) return null;
      const tag = selector.toUpperCase();
      if (this.tagName === tag) return this;
      return null;
    },
    querySelector(selector) {
      const cls = selector.startsWith('.') ? selector.slice(1) : null;
      const walk = (node) => {
        for (const child of node.children || []) {
          if (cls && child.classList.contains(cls)) return child;
          const found = walk(child);
          if (found) return found;
        }
        return null;
      };
      return walk(this);
    },
    querySelectorAll(selector) {
      const results = [];
      const cls = selector.startsWith('.') ? selector.slice(1) : null;
      const walk = (node) => {
        for (const child of node.children || []) {
          if (cls && child.classList.contains(cls)) results.push(child);
          walk(child);
        }
      };
      walk(this);
      return results;
    },
    click() {
      if (typeof this.handlers.click === 'function') {
        return this.handlers.click({
          target: this,
          currentTarget: this,
          preventDefault() {},
          stopPropagation() {},
        });
      }
    },
  };
  return el;
}

function createServicesEnv(options = {}) {
  const nodes = new Map();
  const calls = [];
  const logCalls = [];
  const viewerCalls = [];
  const notices = [];
  const copied = [];
  const timers = [];

  const document = {
    activeElement: null,
    createElement(tag) {
      return makeElement(tag);
    },
    getElementById(id) {
      if (!nodes.has(id)) {
        const tag = id.startsWith('filter-services-') ? 'button' : 'div';
        nodes.set(id, makeElement(tag, id));
      }
      return nodes.get(id);
    },
    querySelectorAll(selector) {
      if (selector === '[data-resources-for]') {
        const found = [];
        const walk = (node) => {
          if (node?.dataset && 'resourcesFor' in node.dataset) found.push(node);
          for (const child of node?.children || []) walk(child);
        };
        for (const root of nodes.values()) walk(root);
        return found;
      }
      return [];
    },
  };

  const integrationsData = options.integrations || [];
  const context = vm.createContext({
    document,
    URL,
    location: new URL(options.locationUrl || 'http://server:8088'),
    window: { scrollX: 0, scrollY: 0, scrollTo() {} },
    cachedEnv: options.cachedEnv || { ports: { aiostreams: 3001 } },
    cachedManifestInfo: options.cachedManifestInfo || {
      baseUrl: 'http://server:8088',
      uuid: 'user-123',
      jellyfinEnabled: true,
    },
    confirm: options.confirm || (() => true),
    setTimeout: options.setTimeout || ((fn) => { timers.push(fn); return timers.length; }),
    clearTimeout: () => {},
    notify: (msg, isErr) => notices.push({ msg, isErr: Boolean(isErr) }),
    copyToClipboard: (text, msg) => copied.push({ text, msg }),
    showContainerLogs: (name) => logCalls.push(name),
    showLumiereStats: () => {},
    startLumiereRebuild: async () => true,
    lumiereStatusLabel: () => 'Building index…',
    playerLoginIdentity: () => 'player-1',
    api: async (path, reqOptions) => {
      calls.push({ path, options: reqOptions });
      if (options.api) return options.api(path, reqOptions);
      if (path === '/api/integrations') return { integrations: integrationsData };
      if (path.startsWith('/api/logs')) return { success: true, logs: options.logs || '' };
      if (path === '/api/lumiere/stats') return { success: true, online: true, phase: 'idle', ready: true, docs: 125000, episodes: 2100000 };
      if (path === '/api/restart') return { success: true, message: 'Restart initiated.' };
      return { success: true };
    },
  });

  const viewerCode = source.slice(
    source.indexOf('let activeElementBeforeFrameDialog = null;'),
    source.indexOf('let activeElementBeforeDialog = null;')
  );
  const servicesCode = source.slice(
    source.indexOf('async function refreshServices()'),
    source.indexOf('let isPollSetupInFlight = false;')
  );
  const cardResourcesCode = source.slice(
    source.indexOf('function formatCardCheckedAt('),
    source.indexOf('function buildDiagnosticsSummary(')
  );
  vm.runInContext(viewerCode + '\n' + servicesCode + '\n' + cardResourcesCode, context);

  // Stats HUD wiring lives inside initShortcutsAndHUD in the full app; slice
  // just that segment (button consts through the HUD listeners) so tests can
  // click the toggle without booting the whole shortcuts init.
  const hudBase = source.indexOf('function initShortcutsAndHUD()');
  const hudStart = source.indexOf("const toggleHudBtn", hudBase);
  const hudEnd = source.indexOf('const launchEmbeddedBtn', hudStart);
  if (hudBase !== -1 && hudStart !== -1 && hudEnd !== -1) {
    vm.runInContext(source.slice(hudStart, hudEnd), context);
  }

  if (options.trackViewer !== false) {
    const origOpen = context.openServiceViewer;
    context.openServiceViewer = (name, url, directUrl) => {
      viewerCalls.push({ name, url, directUrl });
      return origOpen(name, url, directUrl);
    };
  }
  vm.runInContext('bindServiceFilterControls()', context);

  return {
    context,
    document,
    nodes,
    calls,
    logCalls,
    viewerCalls,
    notices,
    copied,
    timers,
  };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

test('restart completion releases replacement cards and failure restores latest status and filter', async () => {
  for (const fails of [false, true]) {
    const pending = deferred();
    const service = { name: 'Prowlarr', enabled: true, reachable: true };
    const env = createServicesEnv({ api: async path => {
      if (path === '/api/integrations') return { integrations: [{ ...service }] };
      if (path === '/api/restart') return pending.promise;
      return { success: true };
    } });
    await vm.runInContext('refreshServices()', env.context);
    env.nodes.get('filter-services-online').click();
    const original = env.nodes.get('service-grid').children[0];
    original.querySelector('.service-restart-btn').click();
    assert.equal(original.hidden, true, 'Starting service no longer matches Online');
    service.reachable = false;
    await vm.runInContext('refreshServices()', env.context);
    const replacement = env.nodes.get('service-grid').children[0];
    assert.notEqual(replacement, original);
    assert.equal(replacement.querySelector('.service-restart-btn').disabled, true);
    if (fails) pending.reject(new Error('Restart rejected'));
    else pending.resolve({ success: true });
    await new Promise(setImmediate);
    const button = replacement.querySelector('.service-restart-btn');
    assert.equal(button.disabled, false);
    assert.equal(button.getAttribute('aria-busy'), null);
    assert.equal(button.textContent, 'Restart ↻');
    assert.equal(replacement.querySelector('.service-state').textContent, fails ? 'Stopped' : 'Starting');
    assert.equal(replacement.hidden, true);
    env.nodes.get('filter-services-attention').click();
    assert.equal(replacement.hidden, false);
  }
});

test('index.html preserves required Services IDs and filter controls', () => {
  for (const id of [
    'integrations',
    'service-grid',
    'services-summary',
    'services-summary-dot',
    'services-online-pill',
    'service-status-strip',
    'log-alerts-card',
    'log-alerts-list',
    'log-alerts-count',
    'log-alerts-clear',
    'service-filter-bar',
    'filter-services-all',
    'filter-services-online',
    'filter-services-attention',
    'filter-count-all',
    'filter-count-online',
    'filter-count-attention',
    'open-service-logs',
    'refresh-services',
    'service-frame-modal',
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Expected #${id} in index.html`);
  }
});

test('refreshServices renders status pills, role badges, normalized service keys, and inline actions', async () => {
  const env = createServicesEnv({
    integrations: [
      { name: 'AIOStreams', group: 'Core', enabled: true, reachable: true, proxyUrl: '/service-proxy/aiostreams/', uiUrl: 'http://server:3001' },
      { name: 'Bypassarr', group: 'Indexers', enabled: true, reachable: true, uiUrl: 'http://server:8191' },
      { name: 'Yomi Anime Meta', group: 'Metadata', enabled: true, starting: true, reachable: false, uiUrl: 'http://server:7006' },
      { name: 'BttrSubs', group: 'Subtitles', enabled: true, reachable: false, uiUrl: 'http://server:7001' },
      { name: 'Pictorium', group: 'Metadata', enabled: false, reachable: false },
      { name: 'LumiereDB', group: 'Metadata', enabled: true, reachable: true, proxyUrl: '/service-proxy/lumiere-db/' },
    ],
  });

  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);

  const grid = env.nodes.get('service-grid');
  assert.equal(grid.children.length, 6);

  const [aioCard, bypassarrCard, kitsuCard, bttrCard, postersCard, lumiereCard] = grid.children;

  // Status pills: Online, Starting, Stopped, Profile Off
  assert.equal(aioCard.querySelector('.service-state').textContent, 'Online');
  assert.equal(aioCard.dataset.serviceState, 'reachable');

  assert.equal(kitsuCard.querySelector('.service-state').textContent, 'Starting');
  assert.equal(kitsuCard.dataset.serviceState, 'starting');

  assert.equal(bttrCard.querySelector('.service-state').textContent, 'Stopped');
  assert.equal(bttrCard.dataset.serviceState, 'unreachable');

  assert.equal(postersCard.querySelector('.service-state').textContent, 'Profile Off');
  assert.equal(postersCard.dataset.serviceState, 'profile-disabled');

  // Role badges
  assert.equal(aioCard.querySelector('.service-role-badge').textContent, 'Debrid/Store');
  assert.equal(bypassarrCard.querySelector('.service-role-badge').textContent, 'Indexer');
  assert.equal(kitsuCard.querySelector('.service-role-badge').textContent, 'Metadata');
  assert.equal(bttrCard.querySelector('.service-role-badge').textContent, 'Media/Subtitles');
  assert.equal(postersCard.querySelector('.service-role-badge').textContent, 'Metadata');

  // Normalized service keys for Logs & Restart
  assert.equal(bypassarrCard.dataset.serviceKey, 'flaresolverr');
  assert.equal(kitsuCard.dataset.serviceKey, 'anime-meta');
  assert.equal(lumiereCard.dataset.serviceKey, 'lumiere-db');

  // Inline Logs action uses normalized key
  bypassarrCard.querySelector('.service-log-link').click();
  kitsuCard.querySelector('.service-log-link').click();
  assert.deepEqual(env.logCalls, ['flaresolverr', 'anime-meta']);

  // Open UI opens embedded viewer for embeddable URL
  aioCard.querySelector('.service-open-btn').click();
  assert.equal(env.viewerCalls.length, 1);
  assert.equal(env.viewerCalls[0].name, 'AIOStreams');
  assert.equal(env.viewerCalls[0].url, '/service-proxy/aiostreams/');

  // Restart button present only on active restartable services (omitted on Profile Off Pictorium)
  assert.ok(aioCard.querySelector('.service-restart-btn'));
  assert.ok(bypassarrCard.querySelector('.service-restart-btn'));
  assert.ok(kitsuCard.querySelector('.service-restart-btn'));
  assert.ok(bttrCard.querySelector('.service-restart-btn'));
  assert.ok(lumiereCard.querySelector('.service-restart-btn'));
  assert.equal(postersCard.querySelector('.service-restart-btn'), null);

  // Summary & counter pill & filter counts
  assert.equal(env.nodes.get('services-summary').textContent, '3 of 5 enabled services reachable · 1 optional off');
  assert.equal(env.nodes.get('services-online-pill').textContent, '3/5 Online');
  assert.equal(env.nodes.get('services-online-pill').dataset.state, 'warn');
  assert.equal(env.nodes.get('filter-count-all').textContent, '6');
  assert.equal(env.nodes.get('filter-count-online').textContent, '3');
  assert.equal(env.nodes.get('filter-count-attention').textContent, '2');

  // Request-flow strip: headline plus one node per enabled service,
  // chain order starting with AIOStreams (disabled Pictorium excluded).
  const strip = env.nodes.get('service-status-strip');
  assert.equal(strip.querySelector('.service-flow-headline').textContent, '2 need attention');
  const flowNodes = strip.children.filter((child) => child.className === 'service-flow-node');
  assert.equal(flowNodes.length, 5);
  assert.equal(flowNodes[0].dataset.serviceKey, 'aiostreams');
  assert.equal(flowNodes[0].dataset.state, 'online');
  assert.ok(flowNodes.some((child) => child.dataset.state === 'attention'));

  // Setup-state chips (Easy Scripts dots): reachable = set up,
  // profile-off = not set up.
  const aioSetup = aioCard.querySelector('.service-setup-dot');
  assert.equal(aioSetup.dataset.setupState, 'set-up');
  assert.match(aioSetup.textContent, /Set up/);
  const postersSetup = postersCard.querySelector('.service-setup-dot');
  assert.equal(postersSetup.dataset.setupState, 'not-set-up');
  assert.match(postersSetup.textContent, /Not set up/);

  // Fold toggle hides the card body and flips its affordance.
  const foldBtn = aioCard.querySelector('.service-fold-btn');
  assert.ok(foldBtn, 'service card has a fold button');
  assert.equal(foldBtn.textContent, '▾');
  foldBtn.click();
  assert.equal(aioCard.classList.contains('is-folded'), true);
  assert.equal(foldBtn.textContent, '▸');
  foldBtn.click();
  assert.equal(aioCard.classList.contains('is-folded'), false);
});

test('log alerts digest surfaces recent warning and error lines and opens logs on click', async () => {
  const env = createServicesEnv({
    integrations: [
      { name: 'AIOStreams', enabled: true, reachable: true, uiUrl: 'http://server:3001' },
    ],
    logs: [
      '2026-12-12 INFO startup complete',
      '2026-12-12 ERROR auth failed for profile x',
      '2026-12-12 WARN slow upstream response',
      '2026-12-12 ERROR second failure here',
    ].join('\n'),
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setTimeout(resolve, 0));
  const card = env.nodes.get('log-alerts-card');
  assert.equal(card.hidden, false);
  assert.match(env.nodes.get('log-alerts-count').textContent, /3 lines/);
  const list = env.nodes.get('log-alerts-list');
  assert.equal(list.children.length, 3);
  assert.match(list.children[0].textContent, /second failure/);
  list.children[0].click();
  assert.deepEqual(env.logCalls, ['aiostreams']);
});

test('Open UI falls back to external link when service URL cannot be embedded', async () => {
  const env = createServicesEnv({
    locationUrl: 'https://portal.example.com',
    integrations: [
      { name: 'Prowlarr', group: 'Indexers', enabled: true, reachable: true, uiUrl: 'http://192.168.1.50:9696' },
    ],
  });

  await vm.runInContext('refreshServices()', env.context);
  const card = env.nodes.get('service-grid').children[0];
  const openEl = card.querySelector('.service-open-btn');
  assert.equal(openEl.tagName, 'A');
  assert.equal(openEl.href, 'http://192.168.1.50:9696');
  assert.equal(openEl.textContent, 'Open UI ↗');
});

test('filter pill bar filters cards, shows empty state when needed, and preserves selection across refresh', async () => {
  const current = [
    { name: 'AIOStreams', group: 'Core', enabled: true, reachable: true },
    { name: 'Prowlarr', group: 'Indexers', enabled: true, reachable: false },
    { name: 'Yomi Anime Meta', group: 'Metadata', enabled: false, reachable: false },
  ];
  const env = createServicesEnv({
    api: async (path) => (path === '/api/integrations' ? { integrations: current } : { success: true }),
  });

  await vm.runInContext('refreshServices()', env.context);
  const grid = env.nodes.get('service-grid');

  assert.equal(env.nodes.get('service-status-strip').querySelector('.service-flow-headline').textContent, '1 needs attention');

  // Filter: Attention / Stopped
  env.nodes.get('filter-services-attention').click();
  assert.equal(env.nodes.get('filter-services-attention').getAttribute('aria-pressed'), 'true');
  assert.equal(env.nodes.get('filter-services-all').getAttribute('aria-pressed'), 'false');
  assert.equal(grid.children[0].hidden, true);  // AIOStreams (Online)
  assert.equal(grid.children[1].hidden, false); // Prowlarr (Stopped)
  assert.equal(grid.children[2].hidden, true);  // Yomi Anime Meta (Profile Off)

  // Now Prowlarr comes online -> refresh keeps Attention filter active and shows empty state
  current[1].reachable = true;
  await vm.runInContext('refreshServices()', env.context);
  assert.equal(env.nodes.get('services-online-pill').textContent, '2/2 Online');
  assert.equal(env.nodes.get('services-online-pill').dataset.state, 'ok');
  const emptyState = grid.querySelector('.service-empty-state');
  assert.ok(emptyState, 'Expected empty state when 0 cards match Attention filter');
  assert.match(emptyState.textContent, /All enabled services are online/);

  // Clicking "Show all services" resets back to All
  emptyState.querySelector('.text-button').click();
  assert.equal(env.nodes.get('filter-services-all').getAttribute('aria-pressed'), 'true');
  assert.equal(grid.querySelector('.service-empty-state'), null);
  assert.equal(grid.children.filter(c => !c.hidden).length, 3);
});

test('one-click Restart confirms, disables button & sets Starting pill during flight, and handles errors cleanly', async () => {
  const pending = deferred();
  let confirmReply = false;
  let shouldFail = false;

  const env = createServicesEnv({
    confirm: () => confirmReply,
    integrations: [
      { name: 'Prowlarr', group: 'Indexers', enabled: true, reachable: true },
    ],
    api: async (path, reqOptions) => {
      if (path === '/api/integrations') {
        return { integrations: [{ name: 'Prowlarr', group: 'Indexers', enabled: true, reachable: true }] };
      }
      if (path === '/api/restart') {
        await pending.promise;
        if (shouldFail) throw new Error('Docker socket busy');
        return { success: true, message: 'Restart initiated for prowlarr.' };
      }
      return { success: true };
    },
  });

  await vm.runInContext('refreshServices()', env.context);
  const card = env.nodes.get('service-grid').children[0];
  const restartBtn = card.querySelector('.service-restart-btn');
  const statusPill = card.querySelector('.service-state');

  // Cancelled confirmation does not call /api/restart
  await restartBtn.click();
  assert.equal(env.calls.filter(c => c.path === '/api/restart').length, 0);
  assert.equal(restartBtn.disabled, false);

  // Confirmed restart disables button, sets Starting state, and guards against duplicate clicks
  confirmReply = true;
  const firstRun = restartBtn.click();
  assert.equal(restartBtn.disabled, true);
  assert.equal(restartBtn.getAttribute('aria-busy'), 'true');
  assert.equal(restartBtn.textContent, 'Restarting…');
  assert.equal(statusPill.textContent, 'Starting');
  assert.equal(card.dataset.serviceState, 'starting');

  // Duplicate click while in flight is ignored
  await restartBtn.click();
  assert.equal(env.calls.filter(c => c.path === '/api/restart').length, 1);

  pending.resolve();
  await firstRun;
  await new Promise(setImmediate);
  assert.equal(restartBtn.disabled, false);
  assert.equal(restartBtn.getAttribute('aria-busy'), null);
  assert.equal(restartBtn.textContent, 'Restart ↻');
  const restartCall = env.calls.find(c => c.path === '/api/restart');
  assert.deepEqual(JSON.parse(restartCall.options.body), { service: 'prowlarr' });
  assert.equal(env.notices.at(-1).isErr, false);
  assert.match(env.notices.at(-1).msg, /Restart initiated for prowlarr/);
  assert.ok(env.timers.length >= 1, 'Schedules follow-up status refresh');

  // Failure restores previous status pill and re-enables button
  shouldFail = true;
  const failPending = deferred();
  const origApi = env.context.api;
  env.context.api = async (path, reqOptions) => {
    if (path === '/api/restart') {
      await failPending.promise;
      throw new Error('Docker socket busy');
    }
    return origApi(path, reqOptions);
  };
  const failRun = restartBtn.click();
  assert.equal(statusPill.textContent, 'Starting');
  failPending.resolve();
  await failRun;
  await new Promise(setImmediate);
  assert.equal(restartBtn.disabled, false);
  assert.equal(statusPill.textContent, 'Online');
  assert.equal(card.dataset.serviceState, 'reachable');
  assert.equal(env.notices.at(-1).isErr, true);
  assert.match(env.notices.at(-1).msg, /Could not restart Prowlarr: Docker socket busy/);
});

test('openServiceViewer hides Stats HUD for admin dashboards and reveals it for web player', () => {
  const env = createServicesEnv({ trackViewer: false });
  const dialog = env.document.getElementById('service-frame-modal');
  dialog.showModal = () => { dialog.open = true; };

  vm.runInContext("openServiceViewer('Prowlarr', '/service-proxy/prowlarr/', 'http://server:9696')", env.context);
  assert.equal(env.nodes.get('btn-toggle-stats-hud').style.display, 'none');
  assert.equal(env.nodes.get('service-frame-title').textContent, 'Prowlarr');

  dialog.open = false;
  vm.runInContext("openServiceViewer('AIOStreams Web Player', 'http://server:3001/jellyfin/web/')", env.context);
  assert.equal(env.nodes.get('btn-toggle-stats-hud').style.display, '');
});

test('openServiceViewer upgrades unauthenticated web player URLs using cachedManifestInfo', () => {
  const env = createServicesEnv({ trackViewer: false });
  const dialog = env.document.getElementById('service-frame-modal');
  dialog.showModal = () => { dialog.open = true; };
  vm.runInContext(`cachedManifestInfo = {
    jellyfinWebPlayerProxy: '/jellyfin/fixture-uuid/fixture-enc/web/',
    jellyfinWebPlayer: 'http://server:3001/jellyfin/fixture-uuid/fixture-enc/web/'
  };`, env.context);

  vm.runInContext("openServiceViewer('AIOStreams Web Player', '/jellyfin/web/', 'http://server:3001/jellyfin/web/')", env.context);
  assert.equal(env.nodes.get('service-frame-iframe').src, '/jellyfin/fixture-uuid/fixture-enc/web/');
  assert.equal(env.nodes.get('service-frame-external').href, '/jellyfin/fixture-uuid/fixture-enc/web/');
  assert.equal(env.nodes.get('service-frame-direct').href, 'http://server:3001/jellyfin/fixture-uuid/fixture-enc/web/');
  assert.equal(env.nodes.get('service-frame-direct').style.display, '');
  assert.ok(!env.nodes.get('service-frame-direct').title.includes('fixture-enc'), 'direct link tooltip must not expose mount token');
  assert.equal(env.nodes.get('btn-toggle-stats-hud').style.display, '');

  // Already-authenticated custom player URLs are preserved untouched.
  dialog.open = false;
  vm.runInContext("openServiceViewer('AIOStreams Web Player', '/jellyfin/custom-u/custom-e/web/', 'http://server:3001/jellyfin/custom-u/custom-e/web/')", env.context);
  assert.equal(env.nodes.get('service-frame-iframe').src, '/jellyfin/custom-u/custom-e/web/');
  assert.equal(env.nodes.get('service-frame-direct').href, 'http://server:3001/jellyfin/custom-u/custom-e/web/');

  // Bare /jellyfin/ upgrades and preserves query/hash suffixes.
  dialog.open = false;
  vm.runInContext("openServiceViewer('AIOStreams Web Player', '/jellyfin/?tab=home#top', 'http://server:3001/jellyfin/?tab=home#top')", env.context);
  assert.equal(env.nodes.get('service-frame-iframe').src, '/jellyfin/fixture-uuid/fixture-enc/web/?tab=home#top');
  assert.equal(env.nodes.get('service-frame-direct').href, 'http://server:3001/jellyfin/fixture-uuid/fixture-enc/web/?tab=home#top');

  // Non-player dashboards never switch to the Jellyfin web player URL.
  dialog.open = false;
  vm.runInContext("openServiceViewer('AIOStreams', '/stremio/u/e/configure', 'http://server:3001/stremio/u/e/configure')", env.context);
  assert.equal(env.nodes.get('service-frame-iframe').src, '/stremio/u/e/configure');
  assert.equal(env.nodes.get('service-frame-direct').href, 'http://server:3001/stremio/u/e/configure');
  assert.equal(env.nodes.get('btn-toggle-stats-hud').style.display, 'none');

  // Non-player URLs with query strings do not leak raw query values into direct tooltip.
  dialog.open = false;
  vm.runInContext("openServiceViewer('Prowlarr', '/service-proxy/prowlarr/', 'http://server:9696/?apikey=secret-token')", env.context);
  assert.ok(!env.nodes.get('service-frame-direct').title.includes('secret-token'), 'direct link tooltip must not expose query params');

  // Reopening while closing cancels the pending close timer and keeps iframe intact.
  dialog.classList.add('closing');
  vm.runInContext("openServiceViewer('Prowlarr', '/service-proxy/prowlarr/', 'http://server:9696')", env.context);
  assert.equal(dialog.classList.contains('closing'), false);
  assert.equal(env.nodes.get('service-frame-iframe').src, '/service-proxy/prowlarr/');

  // When cachedManifestInfo.proxyOrigin is set, relative proxy paths load on the isolated proxy origin.
  dialog.open = false;
  vm.runInContext("cachedManifestInfo = { proxyOrigin: 'http://proxy.server:8089' };", env.context);
  vm.runInContext("openServiceViewer('Prowlarr', '/service-proxy/prowlarr/', 'http://server:9696')", env.context);
  assert.equal(env.nodes.get('service-frame-iframe').src, 'http://proxy.server:8089/service-proxy/prowlarr/');
  assert.equal(env.nodes.get('service-frame-direct').href, 'http://server:9696');
});

test('Stats HUD paints live values from the embedded player video element', () => {
  const env = createServicesEnv({ trackViewer: false });
  const dialog = env.document.getElementById('service-frame-modal');
  dialog.showModal = () => { dialog.open = true; };
  vm.runInContext("openServiceViewer('AIOStreams Web Player', 'http://server:3001/jellyfin/web/')", env.context);

  const fakeVideo = {
    videoWidth: 1920, videoHeight: 1080, paused: false,
    currentTime: 100, duration: 6000,
    currentSrc: 'http://server:3001/stream.m3u8', src: '',
    buffered: {length: 1, start: () => 90, end: () => 132},
    getVideoPlaybackQuality: () => ({totalVideoFrames: 2400, droppedVideoFrames: 7}),
  };
  env.nodes.get('service-frame-iframe').contentDocument = {
    querySelector: (sel) => (sel === 'video' ? fakeVideo : null),
  };

  env.nodes.get('btn-toggle-stats-hud').click();
  assert.equal(env.nodes.get('player-stats-hud').style.display, 'block');
  assert.equal(env.nodes.get('hud-stat-resolution').textContent, '1920×1080');
  assert.equal(env.nodes.get('hud-stat-buffer').textContent, '32.0 s ahead');
  assert.equal(env.nodes.get('hud-stat-latency').textContent, '7');
  assert.equal(env.nodes.get('hud-stat-delivery').textContent, 'HLS adaptive');

  env.nodes.get('btn-toggle-stats-hud').click();
  assert.equal(env.nodes.get('player-stats-hud').style.display, 'none');
});

test('refreshServices renders AIOStreams player/quick actions and LumiereDB stats extras', async () => {
  const env = createServicesEnv({
    integrations: [
      { name: 'AIOStreams', group: 'Core', enabled: true, reachable: true, proxyUrl: '/service-proxy/aiostreams/', uiUrl: 'http://server:3001' },
      { name: 'AIOMetadata', group: 'Metadata', enabled: true, reachable: true, uiUrl: 'http://server:3002' },
      { name: 'Zilean', group: 'Indexers', enabled: true, reachable: true, uiUrl: 'http://server:3003' },
      { name: 'LumiereDB', group: 'Metadata', enabled: true, reachable: true, proxyUrl: '/service-proxy/lumiere-db/' },
    ],
  });

  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);

  const grid = env.nodes.get('service-grid');
  assert.equal(grid.children.length, 4);
  const [aioCard, metaCard, zileanCard, lumiereCard] = grid.children;
  const byText = (card, text) => [
    ...card.querySelectorAll('.service-embed-btn'),
    ...card.querySelectorAll('.service-log-link'),
  ].find((el) => el.textContent === text);

  // AIOStreams: Player link, Quick settings link, Jellyfin URL copy button
  const playerLink = byText(aioCard, 'Player ↗');
  assert.ok(playerLink, 'Expected Player link on AIOStreams card');
  assert.equal(playerLink.href, 'http://server:3001/jellyfin/web/');
  const aioQuick = byText(aioCard, 'Quick settings ↗');
  assert.ok(aioQuick, 'Expected Quick settings link on AIOStreams card');
  assert.equal(aioQuick.href, '#step-streaming-providers');
  const jellyfinBtn = byText(aioCard, 'Jellyfin URL ⧉');
  assert.ok(jellyfinBtn, 'Expected Jellyfin URL button on AIOStreams card');
  jellyfinBtn.click();
  assert.equal(env.copied.length, 1);
  assert.equal(env.copied[0].text, 'http://server:8088/jellyfin');

  // When cachedManifestInfo provides an authenticated jellyfinServer URL, copy uses it.
  vm.runInContext("cachedManifestInfo = { baseUrl: 'http://server:8088', jellyfinServer: 'http://server:8088/jellyfin/u1/e1' };", env.context);
  jellyfinBtn.click();
  assert.equal(env.copied.length, 2);
  assert.equal(env.copied[1].text, 'http://server:8088/jellyfin/u1/e1');

  // Quick settings links use the per-service anchor
  assert.equal(byText(metaCard, 'Quick settings ↗').href, '#step-addon-catalogs');
  assert.equal(byText(zileanCard, 'Quick settings ↗').href, '#stack-tuning-panel');

  // LumiereDB: stats badge populated from /api/lumiere/stats, plus stats/rebuild buttons
  const statsBadge = lumiereCard.querySelector('.service-meta-stats');
  assert.ok(statsBadge, 'Expected stats badge on LumiereDB card');
  assert.equal(statsBadge.id, 'lumiere-card-stats');
  assert.equal(statsBadge.textContent, 'Index · 125.0k titles · 2.10M episodes');
  assert.ok(byText(lumiereCard, 'Database stats ⓘ'), 'Expected Database stats button');
  assert.ok(byText(lumiereCard, 'Rebuild index ↻'), 'Expected Rebuild index button');
});

const byText = (card, text) => [
  ...card.querySelectorAll('.service-embed-btn'),
  ...card.querySelectorAll('.service-log-link'),
].find((el) => el.textContent === text);

const AIO_INTEGRATION = { name: 'AIOStreams', group: 'Core', enabled: true, reachable: true, proxyUrl: '/service-proxy/aiostreams/', uiUrl: 'http://server:3001' };

test('AIOStreams card shows a version badge from cachedEnv and a working Re-push config button', async () => {
  const env = createServicesEnv({
    integrations: [AIO_INTEGRATION],
    cachedEnv: { ports: { aiostreams: 3001 }, AIOSTREAMS_VERSION: '2.39.0' },
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);

  const aioCard = env.nodes.get('service-grid').children[0];
  assert.ok(aioCard, 'Expected AIOStreams service card');
  const badges = [...aioCard.querySelectorAll('.service-role-badge')].map((el) => el.textContent);
  assert.ok(badges.includes('v2.39.0'), `Expected version badge, got ${JSON.stringify(badges)}`);

  const repushBtn = byText(aioCard, 'Re-push config ↻');
  assert.ok(repushBtn, 'Expected Re-push config button on AIOStreams card');
  repushBtn.click();
  await new Promise(setImmediate);
  assert.ok(env.calls.some((call) => call.path === '/api/repush-config'
    && call.options && call.options.method === 'POST'), 'Expected POST to /api/repush-config');
  assert.ok(env.notices.some((notice) => !notice.isErr
    && notice.msg.includes('re-pushed')), 'Expected success notice after re-push');
  assert.equal(repushBtn.textContent, 'Re-push config ↻', 'Button label must be restored after re-push');
});

test('AIOStreams card hides the version badge without a version and fills it from /api/env when it appears', async () => {
  // No version anywhere: no badge.
  const empty = createServicesEnv({ integrations: [AIO_INTEGRATION] });
  await vm.runInContext('refreshServices()', empty.context);
  await new Promise(setImmediate);
  const emptyCard = empty.nodes.get('service-grid').children[0];
  const emptyBadges = [...emptyCard.querySelectorAll('.service-role-badge')].map((el) => el.textContent);
  assert.ok(!emptyBadges.some((text) => text.startsWith('v')), `No version badge expected, got ${JSON.stringify(emptyBadges)}`);

  // Version arrives later via /api/env: the badge fills in async.
  const env = createServicesEnv({
    integrations: [AIO_INTEGRATION],
    api: async (path) => {
      if (path === '/api/env') return { AIOSTREAMS_VERSION: '2.39.0', AIOSTREAMS_LATEST_VERSION: '2.40.0' };
      if (path === '/api/integrations') return { integrations: [AIO_INTEGRATION] };
      return { success: true };
    },
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);
  const aioCard = env.nodes.get('service-grid').children[0];
  const badges = [...aioCard.querySelectorAll('.service-role-badge')].map((el) => el.textContent);
  assert.ok(badges.some((text) => text.includes('v2.39.0') && text.includes('↑ v2.40.0')), `Expected async version badge with update hint, got ${JSON.stringify(badges)}`);
});

test('Re-push config failure notifies an error and re-enables the button', async () => {
  const env = createServicesEnv({
    integrations: [AIO_INTEGRATION],
    api: async (path) => {
      if (path === '/api/repush-config') return { success: false, error: 'fixture push failed' };
      if (path === '/api/integrations') return { integrations: [AIO_INTEGRATION] };
      return { success: true };
    },
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);
  const aioCard = env.nodes.get('service-grid').children[0];
  const repushBtn = byText(aioCard, 'Re-push config ↻');
  assert.ok(repushBtn, 'Expected Re-push config button on AIOStreams card');
  repushBtn.click();
  await new Promise(setImmediate);
  assert.ok(env.calls.some((call) => call.path === '/api/repush-config'
    && call.options && call.options.method === 'POST'), 'Expected POST to /api/repush-config');
  assert.ok(env.notices.some((notice) => notice.isErr
    && notice.msg.includes('fixture push failed')), 'Expected error notice on re-push failure');
  assert.equal(repushBtn.textContent, 'Re-push config ↻', 'Button label must be restored after failure');
});

test('mockup-9 infra cards route to service-infra-grid, omit flow strip, and render API external link', async () => {
  const env = createServicesEnv({
    integrations: [
      { name: 'AIOStreams', host: 'aiostreams', group: 'Core', reachable: true, enabled: true, uiUrl: 'http://server:3001' },
      { name: 'Yomi', host: 'yomi', group: 'Metadata', reachable: true, enabled: true, infra: true, uiUrl: 'http://server:8001/v4' },
      { name: 'Cloudflare Tunnel', host: 'cloudflared', group: 'Infra', reachable: false, enabled: true, infra: true },
    ],
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);

  const mainGrid = env.nodes.get('service-grid');
  const infraGrid = env.nodes.get('service-infra-grid');
  assert.equal(mainGrid.children.length, 1);
  assert.equal(infraGrid.children.length, 2);

  // Flow strip excludes infra services
  const flowStrip = env.nodes.get('service-status-strip');
  assert.match(flowStrip.textContent, /AIOStreams/);
  assert.doesNotMatch(flowStrip.textContent, /Yomi/);
  assert.doesNotMatch(flowStrip.textContent, /Cloudflare Tunnel/);

  // Yomi infra card gets an external API link rather than an interactive embed.
  const yomiCard = infraGrid.children[0];
  assert.equal(yomiCard.classList.contains('service-card-interactive'), false);
  const apiLink = byText(yomiCard, 'API ↗');
  assert.ok(apiLink, 'Expected external API link on infra card');
  assert.equal(apiLink.target, '_blank');

  // Filter applies across both service-grid and service-infra-grid
  await vm.runInContext("applyServiceFilter('attention')", env.context);
  assert.equal(mainGrid.children[0].hidden, true);
  assert.equal(infraGrid.children[0].hidden, true);
  assert.equal(infraGrid.children[1].hidden, false);
});

test('updateServiceCardResources paints CPU/MEM mini-bars, aio-tunnel alias, and hides absent containers', async () => {
  const env = createServicesEnv({
    integrations: [
      { name: 'AIOStreams', host: 'aiostreams', group: 'Core', reachable: true, enabled: true },
      { name: 'PostgreSQL', host: 'shared-postgres', group: 'Infra', reachable: true, enabled: true, infra: true },
      { name: 'Cloudflare Tunnel', host: 'cloudflared', group: 'Infra', reachable: true, enabled: true, infra: true },
    ],
  });
  await vm.runInContext('refreshServices()', env.context);
  await new Promise(setImmediate);

  vm.runInContext(`updateServiceCardResources([
    { name: 'aio-aiostreams-1', cpu_percent: 12.4, mem_percent: 45, mem_used_mb: 1536, mem_limit_mb: 2048 },
    { name: 'aio-tunnel', cpu_percent: 1.2, mem_percent: 10, mem_used_mb: 64, mem_limit_mb: 512 },
  ], '2026-12-14T09:05:06Z')`, env.context);

  const mainCard = env.nodes.get('service-grid').children[0];
  const aioRes = mainCard.querySelector('.service-card-resources');
  assert.equal(aioRes.hidden, false);
  assert.match(aioRes.textContent, /12\.4%/);
  assert.match(aioRes.textContent, /1\.5 GB \/ 2\.0 GB/);
  assert.match(aioRes.textContent, /checked 09:05:06Z/);

  const infraGrid = env.nodes.get('service-infra-grid');
  const pgRes = infraGrid.children[0].querySelector('.service-card-resources');
  const cfRes = infraGrid.children[1].querySelector('.service-card-resources');
  assert.equal(pgRes.hidden, true, 'Missing container resource host must remain hidden');
  assert.equal(cfRes.hidden, false, 'aio-tunnel must match cloudflared card');
  assert.match(cfRes.textContent, /64 MB \/ 512 MB/);
});
