const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

const html = fs.readFileSync('index.html', 'utf8');
const navJs = fs.readFileSync('assets/portal-navigation.js', 'utf8');
const css = fs.readFileSync('assets/app.css', 'utf8');
const { createNavigation } = require('../assets/portal-navigation.js');

// Guard tests for the page system (assets/portal-navigation.js). It had
// zero Node coverage: only the Playwright test exercised it, and Playwright
// cannot run in this VM. The fixture below is a hand-rolled DOM that mirrors
// the real index.html structure (verified by the id-presence assertions in
// each test); portal-navigation.js moves real nodes, so the mock has to
// support parent/child re-parenting, closest()/matches(), dataset and
// attribute sync, and the document/window event surface it uses.

// Baseline: the six pages and the sections each one owns, in definition
// order. If a section is dropped from a page (or from index.html) this list
// catches it. Verified against index.html and portal-navigation.js.
// Overview owns the Quick Settings *wrapper* (#quick-settings-group, the
// tool-group <details>); the #quick-settings section lives inside it, so
// the wrapper is what the page membership shows.
const EXPECTED_PAGES = [
  ['overview', 'Overview', ['startup-readiness', 'ready-actions', 'manifest', 'quick-settings-group', 'playback-test-card']],
  ['setup', 'Setup', ['setup']],
  ['users', 'Users', ['player-users']],
  ['services', 'Services', ['integrations']],
  ['diagnostics', 'Diagnostics', ['telemetry', 'operations']],
  ['tools', 'Tools', ['maintenance', 'configuration-tools']],
];

// Task navigation: which op-card controls belong to which task group, in
// definition order. Order matters: the first group is the one shown when a
// page is opened without a task hash, and the task nav links follow it.
// Each control lives in its own .op-card in index.html (verified with an
// HTML parse: 15 cards, no card holds two task controls).
const EXPECTED_TASK_GROUPS = {
  operations: [
    ['system', 'Full check', ['run-diagnostics', 'recommend-profile']],
    ['network', 'Network', ['btn-test-reachability']],
    ['playback', 'Playback & providers', ['run-smoke-test', 'validate-provider']],
    ['scrapers', 'Scrapers & speed', ['btn-probe-flaresolverr', 'btn-run-benchmark']],
  ],
  maintenance: [
    ['readiness', 'Readiness', ['readiness-output', 'refresh-search-status']],
    ['backups', 'Backups', ['btn-refresh-backups', 'btn-export-encrypted-bundle']],
    ['updates', 'Updates', ['show-update-plan']],
    ['storage', 'Storage', ['refresh-resources', 'clean-cache']],
    ['player', 'Player', ['btn-save-player-prefs']],
  ],
};

// The eight controls moved from Setup into Overview quick settings, with
// their target containers and element types.
const EXPECTED_QUICK_SETTINGS = [
  ['streaming-mode', 'quick-setting-streaming', 'INPUT', 'Choose streaming mode in Overview quick settings'],
  ['aiometadata-template', 'quick-setting-metadata-preset', 'SELECT', 'Choose and apply a catalog preset in Overview quick settings'],
  ['enable-torrentio', 'quick-control-torrentio', 'INPUT', 'Manage Torrentio in Overview quick settings'],
  ['enable-dmm', 'quick-control-dmm', 'INPUT', 'Manage Zilean in Overview quick settings'],
  ['zilean-pause-scraping', 'quick-control-zilean-pause', 'INPUT', 'Manage Zilean background imports in Overview quick settings'],
  ['enable-remuxdb', 'quick-control-remuxdb', 'INPUT', 'Manage RemuxDB in Overview quick settings'],
  ['jellyfin-enabled', 'quick-control-jellyfin', 'INPUT', 'Manage the Web Player bridge in Overview quick settings'],
  ['aio-precache-next-episode', 'quick-control-precache', 'INPUT', 'Manage episode pre-cache in Overview quick settings'],
];

// The Setup wizard: three steps in nav order. The stepper is the existing
// #setup-section-nav; Prev/Next are plain anchors to the step hashes.
const EXPECTED_SETUP_STEPS = [
  ['step-admin-network', 'Access & addresses'],
  ['step-streaming-providers', 'Streaming accounts'],
  ['step-addon-catalogs', 'Catalogs & extras'],
];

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
      if (!m || el.id !== m[1]) return false;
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

// Fixture mirroring the real index.html structure: main > topbar,
// startup-readiness (containing the service-checks checklist under the
// status block, ready-actions, manifest, and the collapsible Quick
// Settings wrapper holding quick-settings), playback-test-card,
// progress-panel, .workspace-grid (setup with its step details and
// quick-setting sources, integrations, advanced-tools holding telemetry,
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
    ['#manifest', 'Overview'], ['#setup', 'Setup'], ['#player-users', 'Users'],
    ['#integrations', 'Services'], ['#operations', 'Diagnostics'], ['#maintenance', 'Tools'],
  ]) {
    const link = el(document, 'a', '', 'topbar-nav-link');
    link.href = href;
    link.textContent = label;
    topbar.appendChild(link);
    topbarLinks.push(link);
  }

  const readiness = el(document, 'section', 'startup-readiness', 'startup-readiness waiting');
  main.appendChild(readiness);
  const title = el(document, 'h2', 'startup-title');
  title.textContent = 'Checking your stack';
  readiness.appendChild(title);
  const message = el(document, 'p', 'startup-message');
  message.textContent = 'Some services are still starting.';
  readiness.appendChild(message);
  // The hero's setup checklist card sits directly under the status block,
  // ahead of the addon hub (mirrors index.html).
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
  // Quick Settings is collapsible but open by default: a tool-group
  // <details> wraps the section (mirrors index.html).
  const quickSettingsGroup = el(document, 'details', 'quick-settings-group', 'tool-group');
  quickSettingsGroup.open = true;
  readiness.appendChild(quickSettingsGroup);
  const quickSettings = el(document, 'section', 'quick-settings', 'quick-settings-panel panel');
  quickSettingsGroup.appendChild(quickSettings);
  const quickTargets = {};
  for (const target of ['quick-setting-streaming', 'quick-setting-metadata-preset', 'quick-control-torrentio', 'quick-control-dmm', 'quick-control-zilean-pause', 'quick-control-remuxdb', 'quick-control-jellyfin', 'quick-control-precache']) {
    quickTargets[target] = el(document, 'div', target);
    quickSettings.appendChild(quickTargets[target]);
  }
  const playbackCard = el(document, 'div', 'playback-test-card', 'playback-test-card u-hidden');
  main.appendChild(playbackCard);
  const progress = el(document, 'section', 'progress-panel', 'progress-panel panel');
  progress.hidden = true;
  main.appendChild(progress);

  const grid = el(document, 'div', '', 'workspace-grid');
  main.appendChild(grid);
  const setup = el(document, 'section', 'setup', 'panel setup-panel');
  grid.appendChild(setup);
  // The wizard stepper is the existing #setup-section-nav (mirrors index.html).
  const setupNav = el(document, 'nav', '', 'setup-section-nav');
  setupNav.setAttribute('aria-label', 'Setup sections');
  for (const [id, title] of EXPECTED_SETUP_STEPS) {
    const link = el(document, 'a');
    link.href = '#' + id;
    link.textContent = title;
    setupNav.appendChild(link);
  }
  setup.appendChild(setupNav);
  function step(id) {
    const details = el(document, 'details', '', 'tool-group');
    details.open = true;
    const card = el(document, 'div', id, 'setup-step-card');
    details.appendChild(card);
    setup.appendChild(details);
    return card;
  }
  const step2 = step('step-streaming-providers');
  const step3 = step('step-addon-catalogs');
  const step1 = step('step-admin-network');
  // Wizard Prev/Next: plain anchors to the neighbouring step hashes, so
  // switching steps goes through showTarget and never submits the form.
  function stepNav(card, prev, next) {
    const nav = el(document, 'nav', '', 'setup-step-nav');
    nav.setAttribute('aria-label', 'Setup steps');
    if (prev) {
      const a = el(document, 'a', '', 'setup-step-prev');
      a.href = '#' + prev[0];
      a.textContent = '← Back: ' + prev[1];
      nav.appendChild(a);
    }
    if (next) {
      const a = el(document, 'a', '', 'setup-step-next');
      a.href = '#' + next[0];
      a.textContent = 'Next: ' + next[1] + ' →';
      nav.appendChild(a);
    }
    card.appendChild(nav);
    return nav;
  }
  stepNav(step1, null, EXPECTED_SETUP_STEPS[1]);
  stepNav(step2, EXPECTED_SETUP_STEPS[0], EXPECTED_SETUP_STEPS[2]);
  stepNav(step3, EXPECTED_SETUP_STEPS[1], null);
  const modeSection = el(document, 'div', '', 'streaming-mode-section');
  const modeInput = el(document, 'input', 'streaming-mode');
  modeInput.setAttribute('type', 'hidden');
  modeSection.appendChild(modeInput);
  step2.appendChild(modeSection);
  // Source profile picker + anime-sources quick toggle: siblings of the
  // moved mode section, so the quick-settings mover leaves them in step 2.
  const profileSection = el(document, 'div', '', 'source-profile-section');
  const profileSelect = el(document, 'select', 'source-profile');
  const profileAnime = el(document, 'input', 'profile-anime-sources');
  profileAnime.setAttribute('type', 'checkbox');
  profileSection.appendChild(profileSelect);
  profileSection.appendChild(profileAnime);
  step2.appendChild(profileSection);
  const templateBox = el(document, 'div', '', 'template-selector-box');
  const templateSelect = el(document, 'select', 'aiometadata-template');
  templateBox.appendChild(templateSelect);
  step3.appendChild(templateBox);
  const labels = {};
  for (const id of ['enable-torrentio', 'enable-dmm', 'zilean-pause-scraping', 'enable-remuxdb', 'aio-precache-next-episode', 'jellyfin-enabled']) {
    const label = el(document, 'label', '', 'optional-service');
    const input = el(document, 'input', id);
    input.setAttribute('type', 'checkbox');
    label.appendChild(input);
    step3.appendChild(label);
    labels[id] = label;
  }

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
  const operationsCards = {};
  for (const controlId of ['run-diagnostics', 'btn-test-reachability', 'run-smoke-test', 'validate-provider', 'btn-probe-flaresolverr', 'btn-run-benchmark', 'recommend-profile']) {
    const card = el(document, 'div', '', 'op-card');
    const control = el(document, 'button', controlId, 'light-button');
    card.appendChild(control);
    operationsGrid.appendChild(card);
    operationsCards[controlId] = card;
  }
  const maintenance = el(document, 'section', 'maintenance', 'operations-section panel');
  advancedTools.appendChild(maintenance);
  const maintenanceGrid = el(document, 'div', '', 'operations-grid');
  maintenance.appendChild(maintenanceGrid);
  const maintenanceCards = {};
  for (const [controlId, tag] of [
    ['readiness-output', 'div'], ['btn-refresh-backups', 'button'], ['show-update-plan', 'button'],
    ['refresh-resources', 'button'], ['btn-save-player-prefs', 'button'],
    ['btn-export-encrypted-bundle', 'button'], ['clean-cache', 'button'],
    ['refresh-search-status', 'button'],
  ]) {
    const card = el(document, 'div', '', 'op-card');
    const control = el(document, tag, controlId);
    card.appendChild(control);
    maintenanceGrid.appendChild(card);
    maintenanceCards[controlId] = card;
  }
  const configTools = el(document, 'section', 'configuration-tools', 'operations-section panel');
  advancedTools.appendChild(configTools);
  const playerUsers = el(document, 'details', 'player-users', 'player-users-panel');
  playerUsers.open = false;
  advancedTools.appendChild(playerUsers);

  return {
    document, window: win,
    nodes: {
      main, topbarLinks, readiness, title, message, checklist, readyActions, manifest,
      quickSettingsGroup, quickSettings, quickTargets, playbackCard, progress, grid, setup,
      setupNav, step1, step2, step3,
      modeSection, modeInput, profileSection, profileSelect, profileAnime,
      templateBox, templateSelect, labels,
      integrations, advancedTools, telemetry, operations, operationsGrid,
      operationsCards, maintenance, maintenanceGrid, maintenanceCards,
      configTools, playerUsers,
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

test('createNavigation builds six pages with the expected sections', () => {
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
  assert.equal(Object.keys(pages).length, 6, 'six pages expected');
  assert.equal(EXPECTED_PAGES.length, 6, 'baseline list drifted; update it deliberately, not silently');
  for (const [name, title, ids] of EXPECTED_PAGES) {
    const page = pages[name];
    assert.ok(page, `missing page ${name}`);
    assert.equal(page.getAttribute('aria-label'), title, `page ${name} aria-label mismatch`);
    const moved = page.children.filter(c => c.id).map(c => c.id);
    assert.deepEqual(moved, ids, `page ${name} membership mismatch`);
  }

  // Setup output stays outside all pages, before the host.
  const progress = env.nodes.progress;
  assert.equal(progress.parentElement, env.nodes.main, 'progress-panel must stay in <main>, outside the pages');
  assert.ok(env.nodes.main.children.indexOf(progress) < env.nodes.main.children.indexOf(host),
    'progress-panel must sit before the pages host');

  // The emptied shells are marked, and navigation is enabled.
  assert.ok(env.nodes.grid.classList.contains('portal-empty-shell'), '.workspace-grid must be marked empty');
  assert.ok(env.nodes.advancedTools.classList.contains('portal-empty-shell'), '#advanced-tools must be marked empty');
  assert.ok(env.document.documentElement.classList.contains('portal-navigation-enabled'));

  // Initial state: Overview visible, everything else hidden, status hidden.
  assert.equal(pages.overview.hidden, false, 'Overview must be visible on load');
  for (const name of ['setup', 'users', 'services', 'diagnostics', 'tools']) {
    assert.equal(pages[name].hidden, true, `${name} page must start hidden`);
  }
  const summary = env.document.getElementById('portal-status-summary');
  assert.ok(summary, 'status summary aside missing');
  assert.equal(summary.hidden, true, 'status summary must be hidden on the Overview page');
});

test('Overview hero is a status checklist card with Quick Settings open by default', () => {
  // Source structure in index.html: the hero keeps its status ids, the
  // service-checks checklist sits directly under the status block (ahead
  // of the addon hub), and Quick Settings is a collapsible tool-group
  // wrapper that starts open.
  for (const id of ['startup-title', 'startup-message', 'startup-status-pill', 'startup-status-label',
    'startup-checks', 'startup-checks-badge', 'quick-settings-group']) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected Overview id="${id}" in index.html`);
  }
  const order = (first, second) => {
    assert.ok(html.indexOf(first) !== -1 && html.indexOf(second) !== -1,
      `Missing ${first} or ${second} in index.html`);
    assert.ok(html.indexOf(first) < html.indexOf(second), `Expected ${first} before ${second} in index.html`);
  };
  order('id="startup-readiness"', 'class="startup-checklist"');
  order('class="startup-checklist"', 'id="stack-next-actions"');
  order('class="startup-checklist"', 'id="manifest"');
  order('id="manifest"', 'id="quick-settings-group"');
  order('id="quick-settings-group"', 'id="quick-settings"');
  order('id="quick-settings"', 'id="playback-test-card"');
  // The wrapper starts open: dropping `open` must fail this test.
  assert.ok(html.includes('<details class="tool-group" id="quick-settings-group" open>'),
    'Quick Settings wrapper must be a tool-group <details> that starts open');
  // The addon hub stays prominent and outside the collapsible: the
  // manifest cards and both playback paths come before the wrapper.
  for (const id of ['hub-card-aiostreams', 'hub-card-aiometadata', 'hub-card-mediaserver',
    'copy-manifest', 'hub-open-web-player', 'aiostreams-player-action']) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected addon-hub id="${id}" in index.html`);
    assert.ok(html.indexOf(`id="${id}"`) < html.indexOf('id="quick-settings-group"'),
      `#${id} must sit ahead of the collapsible Quick Settings`);
  }

  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const pages = pagesByName(env);

  // The Overview page owns the wrapper (not the bare section), and the
  // section lives inside it, open by default.
  const moved = pages.overview.children.filter(c => c.id).map(c => c.id);
  assert.deepEqual(moved, ['startup-readiness', 'ready-actions', 'manifest', 'quick-settings-group', 'playback-test-card'],
    'Overview page membership mismatch');
  assert.equal(env.nodes.quickSettingsGroup.open, true, 'Quick Settings must start open');
  assert.equal(env.nodes.quickSettings.parentElement, env.nodes.quickSettingsGroup,
    '#quick-settings must live inside its tool-group wrapper');
  assert.equal(env.nodes.quickSettingsGroup.parentElement, pages.overview,
    'the Quick Settings wrapper must live on the Overview page');
  // The checklist stays in the hero, directly under the status block: after
  // navigation the hero keeps only title, message and checklist.
  assert.deepEqual(env.nodes.readiness.children.map(c => c.id || c.className),
    ['startup-title', 'startup-message', 'startup-checklist'],
    'hero must keep title, message and checklist');
  assert.equal(env.nodes.checklist.parentElement, env.nodes.readiness,
    'the service-checks checklist must stay inside the hero');

  // Navigation re-opens a collapsed Quick Settings (showTarget opens
  // ancestor <details>), so shortcuts into it never land on a closed panel.
  env.nodes.quickSettingsGroup.open = false;
  assert.equal(nav.showTarget('#quick-settings'), true);
  assert.equal(env.nodes.quickSettingsGroup.open, true, 'showTarget must reopen a collapsed Quick Settings');
  env.nodes.quickSettingsGroup.open = false;
  assert.equal(nav.showTarget('#quick-control-torrentio'), true);
  assert.equal(env.nodes.quickSettingsGroup.open, true, 'navigating to a quick-setting control must reopen the panel');
});

test('grouped pages get subnav panels with the right labels', () => {
  const env = navigationEnv();
  createNavigation(env.document, env.window);
  const pages = pagesByName(env);
  const groups = {
    diagnostics: { title: 'Diagnostics', description: 'Check service health or investigate a playback and connection problem.', links: [['#telemetry', 'Health'], ['#operations', 'Troubleshooting']] },
    tools: { title: 'Tools', description: 'Maintain your stack, manage updates and protect your configuration.', links: [['#maintenance', 'Maintenance'], ['#configuration-tools', 'Import & export']] },
    users: { title: 'Users', description: 'Share your player with separate profiles and watch history.', links: [['#player-users', 'Player users']] },
  };
  for (const [name, expected] of Object.entries(groups)) {
    const page = pages[name];
    const header = page.querySelector('.portal-page-header');
    assert.ok(header, `${name} page is missing its header`);
    assert.equal(header.querySelector('h1').textContent, expected.title);
    assert.equal(header.querySelector('p').textContent, expected.description);
    const subnav = page.querySelector('.portal-page-subnav');
    assert.ok(subnav, `${name} page is missing its subnav`);
    assert.equal(subnav.getAttribute('aria-label'), `${expected.title} sections`);
    const links = subnav.children.filter(c => c.tagName === 'A');
    assert.deepEqual(links.map(l => [l.getAttribute('href'), l.textContent]), expected.links,
      `${name} subnav links mismatch`);
  }
  for (const id of ['telemetry', 'operations', 'maintenance', 'configuration-tools', 'player-users']) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected section id="${id}" in index.html`);
    const group = env.document.getElementById(id);
    assert.ok(group.classList.contains('portal-page-group'), `#${id} must be marked as a page group`);
    assert.equal(group.dataset.pagePanel, id, `#${id} must carry its own panel id`);
  }
});

test('navigation labels agree across topbar, mobile nav and keyboard shortcuts', () => {
  // One canonical label per page (the page titles): the topbar already uses
  // them, and the mobile nav and keyboard cheat-sheet must say the same
  // thing for the same destination. Hrefs are untouched — only the display
  // wording is unified. #telemetry is a panel, not a page, so it keeps the
  // Diagnostics subnav label 'Health' everywhere it appears.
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
  for (const [href, label] of [['#manifest', 'Overview'], ['#setup', 'Setup'], ['#player-users', 'Users'],
    ['#integrations', 'Services'], ['#operations', 'Diagnostics'], ['#maintenance', 'Tools']]) {
    anchor(topbar, href, label);
  }
  // The mobile nav links to all six pages plus Health; its labels must
  // match. The row scrolls horizontally on narrow phones (see app.css),
  // so the full set fits without overflowing the page.
  for (const [href, label] of [['#manifest', 'Overview'], ['#setup', 'Setup'], ['#player-users', 'Users'],
    ['#integrations', 'Services'], ['#telemetry', 'Health'], ['#operations', 'Diagnostics'],
    ['#maintenance', 'Tools']]) {
    anchor(mobile, href, label);
  }
  // Keyboard cheat-sheet: one "Jump to <label> (#hash)" row per key.
  for (const [href, label] of [['#manifest', 'Overview'], ['#setup', 'Setup'], ['#integrations', 'Services'],
    ['#telemetry', 'Health'], ['#operations', 'Diagnostics'], ['#maintenance', 'Tools']]) {
    assert.ok(shortcuts.includes(`Jump to ${label} (${href})`),
      `shortcuts must say "Jump to ${label} (${href})"`);
  }
  // The old divergent wordings are gone from all three navs (checked in
  // their HTML-escaped form where they contain &), and the Playwright-relied
  // "Full Setup" link text is untouched.
  for (const old of ['Addons', 'Addon Hub', 'Stack Settings', 'Services &amp; Shares',
    'Health &amp; Telemetry', 'Diagnostics &amp; Benchmarks', 'Maintenance &amp; Backups']) {
    assert.ok(!topbar.includes(old) && !mobile.includes(old) && !shortcuts.includes(old),
      `"${old}" must not appear in any nav label`);
  }
  assert.ok(html.includes('>Full Setup</a>'), '"Full Setup" link text must stay');
});

test('mobile nav scrolls horizontally so all seven links fit a narrow phone', () => {
  // Seven links (~440px) do not fit a 390px phone, and the Playwright
  // test forbids horizontal overflow of the page — so only the nav row
  // scrolls. The nav is position: fixed, so it never adds to the
  // document's scrollWidth.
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

  // The Updates card is sourced in #maintenance: it starts there (the
  // fixture mirrors index.html), so no runtime re-parenting moves it.
  const updatesCard = env.nodes.maintenanceCards['show-update-plan'];
  assert.ok(updatesCard, 'Updates card must be modeled in the maintenance grid');
  assert.equal(updatesCard.closest('#maintenance')?.id, 'maintenance', 'Updates card must live in #maintenance');
  assert.equal(updatesCard.closest('#operations'), null, 'Updates card must never be in #operations');
  assert.equal(updatesCard.closest('.portal-task-panel')?.id, 'portal-task-updates',
    'Updates card must land in the Updates task panel');
  assert.ok(html.indexOf('id="maintenance"') < html.indexOf('id="show-update-plan"')
    && html.indexOf('id="show-update-plan"') < html.indexOf('id="operations"'),
    'Updates card HTML must sit inside #maintenance in index.html, before #operations');
  assert.ok(!navJs.includes("getElementById('show-update-plan')"),
    'portal-navigation.js must not re-parent the Updates card at runtime');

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

  // Opening a page shows its first task group: Full check first in
  // operations, Readiness first in maintenance.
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

test('the eight quick-setting controls move into Overview', () => {
  for (const [controlId, targetId] of EXPECTED_QUICK_SETTINGS) {
    assert.ok(html.includes(`id="${controlId}"`), `Missing expected control id="${controlId}" in index.html`);
    assert.ok(html.includes(`id="${targetId}"`), `Missing expected quick-setting target id="${targetId}" in index.html`);
  }
  const env = navigationEnv();
  createNavigation(env.document, env.window);
  assert.equal(EXPECTED_QUICK_SETTINGS.length, 8, 'baseline list drifted; update it deliberately, not silently');

  for (const [controlId, targetId, tag, title] of EXPECTED_QUICK_SETTINGS) {
    const control = env.document.getElementById(controlId);
    assert.equal(control.tagName, tag, `#${controlId} must be a ${tag}`);
    const target = env.document.getElementById(targetId);
    assert.ok(target.contains(control), `#${controlId} was not moved into #${targetId}`);
    // Moved controls keep working with the setup form.
    assert.equal(control.getAttribute('form'), 'setup-form', `#${controlId} must keep form="setup-form"`);
    // The wrapper it came from is marked, and a shortcut link replaces it
    // at the original location.
    const source = control.closest('label') || control.closest('.streaming-mode-section') || control.closest('.template-selector-box');
    assert.ok(source, `#${controlId} has no source wrapper`);
    assert.ok(source.classList.contains('quick-setting-source-control'), `#${controlId} source must be marked`);
    assert.equal(source.parentElement, target, `#${controlId} source must have moved into #${targetId}`);
    const shortcut = env.document.querySelectorAll('.quick-setting-location')
      .find(l => l.textContent === title + ' ↗');
    assert.ok(shortcut, `missing shortcut link for ${title}`);
    assert.equal(shortcut.getAttribute('href'), '#quick-settings');
  }
  assert.equal(env.document.querySelectorAll('.quick-setting-location').length, 8,
    'exactly eight shortcut links expected');

  // The source-profile picker and its anime-sources toggle stay in Setup
  // step 2: they sit outside the moved mode section, so the mover must not
  // take them to Overview with it.
  for (const id of ['source-profile', 'profile-anime-sources']) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected control id="${id}" in index.html`);
    assert.ok(html.indexOf('id="step-streaming-providers"') < html.indexOf(`id="${id}"`)
      && html.indexOf(`id="${id}"`) < html.indexOf('id="step-addon-catalogs"'),
      `#${id} must live in Setup step 2 in index.html`);
    const control = env.document.getElementById(id);
    assert.equal(control.closest('.streaming-mode-section'), null,
      `#${id} must not sit inside the moved mode section`);
    assert.ok(env.nodes.step2.contains(control), `#${id} must stay in step 2 after the moves`);
    assert.equal(env.document.getElementById('quick-setting-streaming').contains(control), false,
      `#${id} must not move into Overview quick settings`);
  }
});

test('showTarget switches pages, panels and topbar state', () => {
  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const pages = pagesByName(env);
  const summary = env.document.getElementById('portal-status-summary');
  const topbarCurrent = () => env.nodes.topbarLinks
    .filter(l => l.getAttribute('aria-current') === 'page')
    .map(l => l.getAttribute('href'));

  // Initial state: Overview, topbar points at it.
  assert.deepEqual(topbarCurrent(), ['#manifest']);

  assert.equal(nav.showTarget('#telemetry'), true);
  assert.equal(pages.diagnostics.hidden, false);
  assert.equal(pages.overview.hidden, true);
  assert.equal(env.nodes.telemetry.hidden, false);
  assert.equal(env.nodes.operations.hidden, true);
  assert.equal(summary.hidden, false, 'status summary must show off the Overview page');
  assert.deepEqual(topbarCurrent(), ['#operations']);

  nav.showTarget('#operations');
  assert.equal(env.nodes.operations.hidden, false);
  assert.equal(env.nodes.telemetry.hidden, true);

  // The 'health' alias resolves to telemetry.
  nav.showTarget('#health');
  assert.equal(env.nodes.telemetry.hidden, false);
  assert.equal(env.nodes.operations.hidden, true);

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

  // '#' shows the Overview page.
  assert.equal(nav.showTarget('#'), true);
  assert.equal(pages.overview.hidden, false);

  // Navigating to Users opens the player-users <details> (it starts
  // closed: the grouped code must not force it open at build, or
  // player-users.js would fetch its data on every portal load).
  assert.equal(env.nodes.playerUsers.open, false);
  nav.showTarget('#player-users');
  assert.equal(pages.users.hidden, false);
  assert.equal(env.nodes.playerUsers.open, true);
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
  const maintenanceLink = env.nodes.topbarLinks[5];
  env.document._handlers.click({
    ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, button: 0,
    target: maintenanceLink,
  });
  assert.equal(env.document.getElementById('maintenance').hidden, false);
  // Modifier clicks are ignored.
  env.document._handlers.click({
    ctrlKey: true, metaKey: false, shiftKey: false, altKey: false, button: 0,
    target: env.nodes.topbarLinks[0],
  });
  assert.equal(env.document.getElementById('maintenance').hidden, false, 'ctrl-click must not navigate');

  // Hash changes navigate.
  env.window.location.hash = '#setup';
  env.window._handlers.hashchange();
  assert.equal(env.document.getElementById('setup').hidden, false);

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

test('Setup wizard shows one step at a time, switched by showTarget', () => {
  // Source structure in index.html: the three step cards stay inside
  // #setup-form, each in its own tool-group <details> wrapper; the stepper
  // is the existing #setup-section-nav (verbatim), and each card ends with
  // Prev/Next anchors to the neighbouring step hashes — never a submit.
  assert.ok(html.includes('<form id="setup-form">'), '#setup-form missing');
  for (const [id] of EXPECTED_SETUP_STEPS) {
    assert.ok(html.includes(`id="${id}"`), `Missing setup step id="${id}" in index.html`);
    assert.ok(html.indexOf('<form id="setup-form">') < html.indexOf(`id="${id}"`),
      `#${id} must sit inside #setup-form`);
  }
  assert.ok(html.indexOf('id="step-addon-catalogs"') < html.indexOf('id="setup-button"')
    && html.indexOf('id="setup-button"') < html.indexOf('</form>'),
    'the submit button must stay in the form footer after all three steps');
  assert.ok(html.includes('<details class="tool-group" open><summary>Step 1 · Access &amp; addresses</summary>'),
    'step 1 wrapper must be a tool-group <details> that starts open');
  assert.ok(html.includes('<details class="tool-group" open><summary>Step 2 · Streaming accounts</summary>'),
    'step 2 wrapper must be a tool-group <details> that starts open');
  assert.ok(html.includes('<details class="tool-group" open><summary>Step 3 · Catalogs &amp; extras</summary>'),
    'step 3 wrapper must be a tool-group <details> that starts open');
  // The stepper itself is unchanged: same nav, same links, same order.
  assert.ok(html.includes('<nav class="setup-section-nav" aria-label="Setup sections">'),
    'setup-section-nav must keep its class and label');
  for (const [id] of EXPECTED_SETUP_STEPS) {
    assert.ok(html.includes(`href="#${id}"`), `setup-section-nav must still link to #${id}`);
  }
  // (The same hrefs also appear elsewhere — e.g. an Overview shortcut links
  // to #step-streaming-providers — so order is checked inside the nav.)
  const navStart = html.indexOf('<nav class="setup-section-nav"');
  const setupNavHtml = html.slice(navStart, html.indexOf('</nav>', navStart));
  assert.ok(setupNavHtml.indexOf('href="#step-admin-network"') < setupNavHtml.indexOf('href="#step-streaming-providers"')
    && setupNavHtml.indexOf('href="#step-streaming-providers"') < setupNavHtml.indexOf('href="#step-addon-catalogs"'),
    'setup-section-nav links must stay in step order');
  // Prev/Next are anchors to step hashes, not buttons: they cannot submit.
  // (The file spells & as &amp;; the fixture models the same links as text.)
  for (const [href, text] of [
    ['#step-streaming-providers', 'Next: Streaming accounts →'],
    ['#step-admin-network', '← Back: Access &amp; addresses'],
    ['#step-addon-catalogs', 'Next: Catalogs &amp; extras →'],
    ['#step-streaming-providers', '← Back: Streaming accounts'],
  ]) {
    const kind = text.startsWith('Next') ? 'next' : 'prev';
    assert.ok(html.includes(`<a class="setup-step-${kind}" href="${href}">${text}</a>`),
      `missing Prev/Next link "${text}"`);
  }
  assert.equal(html.split('class="setup-step-nav"').length - 1, 3,
    'exactly three step navs expected, one per step card');
  // The wizard hides step wrappers with the hidden attribute: the CSS must
  // force display:none for them (the codebase lists every JS-hidden element
  // explicitly instead of relying on the UA stylesheet).
  assert.ok(css.includes('#setup-form > .tool-group[hidden]'),
    'app.css must hide wizard-hidden step wrappers');

  const env = navigationEnv();
  const nav = createNavigation(env.document, env.window);
  const pages = pagesByName(env);
  const wrapper = (card) => card.parentElement;
  const visible = () => EXPECTED_SETUP_STEPS
    .filter(([id]) => !wrapper(env.document.getElementById(id)).hidden)
    .map(([id]) => id);
  const current = () => env.nodes.setupNav.children
    .filter(c => c.tagName === 'A' && c.getAttribute('aria-current') === 'step')
    .map(c => c.getAttribute('href'));

  // Landing on Setup shows all steps: the page still opens as the full
  // form until a step is chosen.
  assert.deepEqual(visible(), EXPECTED_SETUP_STEPS.map(([id]) => id),
    'all steps must start visible');
  assert.deepEqual(current(), [], 'no step is current on landing');

  // showTarget on a step shows only that step and marks it in the stepper.
  // These hidden assertions are the negative control: without the wizard
  // block in showTarget every wrapper stays visible and they fail.
  nav.showTarget('#step-streaming-providers');
  assert.equal(pages.setup.hidden, false, 'Setup page must show');
  assert.deepEqual(visible(), ['step-streaming-providers']);
  assert.deepEqual(current(), ['#step-streaming-providers']);
  nav.showTarget('#step-addon-catalogs');
  assert.deepEqual(visible(), ['step-addon-catalogs']);
  assert.deepEqual(current(), ['#step-addon-catalogs']);

  // A deep link inside a step shows that step (the Cloudflare token, the
  // remote-access guide and the like all live in step 1).
  const probe = env.document.createElement('input');
  probe.id = 'wizard-probe';
  probe.value = 'kept';
  env.nodes.step1.appendChild(probe);
  nav.showTarget('#wizard-probe');
  assert.deepEqual(visible(), ['step-admin-network']);
  assert.deepEqual(current(), ['#step-admin-network']);

  // Switching steps never moves nodes or loses input: the probe keeps its
  // value and its parent across a round trip.
  nav.showTarget('#step-streaming-providers');
  nav.showTarget('#step-admin-network');
  assert.equal(probe.value, 'kept', 'step input must survive step switches');
  assert.equal(probe.parentElement, env.nodes.step1, 'step input must not be re-parented');

  // Prev/Next switch through the normal anchor-click path and never submit.
  const click = (target) => env.document._handlers.click({
    ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, button: 0, target,
  });
  const stepNavLinks = (card) => card.querySelector('.setup-step-nav').children
    .filter(c => c.tagName === 'A');
  const next2 = stepNavLinks(env.nodes.step2).find(a => a.classList.contains('setup-step-next'));
  assert.equal(next2.tagName, 'A', 'Next must be an anchor, not a button');
  assert.equal(next2.getAttribute('type'), null, 'Next must carry no type that could submit');
  click(next2);
  assert.deepEqual(visible(), ['step-addon-catalogs']);
  const prev3 = stepNavLinks(env.nodes.step3).find(a => a.classList.contains('setup-step-prev'));
  click(prev3);
  assert.deepEqual(visible(), ['step-streaming-providers']);

  // Back to Setup itself re-opens the full form.
  nav.showTarget('#setup');
  assert.deepEqual(visible(), EXPECTED_SETUP_STEPS.map(([id]) => id));
  assert.deepEqual(current(), [], 'no step is current on the full form');
});
