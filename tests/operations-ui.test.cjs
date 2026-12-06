const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('index.html', 'utf8');
const source = fs.readFileSync('assets/app.js', 'utf8');

// Shared UI helpers (setPill / setBusy / withBusy / setTestStep*) that
// extracted functions such as runOperations depend on.
const sharedHelpers = source.slice(source.indexOf('function setPill('), source.indexOf('let usenetPasswordSaved'));

// Baseline: every element runOperations() binds, in the original binding
// order. If a button is dropped from the dispatch table (or from
// index.html) this list catches it. Verified against the pre-refactor
// runOperations() — 45 click + 5 change bindings.
const EXPECTED_BINDINGS = [
  ['refresh-maintenance', 'click'],
  ['btn-refresh-backups', 'click'],
  ['btn-maintenance-prune-backups', 'click'],
  ['btn-maint-check-updates', 'click'],
  ['btn-restart-stack', 'click'],
  ['refresh-resources', 'click'],
  ['refresh-search-status', 'click'],
  ['btn-maint-lumiere-stats', 'click'],
  ['btn-maint-lumiere-rebuild', 'click'],
  ['btn-maint-zilean-check', 'click'],
  ['btn-maint-zilean-logs', 'click'],
  ['preview-cache', 'click'],
  ['clean-cache', 'click'],
  ['btn-copy-diagnostics', 'click'],
  ['btn-test-reachability', 'click'],
  ['run-diagnostics', 'click'],
  ['run-smoke-test', 'click'],
  ['provider-check', 'change'],
  ['validate-provider', 'click'],
  ['recommend-profile', 'click'],
  ['proxy-format', 'change'],
  ['generate-proxy', 'click'],
  ['copy-proxy-config', 'click'],
  ['show-update-plan', 'click'],
  ['export-config', 'click'],
  ['quick-export-config', 'click'],
  ['export-profile', 'click'],
  ['export-aiometa-profile', 'click'],
  ['import-config', 'change'],
  ['quick-import-config', 'change'],
  ['logs-container-select', 'change'],
  ['open-service-logs', 'click'],
  ['copy-service-logs', 'click'],
  ['btn-fetch-logs', 'click'],
  ['btn-inspect-container-logs', 'click'],
  ['close-log-dialog', 'click'],
  ['close-lumiere-stats-dialog', 'click'],
  ['btn-refresh-lumiere-stats', 'click'],
  ['btn-rebuild-lumiere-from-modal', 'click'],
  ['service-frame-back', 'click'],
  ['service-frame-close', 'click'],
  ['topbar-copy-manifest', 'click'],
  ['btn-save-apply', 'click'],
  ['btn-discard-changes', 'click'],
  ['service-frame-reload', 'click'],
  ['btn-toggle-setup-logs', 'click'],
  ['btn-probe-flaresolverr', 'click'],
  ['btn-run-benchmark', 'click'],
  ['btn-test-aniskip', 'click'],
  ['test-webhook-btn', 'click'],
];

// The three <dialog> modals share one backdrop helper: pointerdown /
// click / cancel on the dialog, plus a form submit handler on the two
// dialogs that contain a <form method="dialog">. The frame modal has none.
const DIALOGS = [
  { id: 'service-log-dialog', close: 'closeLogDialog', form: true },
  { id: 'lumiere-stats-dialog', close: 'closeLumiereStatsDialog', form: true },
  { id: 'service-frame-modal', close: 'closeServiceViewer', form: false },
];

function makeElement(id = '') {
  const el = {
    id,
    textContent: '',
    value: '',
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    src: '',
    style: {},
    dataset: {},
    attributes: {},
    handlers: {},
    _origText: undefined,
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k] ?? null; },
    removeAttribute(k) { delete this.attributes[k]; },
    addEventListener(type, fn) { this.handlers[type] = fn; },
    removeEventListener(type) { delete this.handlers[type]; },
    getBoundingClientRect() { return { left: 0, right: 100, top: 0, bottom: 100 }; },
    querySelector() { return null; },
    closest() { return null; },
    scrollIntoView() {},
    click() {},
  };
  return el;
}

function operationsEnv() {
  const nodes = new Map();
  const docHandlers = {};
  const winHandlers = {};
  const calls = { close: [], copied: [], notices: [], toasts: [], api: [] };
  const getOrCreate = (id) => {
    if (!nodes.has(id)) {
      const el = makeElement(id);
      // Dialogs expose their <form method="dialog"> for submit wiring.
      const dialog = DIALOGS.find(d => d.id === id);
      if (dialog) {
        el.form = makeElement(`${id}-form`);
        el.querySelector = () => el.form;
      }
      nodes.set(id, el);
    }
    return nodes.get(id);
  };
  const document = {
    getElementById: getOrCreate,
    createElement: () => makeElement(),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: (type, fn) => { docHandlers[type] = fn; },
  };
  const context = vm.createContext({
    document,
    window: {
      location: { hash: '', origin: 'http://localhost:8088' },
      addEventListener: (type, fn) => { winHandlers[type] = fn; },
    },
    URL: { createObjectURL: () => 'blob:fake', revokeObjectURL: () => {} },
    Blob,
    fetch: async () => ({ ok: true, blob: async () => new Blob(['{}'], { type: 'application/json' }) }),
    setTimeout,
    clearTimeout,
    console,
    fields: [],
    setupSaveInFlight: false,
    currentManifest: 'https://example.invalid/manifest.json',
    confirm: () => true,
    notify: (msg, isError) => calls.notices.push({ msg, isError: Boolean(isError) }),
    api: async (path, options) => {
      calls.api.push({ path, options });
      return { success: true };
    },
    copyToClipboard: async (text, msg, btn) => {
      calls.copied.push({ text, msg, btn });
      return true;
    },
    showToast: (msg) => calls.toasts.push(msg),
    refreshMaintenance: async () => {},
    refreshBackupsList: async () => {},
    pruneBackups: () => {},
    lumiereStatusLabel: () => 'Ready',
    showLumiereStats: () => {},
    startLumiereRebuild: async () => true,
    showContainerLogs: () => {},
    buildDiagnosticsSummary: () => 'summary',
    runReachabilityCheck: async () => {},
    generateProxySnippet: async () => {},
    loadSettings: async () => true,
    closeLogDialog: () => calls.close.push('closeLogDialog'),
    closeLumiereStatsDialog: () => calls.close.push('closeLumiereStatsDialog'),
    closeServiceViewer: () => calls.close.push('closeServiceViewer'),
    refreshHealth: () => {},
  });
  const opsFn = source.match(/async function runOperations\(\) \{[\s\S]*?\n\}/)[0];
  vm.runInContext(sharedHelpers + '\n' + opsFn, context);
  return { context, nodes, document, docHandlers, winHandlers, calls, getOrCreate };
}

test('runOperations binds every operation button (baseline)', async () => {
  const env = operationsEnv();
  await vm.runInContext('runOperations()', env.context);
  for (const [id, event] of EXPECTED_BINDINGS) {
    assert.ok(html.includes(`id="${id}"`), `Missing expected element id="${id}" in index.html`);
    const node = env.nodes.get(id);
    assert.ok(node, `runOperations never looked up #${id}`);
    assert.equal(typeof node.handlers[event], 'function', `#${id} is missing its ${event} handler`);
  }
  assert.equal(EXPECTED_BINDINGS.length, 50, 'baseline list drifted; update it deliberately, not silently');
  // Dialog backdrop / cancel / submit wiring.
  for (const dialog of DIALOGS) {
    const node = env.nodes.get(dialog.id);
    assert.ok(node, `runOperations never looked up #${dialog.id}`);
    for (const event of ['pointerdown', 'click', 'cancel']) {
      assert.equal(typeof node.handlers[event], 'function', `#${dialog.id} is missing its ${event} handler`);
    }
    assert.equal(typeof node.form.handlers.submit, dialog.form ? 'function' : 'undefined',
      `#${dialog.id} form submit handler mismatch (expected ${dialog.form ? 'wired' : 'absent'})`);
  }
  assert.equal(typeof env.docHandlers.click, 'function', 'document anchor click handler missing');
  assert.equal(typeof env.winHandlers.hashchange, 'function', 'window hashchange handler missing');
});

test('every operation handler runs without throwing', async () => {
  const env = operationsEnv();
  await vm.runInContext('runOperations()', env.context);
  const fileEvent = (node) => ({
    currentTarget: node,
    target: {
      files: [{ name: 'cfg.json', text: async () => JSON.stringify({ values: {} }) }],
      value: '',
    },
    preventDefault: () => {},
  });
  for (const [id, event] of EXPECTED_BINDINGS) {
    const node = env.nodes.get(id);
    let evt;
    if (id === 'import-config' || id === 'quick-import-config') {
      evt = fileEvent(node);
    } else if (id === 'logs-container-select') {
      evt = { currentTarget: node, target: { value: 'aiostreams' }, preventDefault: () => {} };
    } else {
      evt = { currentTarget: node, target: node, preventDefault: () => {} };
    }
    await assert.doesNotReject(
      async () => { await node.handlers[event](evt); },
      `#${id} ${event} handler threw`
    );
  }
});

test('runOperations setup needs no dialog-close globals', async () => {
  // Regression test: the dialog wiring must not evaluate closeLogDialog /
  // closeLumiereStatsDialog / closeServiceViewer at setup time. The vm
  // suites that extract runOperations do not provide them (the original
  // code only referenced them inside handler bodies), so evaluating them
  // while binding would throw and leave every handler unbound.
  const nodes = new Map();
  const document = {
    getElementById(id) {
      if (!nodes.has(id)) {
        nodes.set(id, {
          textContent: '', disabled: false, handlers: {}, dataset: {},
          setAttribute() {}, removeAttribute() {},
          addEventListener(type, fn) { this.handlers[type] = fn; },
        });
      }
      return nodes.get(id);
    },
  };
  const fieldTables = source.slice(source.indexOf('const providers'), source.indexOf('function escapeHtml'));
  const context = vm.createContext({
    document,
    api: async () => ({ success: true }),
    confirm: () => false,
    notify: () => {},
  });
  const opsFn = source.match(/async function runOperations\(\) \{[\s\S]*?\n\}/)[0];
  vm.runInContext(sharedHelpers + '\n' + fieldTables + '\n' + opsFn, context);
  await vm.runInContext('runOperations()', context);
  assert.equal(typeof nodes.get('clean-cache').handlers.click, 'function');
  assert.equal(typeof nodes.get('service-log-dialog').handlers.pointerdown, 'function');
});

test('dialog backdrop click only closes when the pointer went down outside', async () => {
  const env = operationsEnv();
  await vm.runInContext('runOperations()', env.context);
  const dialog = env.nodes.get('service-log-dialog');
  const pointerdown = (x, y) => dialog.handlers.pointerdown({ clientX: x, clientY: y });
  const click = (x, y) => dialog.handlers.click({ clientX: x, clientY: y });
  const cancel = () => dialog.handlers.cancel({ preventDefault: () => {} });

  // Pointer down outside, click outside: closes.
  pointerdown(-5, 50);
  click(-5, 50);
  assert.deepEqual(env.calls.close, ['closeLogDialog']);

  // Pointer down inside, click outside: stays open (drag guard).
  env.calls.close.length = 0;
  pointerdown(50, 50);
  click(-5, 50);
  assert.deepEqual(env.calls.close, []);

  // Pointer down outside, click inside: stays open.
  pointerdown(-5, 50);
  click(50, 50);
  assert.deepEqual(env.calls.close, []);

  // Escape closes unconditionally.
  cancel();
  assert.deepEqual(env.calls.close, ['closeLogDialog']);

  // The dialog form submit closes too.
  env.calls.close.length = 0;
  dialog.form.handlers.submit({ preventDefault: () => {} });
  assert.deepEqual(env.calls.close, ['closeLogDialog']);
});
