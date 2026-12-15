'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('index.html', 'utf8');
const css = fs.readFileSync('assets/app.css', 'utf8');
const appJs = fs.readFileSync('assets/app.js', 'utf8');

function makeNode(id, initial = {}) {
  const classes = new Set(initial.classes || []);
  const attrs = new Map(Object.entries(initial.attrs || {}));
  const options = (initial.options || []).map(v => ({ value: v, textContent: v }));
  const node = {
    id,
    value: initial.value ?? '',
    checked: Boolean(initial.checked),
    disabled: false,
    textContent: initial.textContent ?? '',
    placeholder: '',
    dataset: { ...(initial.dataset || {}) },
    options,
    handlers: {},
    classList: {
      toggle(cls, force) {
        if (force === undefined) {
          if (classes.has(cls)) { classes.delete(cls); return false; }
          classes.add(cls); return true;
        }
        if (force) classes.add(cls);
        else classes.delete(cls);
        return Boolean(force);
      },
      contains(cls) { return classes.has(cls); },
    },
    setAttribute(name, val) { attrs.set(name, String(val)); },
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    appendChild(child) {
      if (child && typeof child.value === 'string') options.push(child);
      return child;
    },
    addEventListener(type, fn) { this.handlers[type] = fn; },
  };
  return node;
}

function createHarness(envResponse = {}, apiImpl = null) {
  const nodes = new Map();
  const memDefaults = [
    ['zilean-mem-limit', '3072m', ['512m', '1024m', '1536m', '2048m', '3072m', '4096m', '6144m', '8192m']],
    ['flaresolverr-mem-limit', '2048m', ['512m', '768m', '1024m', '1536m', '2048m', '3072m', '4096m']],
    ['aiometadata-mem-limit', '512m', ['256m', '384m', '512m', '768m', '1024m', '1536m', '2048m']],
    ['aiostreams-mem-limit', '1024m', ['384m', '512m', '768m', '1024m', '1536m', '2048m', '3072m', '4096m']],
    ['postgres-mem-limit', '1024m', ['256m', '512m', '768m', '1024m', '1536m', '2048m', '3072m', '4096m']],
    ['pictorium-mem-limit', '512m', ['256m', '384m', '512m', '768m', '1024m', '1536m', '2048m']],
  ];
  for (const [id, value, options] of memDefaults) {
    nodes.set(id, makeNode(id, { value, options }));
  }
  const presetBtns = ['auto', '4gb', '8gb', '16gb'].map(preset => {
    const btn = makeNode(`preset-${preset}`, { dataset: { memPreset: preset } });
    nodes.set(btn.id, btn);
    return btn;
  });
  for (const id of [
    'enable-anime-sources', 'enable-usenet', 'usenet-tls',
    'usenet-host', 'usenet-port', 'usenet-user', 'usenet-connections',
    'nzb-indexer-url', 'base-url', 'aiometadata-template',
  ]) {
    nodes.set(id, makeNode(id));
  }
  nodes.set('save-mem-limits', makeNode('save-mem-limits', { textContent: 'Save memory limits' }));
  nodes.set('mem-limits-status', makeNode('mem-limits-status'));
  nodes.set('resources-status-pill', makeNode('resources-status-pill', { textContent: 'Idle', dataset: { state: 'idle' } }));

  const document = {
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, makeNode(id));
      return nodes.get(id);
    },
    querySelectorAll(selector) {
      if (selector === '.mem-preset-btn[data-mem-preset]') return presetBtns;
      return [];
    },
    createElement(tag) {
      return { tagName: String(tag).toUpperCase(), value: '', textContent: '' };
    },
  };

  const calls = [];
  const notices = [];
  const pills = [];
  const ctx = vm.createContext({
    URL,
    location: { protocol: 'http:', hostname: 'localhost', origin: 'http://localhost:8080' },
    document,
    cachedEnv: {},
    savedKeys: new Set(),
    fields: [],
    detectedServer: { origin: 'http://localhost:8080' },
    renderFields() {},
    updateQuickSettingsCard() {},
    renderQuickSettingsState() {},
    deriveAiometaHost() { return ''; },
    setFormDirty() {},
    setBusy(btn, busy, label) {
      if (!btn) return;
      btn.disabled = Boolean(busy);
      if (busy && label) {
        btn._origText = btn.textContent;
        btn.textContent = label;
      } else if (!busy && btn._origText) {
        btn.textContent = btn._origText;
      }
    },
    setPill(id, text, state) {
      pills.push({ id, text, state });
      const el = nodes.get(id);
      if (el) {
        el.textContent = text;
        if (el.dataset) el.dataset.state = state;
      }
    },
    notify(msg, isError) { notices.push({ msg, isError: Boolean(isError) }); },
    api: apiImpl || (async (path, opts) => {
      calls.push({ path, payload: opts?.body ? JSON.parse(opts.body) : null });
      if (path === '/api/env') return envResponse;
      return { success: true };
    }),
  });

  const stateSlice = appJs.slice(
    appJs.indexOf('let settingsEditRevision ='),
    appJs.indexOf('async function loadSettings(')
  );
  const animeDisplay = appJs.match(/function animeSourcesDisplayOn\(template, flag\) \{[\s\S]*?\n\}/)[0];
  const loadFn = appJs.match(/async function loadSettings\(options\) \{[\s\S]*?\n\}/)[0];
  const memFnStart = appJs.indexOf('async function saveMemLimits()');
  const memFnSlice = appJs.slice(memFnStart);
  vm.runInContext(`${stateSlice}\n${animeDisplay}\n${loadFn}\n${memFnSlice}`, ctx);

  return { ctx, nodes, presetBtns, calls, notices, pills };
}

test('index.html exposes Per-Service Memory Limits controls and preserves Home IDs', () => {
  for (const id of [
    'card-resource-use', 'mem-limits-section',
    'zilean-mem-limit', 'flaresolverr-mem-limit', 'aiometadata-mem-limit',
    'aiostreams-mem-limit', 'postgres-mem-limit', 'pictorium-mem-limit',
    'prowlarr-mem-limit', 'bttrsubs-mem-limit', 'anime-meta-mem-limit',
    'lumiere-mem-limit', 'redis-mem-limit',
    'save-mem-limits', 'mem-limits-status',
    'startup-readiness', 'ready-actions', 'home-guide', 'quick-settings-group',
  ]) {
    assert.ok(html.includes(`id="${id}"`), `index.html missing #${id}`);
  }
  for (const preset of ['auto', '4gb', '8gb', '16gb']) {
    assert.ok(html.includes(`data-mem-preset="${preset}"`), `index.html missing preset ${preset}`);
  }
});

test('BUNDLE_IMPORT_ALLOWED_KEYS includes all 11 *_MEM_LIMIT keys', () => {
  const start = appJs.indexOf('const BUNDLE_IMPORT_ALLOWED_KEYS = new Set([');
  const end = appJs.indexOf(']);', start) + 3;
  const ctx = vm.createContext({ Set });
  vm.runInContext(
    appJs.slice(start, end).replace('const BUNDLE_IMPORT_ALLOWED_KEYS', 'globalThis.BUNDLE_IMPORT_ALLOWED_KEYS'),
    ctx
  );
  for (const key of [
    'ZILEAN_MEM_LIMIT', 'FLARESOLVERR_MEM_LIMIT', 'AIOMETADATA_MEM_LIMIT',
    'AIOSTREAMS_MEM_LIMIT', 'POSTGRES_MEM_LIMIT', 'PICTORIUM_MEM_LIMIT',
    'PROWLARR_MEM_LIMIT', 'BTTRSUBS_MEM_LIMIT', 'ANIME_META_MEM_LIMIT',
    'LUMIERE_MEM_LIMIT', 'REDIS_MEM_LIMIT',
  ]) {
    assert.ok(ctx.BUNDLE_IMPORT_ALLOWED_KEYS.has(key), `BUNDLE_IMPORT_ALLOWED_KEYS missing ${key}`);
  }
});

test('applyMemLimitPreset sets bounded values and updates active preset button state', () => {
  const { ctx, nodes, presetBtns } = createHarness();

  for (const presetName of ['4gb', '8gb', '16gb', 'auto']) {
    const applied = ctx.applyMemLimitPreset(presetName);
    assert.ok(applied, `Expected preset ${presetName} to return values`);
    for (const [key, val] of Object.entries(applied)) {
      assert.match(val, /^\d+[mgMG]$/, `${presetName} ${key} should match ^\\d+[mgMG]$`);
    }
    const matchingBtn = presetBtns.find(b => b.dataset.memPreset === presetName);
    assert.equal(matchingBtn.classList.contains('is-active'), true);
    assert.equal(matchingBtn.getAttribute('aria-pressed'), 'true');
  }

  // Click handler for 4gb preset updates all 6 selects
  const btn4gb = presetBtns.find(b => b.dataset.memPreset === '4gb');
  btn4gb.handlers.click();
  assert.equal(nodes.get('zilean-mem-limit').value, '1024m');
  assert.equal(nodes.get('flaresolverr-mem-limit').value, '768m');
  assert.equal(nodes.get('aiometadata-mem-limit').value, '256m');
  assert.equal(nodes.get('aiostreams-mem-limit').value, '512m');
  assert.equal(nodes.get('postgres-mem-limit').value, '512m');
  assert.equal(nodes.get('pictorium-mem-limit').value, '256m');
  assert.match(nodes.get('mem-limits-status').textContent, /4GB preset/i);
});

test('loadSettings restores custom memory limits and saveMemLimits posts and handles errors', async () => {
  const { ctx, nodes, calls, notices } = createHarness({
    ZILEAN_MEM_LIMIT: '2500m',
    FLARESOLVERR_MEM_LIMIT: '1536m',
    AIOMETADATA_MEM_LIMIT: '768m',
    AIOSTREAMS_MEM_LIMIT: '1536m',
    POSTGRES_MEM_LIMIT: '1536m',
    PICTORIUM_MEM_LIMIT: '768m',
    PROWLARR_MEM_LIMIT: '512m',
    BTTRSUBS_MEM_LIMIT: '384m',
    ANIME_META_MEM_LIMIT: '384m',
    LUMIERE_MEM_LIMIT: '768m',
    REDIS_MEM_LIMIT: '384m',
  });

  await ctx.loadSettings();
  assert.equal(nodes.get('zilean-mem-limit').value, '2500m');
  assert.ok(
    nodes.get('zilean-mem-limit').options.some(o => o.value === '2500m'),
    'custom env value should be appended to select options'
  );

  const ok = await ctx.saveMemLimits();
  assert.equal(ok, true);
  const saveCall = calls.find(c => c.path === '/api/save-env');
  assert.deepEqual(saveCall.payload, {
    ZILEAN_MEM_LIMIT: '2500m',
    FLARESOLVERR_MEM_LIMIT: '1536m',
    AIOMETADATA_MEM_LIMIT: '768m',
    AIOSTREAMS_MEM_LIMIT: '1536m',
    POSTGRES_MEM_LIMIT: '1536m',
    PICTORIUM_MEM_LIMIT: '768m',
    PROWLARR_MEM_LIMIT: '512m',
    BTTRSUBS_MEM_LIMIT: '384m',
    ANIME_META_MEM_LIMIT: '384m',
    LUMIERE_MEM_LIMIT: '768m',
    REDIS_MEM_LIMIT: '384m',
  });
  assert.equal(nodes.get('save-mem-limits').disabled, false);
  assert.equal(notices.at(-1).isError, false);

  // Error path releases busy state and reports error
  const failHarness = createHarness({}, async () => ({ success: false, error: 'disk full' }));
  const failed = await failHarness.ctx.saveMemLimits();
  assert.equal(failed, false);
  assert.equal(failHarness.nodes.get('save-mem-limits').disabled, false);
  assert.equal(failHarness.notices.at(-1).isError, true);
  assert.match(failHarness.nodes.get('mem-limits-status').textContent, /disk full/);
});

test('dead CSS selectors are pruned and shared env-field helpers deduplicate app.js', () => {
  for (const deadSelector of ['.more-options', '.setup-step-badge', '.brand-icon', '.sync-dot', '.copy-button']) {
    assert.ok(!css.includes(deadSelector), `Dead CSS selector ${deadSelector} should be pruned`);
  }
  assert.ok(css.includes('.mem-limits-grid'), 'app.css should style .mem-limits-grid');
  assert.ok(css.includes('[data-portal-page="home"] #startup-readiness'), 'app.css should align Home cards');

  assert.ok(appJs.includes('const STACK_TUNING_FIELD_DEFS ='), 'app.js should define STACK_TUNING_FIELD_DEFS');
  assert.ok(appJs.includes('collectEnvFieldDefs(STACK_TUNING_FIELD_DEFS)'), 'getStackTuningPayload should reuse collectEnvFieldDefs');
  assert.ok(appJs.includes('areEnvFieldDefsDirty(STACK_TUNING_FIELD_DEFS, env)'), 'hasUnsavedStackTuning should reuse areEnvFieldDefsDirty');
});
