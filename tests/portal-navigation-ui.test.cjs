const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

const html = fs.readFileSync('index.html', 'utf8');
const navJs = fs.readFileSync('assets/portal-navigation.js', 'utf8');
const css = fs.readFileSync('assets/app.css', 'utf8');
const { createNavigation } = require('../assets/portal-navigation.js');

// Guard tests for the page system (assets/portal-navigation.js). The fixture
// below is a hand-rolled DOM that mirrors the real index.html structure
// (verified by the id-presence assertions in each test);
// portal-navigation.js moves real nodes, so the mock has to support
// parent/child re-parenting, closest()/matches(), dataset and attribute
// sync, and the document/window event surface it uses.

// Baseline: the eight pages and the sections each one owns, in definition
// order. If a section is dropped from a page (or from index.html) this list
// catches it. Verified against index.html and portal-navigation.js.
const EXPECTED_PAGES = [
  ['home', 'Home', ['startup-readiness', 'home-guide', 'ready-actions', 'manifest', 'quick-settings-group', 'playback-test-card']],
  ['streaming', 'Streaming', ['step-streaming-providers']],
  ['catalog-playback', 'Catalog & playback', ['step-addon-catalogs']],
  ['extras', 'Extras', ['anime-section-card', 'live-tv-section']],
  ['remote-access', 'Access & Network', ['step-admin-network']],
  ['services-health', 'Services & Health', ['integrations', 'telemetry', 'operations']],
  ['people', 'People', ['player-users']],
  ['tools', 'Tools', ['maintenance', 'configuration-tools', 'activity-journal', 'stack-tuning-panel']],
];

// The old Setup wizard is dissolved: each step card lives on its own page.
const EXPECTED_STEP_PAGES = [
  ['step-admin-network', 'remote-access'],
  ['step-streaming-providers', 'streaming'],
  ['step-addon-catalogs', 'catalog-playback'],
];

// No quick-settings hub: every control lives on its own page and keeps
// serializing with #setup-form through the stamped form attribute.
const EXPECTED_CONTEXTUAL_CONTROLS = [
  ['streaming-mode', 'streaming'],
  ['aiometadata-template', 'catalog-playback'],
  ['enable-torrentio', 'catalog-playback'],
  ['enable-dmm', 'catalog-playback'],
  ['zilean-pause-scraping', 'catalog-playback'],
  ['enable-remuxdb', 'catalog-playback'],
  ['jellyfin-enabled', 'catalog-playback'],
  ['aio-precache-next-episode', 'catalog-playback'],
  ['enable-anime-support', 'extras'],
  ['aio-anime-replicas', 'extras'],
  ['enable-anime-sources', 'extras'],
  ['live-tv-enabled', 'extras'],
  ['stack-admin-password', 'remote-access'],
  ['base-url', 'remote-access'],
];

// Task navigation: which op-card controls belong to which task group, in
// definition order. Order matters: the first group is the one shown when a
// page is opened without a task hash, and the task nav links follow it.
const EXPECTED_TASK_GROUPS = {
  operations: [
    ['system', 'Full check', ['run-diagnostics', 'recommend-profile']],
    ['network', 'Network', ['btn-test-reachability']],
    ['playback', 'Playback & providers', ['run-smoke-test', 'validate-provider']],
    ['scrapers', 'Scrapers & speed', ['btn-probe-flaresolverr', 'btn-run-benchmark']],
  ],
  maintenance: [
    ['readiness', 'Readiness', ['readiness-output']],
    ['backups', 'Backups', ['btn-refresh-backups', 'btn-export-encrypted-bundle']],
    ['updates', 'Updates', ['show-update-plan']],
    ['storage', 'Storage', ['refresh-resources', 'clean-cache']],
  ],
};

// --- Minimal DOM -----------------------------------------------------------

function matchesSimple(el, part) {
  let rest = part;
  const tag = rest.match(/^[a-zA-Z][a-zA-Z0-9]*/);
  if (tag) {
    if (el.tagName.toLowerCase() !== tag[0].toLowerCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  while (rest.length) {
    if (rest[0] === '.') {
      const m = rest.match(/^\.([a-zA-Z0-9_-]+)/);
      if (!m || !el.classList.contains(m[1])) return false;
      rest = rest.slice(m[0].length);
    } else if (rest[0] === '#') {
      const m = rest.match(/^#([a-zA-Z0-9_-]+)/);
      if (!m || !el.id !== m[1]) return false;
      rest = rest.slice(m[0].length);
    } else if (rest[0] === '[') {
      const m = rest.match(/^\[([a-zA-Z0-9_-]+)(?:([~|^$*]?=)"([^"]*)")?\]/);
      if (!m) return false;
      const [, name, op, value] = m;
      const actual = el.getAttribute(name);
      if (actual === null) return false;
      if (op === '=') { if (actual !== value) return false; }
      else if (op === '^=') { if (!actual.startsWith(value)) return false; }
      rest = rest.slice(m[0].length);
    } else {
      return false;
    }
  }
  return true;
}

function matchesSelector(el, selector) {
  return selector.split(',').some(part => matchesSimple(el, part.trim()));
}

class MockElement {
  constructor(doc, tagName) {
    this._doc = doc;
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parentElement = null;
    this._classes = new Set();
    this.dataset = {};
    this.attributes = {};
    this._id = '';
    this.textContent = '';
    this.hidden = false;
    this.open = false;
    this.focused = false;
    this.focusCount = 0;
  }
  get id() { return this._id; }
  set id(value) {
    if (this._id) this._doc._byId.delete(this._id);
    this._id = String(value ?? '');
    if (this._id) this._doc._byId.set(this._id, this);
  }
  get className() { return [...this._classes].join(' '); }
  set className(value) {
    this._classes = new Set(String(value || '').split(/\s+/).filter(Boolean));
  }
  get classList() {
    const el = this;
    return {
      add(...names) { for (const n of names) el._classes.add(n); },
      remove(...names) { for (const n of names) el._classes.delete(n); },
      contains(name) { return el._classes.has(name); },
      toggle(name, force) {
        const next = force !== undefined ? force : !el._classes.has(name);
        if (next) el._classes.add(name); else el._classes.delete(name);
        return next;
      },
    };
  }
  get href() { return this.attributes.href ?? ''; }
  set href(value) { this.attributes.href = String(value); }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name.startsWith('data-')) {
      this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
    }
  }
  getAttribute(name) {
    if (name.startsWith('data-')) {
      const key = name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      if (key in this.dataset) return String(this.dataset[key]);
    }
    return name in this.attributes ? this.attributes[name] : null;
  }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name.startsWith('data-')) {
      delete this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())];
    }
  }
  appendChild(node) {
    if (node.parentElement) node.parentElement.removeChild(node);
    this.children.push(node);
    node.parentElement = this;
    return node;
  }
  append(...nodes) {
    for (const node of nodes) this.appendChild(node);
  }
  insertBefore(node, ref) {
    if (node.parentElement) node.parentElement.removeChild(node);
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx === -1) this.children.push(node);
    else this.children.splice(idx, 0, node);
    node.parentElement = this;
    return node;
  }
  removeChild(node) {
    const idx = this.children.indexOf(node);
    if (idx !== -1) this.children.splice(idx, 1);
    node.parentElement = null;
    return node;
  }
  replaceWith(node) {
    if (!this.parentElement) return;
    const idx = this.parentElement.children.indexOf(this);
    if (node.parentElement) node.parentElement.removeChild(node);
    this.parentElement.children.splice(idx, 1, node);
    node.parentElement = this.parentElement;
    this.parentElement = null;
  }
  matches(selector) { return matchesSelector(this, selector); }
  closest(selector) {
    let node = this;
    while (node) {
      if (node.matches(selector)) return node;
      node = node.parentElement;
    }
    return null;
  }
  contains(node) {
    let current = node;
    while (current) {
      if (current === this) return true;
      current = current.parentElement;
    }
    return false;
  }
  querySelector(selector) {
    const parts = selector.trim().split(/\s+/);
    const search = (root, index) => {
      for (const child of root.children) {
        if (index === parts.length - 1) {
          if (child.matches(parts[index])) return child;
        } else if (child.matches(parts[index])) {
          const deep = search(child, index + 1);
          if (deep) return deep;
        }
        const deeper = search(child, index);
        if (deeper) return deeper;
      }
      return null;
    };
    return search(this, 0);
  }
  querySelectorAll(selector) {
    const out = [];
    const walk = (root) => {
      for (const child of root.children) {
        if (child.matches(selector)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  focus() { this.focused = true; this.focusCount += 1; }
}

class MockDocument {
  constructor() {
    this._byId = new Map();
    this._handlers = {};
    this._events = [];
    this.documentElement = new MockElement(this, 'html');
  }
  createElement(tag) { return new MockElement(this, tag); }
  getElementById(id) { return this._byId.get(id) ?? null; }
  querySelector(selector) { return this.documentElement.querySelector(selector); }
  querySelectorAll(selector) { return this.documentElement.querySelectorAll(selector); }
  addEventListener(type, fn) { this._handlers[type] = fn; }
  dispatchEvent(event) { this._events.push(event); return true; }
}

class MockWindow {
  constructor() {
    this.location = { hash: '' };
    this._handlers = {};
    this._observers = [];
    const win = this;
    this.Event = class { constructor(type) { this.type = type; } };
    this.MutationObserver = class {
      constructor(callback) { this.callback = callback; win._observers.push(this); }
      observe(target, options) { this.target = target; this.options = options; }
      disconnect() {}
    };
  }
  addEventListener(type, fn) { this._handlers[type] = fn; }
}

function el(doc, tag, id, className) {
  const node = doc.createElement(tag);
  if (id) node.id = id;
  if (className) node.className = className;
  return node;
}

// Fixture mirroring the real index.html structure: main > topbar (eight
// links), startup-readiness hero, the stack status & connect card
// (quick-settings-group), playback-test-card, progress-panel,
// .workspace-grid (setup holding #setup-form with the parked footer and
// the three step details, integrations, advanced-tools holding telemetry,
// operations, maintenance, configuration-tools, player-users).
function navigationEnv() {
  const document = new MockDocument();
  const win = new MockWindow();
  const root = document.documentElement;
  const main = el(document, 'main');
  root.appendChild(main);

  const topbar = el(document, 'header', '', 'topbar');
  main.appendChild(topbar);
  const topbarLinks = [];
  for (const [href, label] of [
    ['#startup-readiness', 'Home'], ['#step-streaming-providers', 'Streaming'],
    ['#step-addon-catalogs', 'Catalog & playback'], ['#anime-section-card', 'Extras'],
    ['#step-admin-network', 'Access & Network'], ['#integrations', 'Services & Health'],
    ['#player-users', 'People'], ['#maintenance', 'Tools'],
  ]) {
    const link = el(document, 'a', '', 'topbar-nav-link');
    link.href = href;
    link.textContent = label;
    topbar.appendChild(link);
    topbarLinks.push(link);
  }

  const readiness = el(document, 'section', 'startup-readiness', 'startup-readiness waiting');
  main.appendChild(readiness);
  const homeGuide = el(document, 'section', 'home-guide', 'home-guide');
  main.appendChild(homeGuide);
  const title = el(document, 'h2', 'startup-title');
  title.textContent = 'Checking your stack';
  readiness.appendChild(title);
  const message = el(document, 'p', 'startup-message');
  message.textContent = 'Some services are still starting.';
  readiness.appendChild(message);
  const checklist = el(document, 'details', '', 'startup-checklist');
  const checklistBadge = el(document, 'span', 'startup-checks-badge', 'checks-summary-badge');
  checklistBadge.textContent = 'Checking…';
  checklist.appendChild(checklistBadge);
  const checklistPre = el(document, 'pre', 'startup-checks');
  checklistPre.textContent = 'Checking services…';
  checklist.appendChild(checklistPre);
  readiness.appendChild(checklist);
  const readyActions = el(document, 'div', 'ready-actions', 'ready-banner-bar');
  readyActions.hidden = true;
  readiness.appendChild(readyActions);
  const manifest = el(document, 'section', 'manifest', 'manifest-panel addon-hub-hero');
  readiness.appendChild(manifest);
  // The stack status & connect card: a tool-group <details> wrapper that
  // starts open, holding the status pills and the connect button.
  const quickSettingsGroup = el(document, 'details', 'quick-settings-group', 'tool-group');
  quickSettingsGroup.open = true;
  readiness.appendChild(quickSettingsGroup);
  const quickSettings = el(document, 'section', 'quick-settings', 'quick-settings-panel panel');
  quickSettingsGroup.appendChild(quickSettings);
  for (const mountId of ['quick-setting-streaming', 'quick-setting-metadata-preset',
                         'quick-control-dmm', 'quick-control-zilean-pause',
                         'quick-control-jellyfin', 'quick-control-precache']) {
    quickSettings.appendChild(el(document, 'div', mountId));
  }
  const quickState = el(document, 'span', 'quick-settings-state', 'quick-settings-state');
  quickSettings.appendChild(quickState);
  const quickMetadataState = el(document, 'p', 'quick-metadata-state', 'quick-settings-note');
  quickSettings.appendChild(quickMetadataState);
  const quickZileanPill = el(document, 'span', 'quick-zilean-scraping-pill', 'quick-status-pill');
  quickSettings.appendChild(quickZileanPill);
  const quickAnimePill = el(document, 'span', 'quick-anime-pill', 'quick-status-pill');
  quickSettings.appendChild(quickAnimePill);
  const quickAnimeControl = el(document, 'div', 'quick-control-anime');
  const quickEnableAnime = el(document, 'input', 'quick-enable-anime');
  quickEnableAnime.setAttribute('type', 'checkbox');
  quickAnimeControl.appendChild(quickEnableAnime);
  quickSettings.appendChild(quickAnimeControl);
  const quickApply = el(document, 'button', 'quick-settings-apply', 'primary-button');
  quickSettings.appendChild(quickApply);
  const playbackCard = el(document, 'div', 'playback-test-card', 'playback-test-card u-hidden');
  main.appendChild(playbackCard);
  const progress = el(document, 'section', 'progress-panel', 'progress-panel panel');
  progress.hidden = true;
  main.appendChild(progress);

  const grid = el(document, 'div', '', 'workspace-grid');
  main.appendChild(grid);
  const setup = el(document, 'section', 'setup', 'panel setup-panel');
  grid.appendChild(setup);
  const setupForm = el(document, 'form', 'setup-form');
  setup.appendChild(setupForm);
  const setupButton = el(document, 'button', 'setup-button', 'primary-button');
  setupForm.appendChild(setupButton);
  function step(id) {
    const details = el(document, 'details', '', 'tool-group');
    details.open = true;
    const card = el(document, 'div', id, 'setup-step-card');
    details.appendChild(card);
    setupForm.appendChild(details);
    return card;
  }
  const step1 = step('step-admin-network');
  const step2 = step('step-streaming-providers');
  const step3 = step('step-addon-catalogs');
  // Step 1 (now the Remote access page): addresses and access scope.
  const adminPassword = el(document, 'input', 'stack-admin-password');
  step1.appendChild(adminPassword);
  const baseUrl = el(document, 'input', 'base-url');
  step1.appendChild(baseUrl);
  // Step 2 (now the Streaming page): mode, profile picker, live TV.
  const modeSection = el(document, 'div', '', 'streaming-mode-section');
  const modeInput = el(document, 'input', 'streaming-mode');
  modeInput.setAttribute('type', 'hidden');
  modeSection.appendChild(modeInput);
  step2.appendChild(modeSection);
  const profileSection = el(document, 'div', '', 'source-profile-section');
  const profileSelect = el(document, 'select', 'source-profile');
  const profileAnime = el(document, 'input', 'profile-anime-sources');
  profileAnime.setAttribute('type', 'checkbox');
  profileSection.appendChild(profileSelect);
  profileSection.appendChild(profileAnime);
  step2.appendChild(profileSection);
  const liveTv = el(document, 'section', 'live-tv-section', 'live-tv-section');
  const liveTvEnabled = el(document, 'input', 'live-tv-enabled');
  liveTvEnabled.setAttribute('type', 'checkbox');
  liveTv.appendChild(liveTvEnabled);
  step2.appendChild(liveTv);
  // Step 3 (now the Catalog & playback page): template, sources, and the
  // anime card (which moves on to the Extras page).
  const sectionDivider = el(document, 'div', '', 'section-divider');
  step3.appendChild(sectionDivider);
  const templateBox = el(document, 'div', '', 'template-selector-box');
  const templateSelect = el(document, 'select', 'aiometadata-template');
  templateBox.appendChild(templateSelect);
  step3.appendChild(templateBox);
  const metadataFields = el(document, 'div', 'metadata-fields', 'field-grid');
  step3.appendChild(metadataFields);
  const publicDatabases = el(document, 'div', 'public-databases-panel', 'optional-setup');
  step3.appendChild(publicDatabases);
  const serviceQuickSettings = el(document, 'div', 'service-quick-settings', 'optional-setup');
  step3.appendChild(serviceQuickSettings);
  const subtitlesExtras = el(document, 'div', 'subtitles-extras-panel', 'optional-setup');
  step3.appendChild(subtitlesExtras);
  const trackingScrobbling = el(document, 'div', 'tracking-scrobbling-panel', 'optional-setup');
  step3.appendChild(trackingScrobbling);
  const playbackCaching = el(document, 'div', 'playback-caching-panel', 'optional-setup');
  step3.appendChild(playbackCaching);
  const playerPrefsCard = el(document, 'div', 'player-prefs-card', 'op-card');
  playerPrefsCard.appendChild(el(document, 'button', 'btn-save-player-prefs'));
  step3.appendChild(playerPrefsCard);
  for (const id of ['enable-torrentio', 'enable-dmm', 'zilean-pause-scraping',
                    'enable-remuxdb', 'aio-precache-next-episode', 'jellyfin-enabled']) {
    const label = el(document, 'label', '', 'optional-service');
    const input = el(document, 'input', id);
    input.setAttribute('type', 'checkbox');
    label.appendChild(input);
    step3.appendChild(label);
  }
  const animeCard = el(document, 'section', 'anime-section-card', 'op-card');
  const animeSupport = el(document, 'input', 'enable-anime-support');
  animeSupport.setAttribute('type', 'checkbox');
  const animeReplicas = el(document, 'input', 'aio-anime-replicas');
  animeReplicas.setAttribute('type', 'hidden');
  const animeSources = el(document, 'input', 'enable-anime-sources');
  animeSources.setAttribute('type', 'checkbox');
  animeCard.append(animeSupport, animeReplicas, animeSources);
  step3.appendChild(animeCard);

  const integrations = el(document, 'section', 'integrations', 'integrations-section');
  grid.appendChild(integrations);
  const advancedTools = el(document, 'details', 'advanced-tools', 'panel advanced-tools');
  grid.appendChild(advancedTools);

  const telemetry = el(document, 'section', 'telemetry', 'operations-section panel');
  advancedTools.appendChild(telemetry);
  const operations = el(document, 'section', 'operations', 'operations-section panel');
  advancedTools.appendChild(operations);
  const operationsGrid = el(document, 'div', '', 'operations-grid');
  operations.appendChild(operationsGrid);
  for (const controlId of ['run-diagnostics', 'btn-test-reachability', 'run-smoke-test',
                           'validate-provider', 'btn-probe-flaresolverr', 'btn-run-benchmark',
                           'recommend-profile']) {
    const card = el(document, 'div', '', 'op-card');
    const control = el(document, 'button', controlId, 'light-button');
    card.appendChild(control);
    operationsGrid.appendChild(card);
  }
  const maintenance = el(document, 'section', 'maintenance', 'operations-section panel');
  advancedTools.appendChild(maintenance);
  const maintenanceGrid = el(document, 'div', '', 'operations-grid');
  maintenance.appendChild(maintenanceGrid);
  for (const [controlId, tag] of [
    ['readiness-output', 'div'], ['btn-refresh-backups', 'button'], ['show-update-plan', 'button'],
    ['refresh-resources', 'button'],
    ['btn-export-encrypted-bundle', 'button'], ['clean-cache', 'button'],
  ]) {
    const card = el(document, 'div', '', 'op-card');
    const control = el(document, tag, controlId);
    card.appendChild(control);
    maintenanceGrid.appendChild(card);
  }
  const configTools = el(document, 'section', 'configuration-tools', 'operations-section panel');
  advancedTools.appendChild(configTools);
  const activityJournal = el(document, 'section', 'activity-journal', 'operations-section panel');
  advancedTools.appendChild(activityJournal);
  const stackTuningPanel = el(document, 'section', 'stack-tuning-panel', 'operations-section panel');
  advancedTools.appendChild(stackTuningPanel);
  const playerUsers = el(document, 'section', 'player-users', 'player-users-panel');
  advancedTools.appendChild(playerUsers);

  return {
    document, window: win,
    nodes: {
      main, topbarLinks, readiness, title, message, checklist, readyActions, manifest,
      quickSettingsGroup, quickSettings, quickState, quickMetadataState, quickZileanPill,
      quickAnimePill, quickEnableAnime, quickApply, playbackCard, progress, grid, setup,
      setupForm, setupButton, step1, step2, step3, modeInput, profileSelect, profileAnime,
      templateSelect, liveTv, liveTvEnabled, animeCard, animeSupport, animeReplicas,
      animeSources, adminPassword, baseUrl, integrations, advancedTools, telemetry,
      operations, maintenance, configTools, playerUsers,
    },
  };
}

function pagesByName(env) {
  const host = env.document.getElementById('portal-pages');
  const pages = {};
  for (const page of host.children) {
    if (page.classList.contains('portal-page')) pages[page.dataset.portalPage] = page;
  }
  return pages;
}

test('createNavigation builds eight pages with the expected sections', () => {
  for (const [, , ids] of EXPECTED_PAGES) {
    for (const id of ids) assert.ok(html.includes(`id="${id}"`), `Missing expected section id="${id}" in index.html`);
  }
  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  assert.ok(nav, 'createNavigation returned nothing');
  assert.equal(typeof nav.showTarget, 'function', 'createNavigation must return { showTarget }');

  const host = env.document.getElementById('portal-pages');
  assert.ok(host, '#portal-pages host missing');
  assert.equal(host.parentElement, env.nodes.main, 'host must live in <main>');
  assert.ok(env.nodes.main.children.indexOf(host) < env.nodes.main.children.indexOf(env.nodes.grid),
    'host must be inserted before .workspace-grid');

  const pages = pagesByName(env);
  assert.equal(Object.keys(pages).length, 8, 'eight pages expected');
  assert.equal(EXPECTED_PAGES.length, 8, 'baseline list drifted; update it deliberately, not silently');
  for (const [name, title] of EXPECTED_PAGES) {
    const page = pages[name];
    assert.ok(page, `missing page ${name}`);
    assert.equal(page.getAttribute('aria-label'), title, `page ${name} aria-label mismatch`);
  }
  // Every listed section ends up on the page that owns it.
  for (const [name, , ids] of EXPECTED_PAGES) {
    for (const id of ids) {
      const node = env.document.getElementById(id);
      assert.ok(node, `missing node #${id}`);
      assert.equal(node.closest('[data-portal-page]')?.dataset.portalPage, name,
        `#${id} must live on the ${name} page`);
    }
  }
  // Direct membership (ids visible as page children).
  assert.deepEqual(pages.home.children.filter(c => c.id).map(c => c.id),
    ['startup-readiness', 'home-guide', 'ready-actions', 'manifest', 'quick-settings-group', 'playback-test-card'],
    'home page membership mismatch');
  assert.deepEqual(pages.extras.children.filter(c => c.id).map(c => c.id),
    ['anime-section-card', 'live-tv-section'], 'extras page membership mismatch');

  // Setup output stays outside all pages, before the host.
  const progress = env.nodes.progress;
  assert.equal(progress.parentElement, env.nodes.main, 'progress-panel must stay in <main>, outside the pages');
  assert.ok(env.nodes.main.children.indexOf(progress) < env.nodes.main.children.indexOf(host),
    'progress-panel must sit before the pages host');

  // The emptied shells are marked, and navigation is enabled.
  assert.ok(env.nodes.grid.classList.contains('portal-empty-shell'), '.workspace-grid must be marked empty');
  assert.ok(env.nodes.advancedTools.classList.contains('portal-empty-shell'), '#advanced-tools must be marked empty');
  assert.ok(env.document.documentElement.classList.contains('portal-navigation-enabled'));

  // Initial state: Home visible, everything else hidden, status hidden.
  assert.equal(pages.home.hidden, false, 'Home must be visible on load');
  for (const name of ['streaming', 'catalog-playback', 'extras', 'remote-access',
                      'services-health', 'people', 'tools']) {
    assert.equal(pages[name].hidden, true, `${name} page must start hidden`);
  }
  const summary = env.document.getElementById('portal-status-summary');
  assert.ok(summary, 'status summary aside missing');
  assert.equal(summary.hidden, true, 'status summary must be hidden on the Home page');
});

test('quick-settings hub is dissolved: controls stay on their own pages', () => {
  for (const id of ['quick-setting-streaming', 'quick-setting-metadata-preset',
                    'quick-control-dmm', 'quick-control-zilean-pause',
                    'quick-control-jellyfin', 'quick-control-precache',
                    'quick-settings', 'quick-settings-title',
                    'quick-metadata-state', 'quick-zilean-scraping-pill',
                    'quick-anime-pill', 'quick-enable-anime']) {
    assert.ok(!html.includes(`id="${id}"`), `#${id} must be gone with the hub`);
  }
  for (const id of ['quick-settings-group', 'quick-settings-state', 'quick-settings-apply']) {
    assert.ok(html.includes(`id="${id}"`), `Missing connect card id="${id}" in index.html`);
  }

  const env = navigationEnv();
  createNavigation(env.document, env.window);

  assert.equal(env.document.querySelectorAll('.quick-setting-location').length, 0,
    'no shortcut links: controls stay in their source steps');
  assert.equal(env.document.querySelectorAll('.quick-setting-source-control').length, 0,
    'no controls are moved into a hub');

  for (const [controlId, pageName] of EXPECTED_CONTEXTUAL_CONTROLS) {
    assert.ok(html.includes(`id="${controlId}"`), `Missing expected control id="${controlId}" in index.html`);
    const control = env.document.getElementById(controlId);
    assert.ok(control, `fixture is missing #${controlId}`);
    assert.equal(control.closest('[data-portal-page]')?.dataset.portalPage, pageName,
      `#${controlId} must live on the ${pageName} page`);
    // Everything that used to serialize with #setup-form still does.
    assert.equal(control.getAttribute('form'), 'setup-form', `#${controlId} must keep form="setup-form"`);
  }
});

test('setup steps live on their own pages and cross-navigate', () => {
  for (const [id] of EXPECTED_STEP_PAGES) {
    assert.ok(html.includes(`id="${id}"`), `Missing setup step id="${id}" in index.html`);
  }
  assert.ok(html.includes('<form id="setup-form">'), '#setup-form missing');
  assert.ok(html.includes('id="setup-button"'), '#setup-button must stay in the form footer');

  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const pages = pagesByName(env);

  for (const [stepId, pageName] of EXPECTED_STEP_PAGES) {
    const card = env.document.getElementById(stepId);
    assert.equal(card.closest('[data-portal-page]')?.dataset.portalPage, pageName,
      `#${stepId} must live on the ${pageName} page`);
  }

  // The parked form shell still holds the submit button and stays outside
  // the pages: the sticky save bar and shortcuts click it programmatically.
  assert.ok(env.nodes.setupForm.contains(env.nodes.setupButton),
    '#setup-button must stay inside #setup-form');

  // Step targets switch to their pages, one at a time.
  assert.equal(nav.showTarget('#step-streaming-providers'), true);
  assert.equal(pages.streaming.hidden, false);
  assert.equal(pages['remote-access'].hidden, true);
  assert.equal(nav.showTarget('#step-addon-catalogs'), true);
  assert.equal(pages['catalog-playback'].hidden, false);
  assert.equal(pages.streaming.hidden, true);
  const quickSettings = env.document.getElementById('service-quick-settings');
  assert.equal(quickSettings.closest('.portal-task-panel')?.id, 'portal-task-catalogs',
    '#service-quick-settings must live inside the Catalogs & metadata tab panel');
  const publicDatabases = env.document.getElementById('public-databases-panel');
  assert.equal(publicDatabases.closest('.portal-task-panel')?.id, 'portal-task-catalogs',
    '#public-databases-panel must live inside the Catalogs & metadata tab panel');
  assert.equal(env.document.getElementById('subtitles-extras-panel').closest('.portal-task-panel')?.id, 'portal-task-subtitles-tracking',
    '#subtitles-extras-panel must live inside the Subtitles & tracking tab panel');
  assert.equal(env.document.getElementById('player-prefs-card').closest('.portal-task-panel')?.id, 'portal-task-playback-jellyfin',
    '#player-prefs-card must live inside the Playback & Jellyfin tab panel');
  assert.equal(nav.showTarget('#step-admin-network'), true);
  assert.equal(pages['remote-access'].hidden, false);
  assert.equal(pages['catalog-playback'].hidden, true);

  // A deep link inside a step opens that step's page and its details.
  const probe = env.document.createElement('input');
  probe.id = 'remote-probe';
  env.nodes.step1.appendChild(probe);
  assert.equal(nav.showTarget('#remote-probe'), true);
  assert.equal(pages['remote-access'].hidden, false);
});

test('grouped pages get subnav panels with the right labels', () => {
  const env = navigationEnv();
  createNavigation(env.document, env.window);
  const pages = pagesByName(env);
  const groups = {
    'services-health': { title: 'Services & Health', heading: '~/services --health', description: 'Watch the fleet, open a service, or investigate a problem.', links: [['#integrations', 'Services'], ['#telemetry', 'Health'], ['#operations', 'Troubleshooting']] },
    tools: { title: 'Tools', heading: '~/tools', description: 'Maintain your stack, manage updates and protect your configuration.', links: [['#maintenance', 'Maintenance'], ['#configuration-tools', 'Import & export'], ['#activity-journal', 'Activity'], ['#stack-tuning-panel', 'Stack tuning']] },
    people: { title: 'People', heading: '~/people', description: 'Share your player with separate profiles and watch history.', links: [['#player-users', 'Player users']] },
  };
  for (const [name, expected] of Object.entries(groups)) {
    const page = pages[name];
    const header = page.querySelector('.portal-page-header');
    assert.ok(header, `${name} page is missing its header`);
    assert.equal(header.querySelector('h1').textContent, expected.heading);
    assert.equal(header.querySelector('p').textContent, expected.description);
    const subnav = page.querySelector('.portal-page-subnav');
    assert.ok(subnav, `${name} page is missing its subnav`);
    assert.equal(subnav.getAttribute('aria-label'), `${expected.title} sections`);
    const links = subnav.children.filter(c => c.tagName === 'A');
    assert.deepEqual(links.map(l => [l.getAttribute('href'), l.textContent]), expected.links,
      `${name} subnav links mismatch`);
  }
  for (const id of ['integrations', 'telemetry', 'operations', 'maintenance',
                    'configuration-tools', 'activity-journal', 'stack-tuning-panel', 'player-users']) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected section id="${id}" in index.html`);
    const group = env.document.getElementById(id);
    assert.ok(group.classList.contains('portal-page-group'), `#${id} must be marked as a page group`);
    assert.equal(group.dataset.pagePanel, id, `#${id} must carry its own panel id`);
  }
});

test('navigation labels agree across topbar, mobile nav and keyboard shortcuts', () => {
  const section = (start, end) => {
    const s = html.indexOf(start);
    assert.ok(s !== -1, `Missing ${start} in index.html`);
    const e = html.indexOf(end, s);
    assert.ok(e !== -1, `Missing ${end} after ${start} in index.html`);
    return html.slice(s, e);
  };
  const topbar = section('<nav class="topbar-nav"', '</nav>');
  const mobile = section('<nav class="mobile-nav"', '</nav>');
  const shortcuts = section('<div class="shortcuts-grid', '</dialog>');
  const anchor = (block, href, label) => {
    assert.ok(new RegExp(`<a href="${href}"[^>]*>${label}</a>`).test(block),
      `expected a link to ${href} labelled "${label}"`);
  };
  const pageAnchors = [
    ['#startup-readiness', 'Home'], ['#step-streaming-providers', 'Streaming'],
    ['#step-addon-catalogs', 'Catalog &amp; playback'], ['#anime-section-card', 'Extras'],
    ['#step-admin-network', 'Access &amp; Network'], ['#integrations', 'Services &amp; Health'],
    ['#player-users', 'People'], ['#maintenance', 'Tools'],
  ];
  for (const [href, label] of pageAnchors) anchor(topbar, href, label);
  // The mobile nav labels the same eight destinations (short forms fit the
  // horizontally scrolling row; the row itself scrolls, see app.css).
  for (const [href, label] of [
    ['#startup-readiness', 'Home'], ['#step-streaming-providers', 'Streaming'],
    ['#step-addon-catalogs', 'Catalog'], ['#anime-section-card', 'Extras'],
    ['#step-admin-network', 'Access'], ['#integrations', 'Services'],
    ['#player-users', 'People'], ['#maintenance', 'Tools'],
  ]) {
    anchor(mobile, href, label);
  }
  // Keyboard cheat-sheet: one "Jump to <label> (#hash)" row per key, 1 to 8.
  for (const [key, href, label] of [
    ['1', '#startup-readiness', 'Home'], ['2', '#step-streaming-providers', 'Streaming'],
    ['3', '#step-addon-catalogs', 'Catalog &amp; playback'],
    ['4', '#anime-section-card', 'Extras'], ['5', '#step-admin-network', 'Access &amp; Network'],
    ['6', '#integrations', 'Services &amp; Health'], ['7', '#player-users', 'People'],
    ['8', '#maintenance', 'Tools'],
  ]) {
    assert.ok(shortcuts.includes(`<kbd>${key}</kbd>`), `shortcut ${key} must exist`);
    assert.ok(shortcuts.includes(`Jump to ${label} (${href})`),
      `shortcuts must say "Jump to ${label} (${href})"`);
  }
  // The retired page names are gone everywhere.
  for (const old of ['Overview', 'Setup', 'Users', 'Diagnostics',
                     'Services &amp; Shares', 'Health &amp; Telemetry',
                     'Diagnostics &amp; Benchmarks', 'Maintenance &amp; Backups']) {
    assert.ok(!topbar.includes(old) && !mobile.includes(old) && !shortcuts.includes(old),
      `"${old}" must not appear in any nav label`);
  }
  assert.ok(!html.includes('>Full Setup</a>'), 'the retired "Full Setup" link must be gone');
});

test('mobile nav scrolls horizontally so all eight links fit a narrow phone', () => {
  const mobileBlock = css.slice(css.indexOf('@media (max-width: 600px)'));
  const navRule = mobileBlock.slice(mobileBlock.indexOf('.mobile-nav {'),
    mobileBlock.indexOf('}', mobileBlock.indexOf('.mobile-nav {')));
  assert.ok(navRule.includes('overflow-x: auto'), '.mobile-nav must scroll horizontally at <=600px');
  assert.ok(navRule.includes('justify-content: flex-start'),
    '.mobile-nav must not use space-around once it can overflow (it would clip the leftmost links)');
  assert.ok(mobileBlock.includes('.mobile-nav-link') && mobileBlock.includes('flex-shrink: 0'),
    '.mobile-nav-link must not shrink at <=600px');
  assert.ok(css.slice(css.indexOf('.mobile-nav {'), css.indexOf('.mobile-nav-link')).includes('position: fixed'),
    '.mobile-nav must stay position: fixed so it cannot widen the page');
});

test('task navigation groups the op-cards and shows the first group', () => {
  for (const groups of Object.values(EXPECTED_TASK_GROUPS)) {
    for (const [, , controls] of groups) {
      for (const id of controls) assert.ok(html.includes(`id="${id}"`), `Missing expected task control id="${id}" in index.html`);
    }
  }
  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);

  for (const [sectionId, expectedGroups] of Object.entries(EXPECTED_TASK_GROUPS)) {
    const section = env.document.getElementById(sectionId);
    const taskNav = section.querySelector('.portal-task-nav');
    assert.ok(taskNav, `#${sectionId} is missing its task nav`);
    const links = taskNav.children.filter(c => c.tagName === 'A');
    assert.deepEqual(links.map(l => [l.getAttribute('href'), l.textContent]),
      expectedGroups.map(([key, title]) => ['#portal-task-' + key, title]),
      `#${sectionId} task nav links mismatch`);
    for (const [key, title, controls] of expectedGroups) {
      const panel = env.document.getElementById('portal-task-' + key);
      assert.ok(panel, `missing task panel #portal-task-${key}`);
      assert.equal(panel.dataset.portalTask, key);
      assert.equal(panel.getAttribute('aria-label'), title);
      for (const controlId of controls) {
        const control = env.document.getElementById(controlId);
        assert.equal(control.closest('.op-card').parentElement, panel,
          `#${controlId} card is not in the ${key} task panel`);
      }
    }
  }

  // Opening the Services & Health page shows the first task group in
  // operations: Full check.
  nav.showTarget('#operations');
  assert.equal(env.document.getElementById('portal-task-system').hidden, false);
  assert.equal(env.document.getElementById('portal-task-network').hidden, true);
  assert.equal(env.document.getElementById('portal-task-playback').hidden, true);
  assert.equal(env.document.getElementById('portal-task-scrapers').hidden, true);
  nav.showTarget('#btn-run-benchmark');
  assert.equal(env.document.getElementById('portal-task-scrapers').hidden, false);
  assert.equal(env.document.getElementById('portal-task-system').hidden, true);
  nav.showTarget('#maintenance');
  assert.equal(env.document.getElementById('portal-task-readiness').hidden, false);
  assert.equal(env.document.getElementById('portal-task-backups').hidden, true);
  assert.equal(env.document.getElementById('portal-task-updates').hidden, true);
});

test('showTarget switches pages, panels, aliases and topbar state', () => {
  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const pages = pagesByName(env);
  const summary = env.document.getElementById('portal-status-summary');
  const topbarCurrent = () => env.nodes.topbarLinks
    .filter(l => l.getAttribute('aria-current') === 'page')
    .map(l => l.getAttribute('href'));

  // Initial state: Home, topbar points at it.
  assert.deepEqual(topbarCurrent(), ['#startup-readiness']);
  assert.ok(html.includes('id="open-stack-settings" href="#step-streaming-providers">Streaming accounts</a>'));
  assert.ok(html.includes('href="#manifest">Addon hub</a>'));
  assert.ok(nav.showTarget('#manifest'));
  assert.deepEqual(topbarCurrent(), ['#startup-readiness']);

  assert.equal(nav.showTarget('#telemetry'), true);
  assert.equal(pages['services-health'].hidden, false);
  assert.equal(pages.home.hidden, true);
  assert.equal(env.nodes.telemetry.hidden, false);
  assert.equal(env.nodes.operations.hidden, true);
  assert.equal(summary.hidden, false, 'status summary must show off the Home page');
  assert.deepEqual(topbarCurrent(), ['#integrations']);

  nav.showTarget('#operations');
  assert.equal(env.nodes.operations.hidden, false);
  assert.equal(env.nodes.telemetry.hidden, true);

  // The legacy 'health' alias resolves to the telemetry panel.
  nav.showTarget('#health');
  assert.equal(env.nodes.telemetry.hidden, false);
  assert.equal(env.nodes.operations.hidden, true);

  // The legacy 'setup' alias lands on Remote access (step 1's new home).
  nav.showTarget('#setup');
  assert.equal(pages['remote-access'].hidden, false);
  assert.deepEqual(topbarCurrent(), ['#step-admin-network']);

  nav.showTarget('#maintenance');
  assert.equal(pages.tools.hidden, false);
  assert.equal(env.nodes.maintenance.hidden, false);
  assert.equal(env.nodes.configTools.hidden, true);
  assert.deepEqual(topbarCurrent(), ['#maintenance']);
  nav.showTarget('#configuration-tools');
  assert.equal(env.nodes.configTools.hidden, false);
  assert.equal(env.nodes.maintenance.hidden, true);

  // An unknown hash leaves the page alone and reports failure.
  assert.equal(nav.showTarget('#no-such-section'), false);
  assert.equal(pages.tools.hidden, false);
  assert.equal(env.nodes.configTools.hidden, false);

  // A global target (outside any page) must not hide the current page.
  assert.equal(nav.showTarget('#portal-status-summary'), false);
  assert.equal(pages.tools.hidden, false);

  // '#' shows the Home page.
  assert.equal(nav.showTarget('#'), true);
  assert.equal(pages.home.hidden, false);

  // Navigating to People reveals the people page and dispatches portal:navigation.
  assert.equal(pages.people.hidden, true);
  nav.showTarget('#player-users');
  assert.equal(pages.people.hidden, false);
  assert.equal(env.nodes.playerUsers.tagName, 'SECTION');
});

test('showTarget focuses targets and the click/hashchange handlers navigate', () => {
  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const eventsBefore = env.document._events.length;

  // A section target gets tabindex -1 and focus.
  nav.showTarget('#telemetry', true);
  assert.equal(env.nodes.telemetry.getAttribute('tabindex'), '-1');
  assert.equal(env.nodes.telemetry.focused, true);
  // A button target is already focusable: no tabindex is added.
  nav.showTarget('#btn-test-reachability', true);
  const button = env.document.getElementById('btn-test-reachability');
  assert.equal(button.getAttribute('tabindex'), null);
  assert.equal(button.focused, true);

  // Anchor clicks navigate (capture-phase document handler).
  const streamingLink = env.nodes.topbarLinks[1];
  env.document._handlers.click({
    ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, button: 0,
    target: streamingLink,
  });
  assert.equal(env.document.getElementById('step-streaming-providers')
    .closest('[data-portal-page]').hidden, false);
  // Modifier clicks are ignored.
  env.document._handlers.click({
    ctrlKey: true, metaKey: false, shiftKey: false, altKey: false, button: 0,
    target: env.nodes.topbarLinks[0],
  });
  assert.equal(env.document.getElementById('step-streaming-providers')
    .closest('[data-portal-page]').hidden, false, 'ctrl-click must not navigate');

  // Hash changes navigate.
  env.window.location.hash = '#step-addon-catalogs';
  env.window._handlers.hashchange();
  assert.equal(env.document.getElementById('step-addon-catalogs')
    .closest('[data-portal-page]').hidden, false);

  assert.ok(env.document._events.length > eventsBefore, 'portal:navigation must be dispatched');
  assert.ok(env.document._events.every(e => e.type === 'portal:navigation'));
});

test('the status summary mirrors the startup banner', () => {
  const env = navigationEnv();
  createNavigation(env.document, env.window);
  const summary = env.document.getElementById('portal-status-summary');
  assert.ok(summary);
  assert.equal(summary.tagName, 'ASIDE');
  assert.equal(summary.getAttribute('aria-label'), 'Stack status');
  assert.equal(summary.querySelector('.portal-status-title').textContent, 'Checking your stack');
  assert.equal(summary.querySelector('.portal-status-message').textContent, 'Some services are still starting.');
  assert.equal(summary.dataset.state, 'attention', 'waiting banner must map to the attention state');
  assert.equal(env.window._observers.length, 1, 'one MutationObserver must watch the banner');
  assert.equal(env.window._observers[0].target, env.nodes.readiness);
  // Flipping the banner to ready updates the summary through the observer.
  env.nodes.readiness.classList.add('ready');
  env.window._observers[0].callback();
  assert.equal(summary.dataset.state, 'ready');
});

test('createNavigation returns null when already initialized or when main is missing', () => {
  const env = navigationEnv();
  assert.ok(createNavigation(env.document, env.window), 'first call must initialize');
  assert.equal(createNavigation(env.document, env.window), null, 'second call must be a no-op');
  const emptyDoc = new MockDocument();
  assert.equal(createNavigation(emptyDoc, new MockWindow()), null, 'no <main> means no navigation');
});

test('ops-terminal mobile statusline, task nav tokens, top-level activity-journal, and step-nav removal', () => {
  const css = fs.readFileSync('assets/app.css', 'utf8');
  assert.match(css, /@media\s*\(max-width:\s*600px\)\s*\{\s*\.ops-statusline\s*\{\s*display:\s*none;\s*\}\s*\}/);
  const taskNavLine = css.split('\n').find(l => l.includes('.portal-task-nav [aria-current="page"]')) || '';
  assert.ok(taskNavLine.includes('var(--accent-cyan-bg)'), '.portal-task-nav active must use --accent-cyan-bg');
  assert.ok(!taskNavLine.includes('#19374b') && !taskNavLine.includes('#8dd9ff'), 'legacy literal colors must be removed from .portal-task-nav');

  assert.match(html, /<section class="operations-section panel" id="activity-journal">/);
  const maintStart = html.indexOf('<section class="operations-section panel" id="maintenance">');
  const maintEnd = html.indexOf('</section>', maintStart);
  assert.ok(!html.slice(maintStart, maintEnd).includes('id="activity-journal"'), '#activity-journal must not be nested inside #maintenance');
  assert.ok(!html.includes('setup-step-nav'), 'stale .setup-step-nav links must be removed from index.html');
});

test('IA cleanup: sibling home sections, flattened Cloudflare panel, and removed details.more-options', () => {
  const readinessStart = html.indexOf('<section id="startup-readiness"');
  const readinessEnd = html.indexOf('</section>', readinessStart);
  const readinessBlock = html.slice(readinessStart, readinessEnd + 10);
  assert.ok(!readinessBlock.includes('id="ready-actions"'), '#ready-actions must not be nested inside #startup-readiness');
  assert.ok(!readinessBlock.includes('id="home-guide"'), '#home-guide must not be nested inside #startup-readiness');
  assert.match(html, /<section id="ready-actions" class="ready-banner-bar" hidden>/);
  assert.match(html, /<section id="home-guide" class="home-guide"/);

  const cfStart = html.indexOf('<div id="cloudflare-automation-panel"');
  const cfEnd = html.indexOf('<!-- External Reverse Proxy Snippet Panel -->', cfStart);
  const cfBlock = html.slice(cfStart, cfEnd);
  assert.ok(!cfBlock.includes('<details class="tool-group"'), 'Cloudflare panel must not have nested <details class="tool-group">');

  assert.ok(!html.includes('class="more-options"'), 'inert details.more-options wrapper must be removed');
  assert.ok(!html.slice(html.indexOf('<section class="operations-section panel" id="maintenance">'), html.indexOf('<section class="operations-section panel" id="configuration-tools">')).includes('id="player-prefs-card"'), 'Playback & Language Presets must move out of Tools');
  assert.ok(html.slice(html.indexOf('<div class="setup-step-card" id="step-addon-catalogs">'), html.indexOf('<div class="setup-save-footer">')).includes('id="player-prefs-card"'), 'Playback & Language Presets must live in Catalog & playback');
  assert.ok(html.indexOf('<section class="operations-section panel" id="stack-tuning-panel">') > html.indexOf('<section class="operations-section panel" id="activity-journal">'), '#stack-tuning-panel must live in Tools');
});
