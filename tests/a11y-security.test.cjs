const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const appCss = fs.readFileSync(path.join(root, 'assets', 'app.css'), 'utf8');
const accountsCss = fs.readFileSync(path.join(root, 'assets', 'accounts.css'), 'utf8');
const appJs = fs.readFileSync(path.join(root, 'assets', 'app.js'), 'utf8');

test('index.html provides skip-to-content link, main landmark id, and accessible dialog/live attributes', () => {
  assert.match(html, /<a\b[^>]*class="skip-link"[^>]*href="#main-content"[^>]*>Skip to main content<\/a>/);
  assert.match(html, /<main\b[^>]*id="main-content"[^>]*tabindex="-1">/);
  assert.match(html, /id="btn-toggle-stats-hud"[^>]*aria-expanded="false"/);
  assert.match(html, /id="player-stats-hud"[^>]*role="region"[^>]*aria-label="Playback diagnostics"/);
  assert.match(html, /id="lumiere-test-results"[^>]*aria-live="polite"/);
});

test('index.html has no unlabeled form controls, orphan labels, or unsafe _blank links', () => {
  const labels = new Set([...html.matchAll(/<label[^>]*\bfor=["']([^"']+)["']/g)].map((m) => m[1]));
  const ids = new Set([...html.matchAll(/\bid=["']([^"']+)["']/g)].map((m) => m[1]));

  for (const target of labels) {
    assert.ok(ids.has(target), `label for="${target}" must match an existing id`);
  }

  for (const match of html.matchAll(/<(input|select|textarea)\b([^>]*)>/gi)) {
    const [, tag, attrs] = match;
    if (/type=["']hidden["']/i.test(attrs)) continue;
    const idMatch = attrs.match(/\bid=["']([^"']+)["']/);
    const hasAria = /\baria-(?:label|labelledby)=["'][^"']+["']/.test(attrs);
    const hasLabel = idMatch && labels.has(idMatch[1]);
    assert.ok(hasAria || hasLabel, `${tag} must have a label or aria-label: ${attrs}`);
  }

  for (const match of html.matchAll(/<a\b([^>]*target=["']_blank["'][^>]*)>/gi)) {
    assert.match(match[1], /\brel=["'][^"']*noopener[^"']*["']/i, `target="_blank" must include rel="noopener": ${match[1]}`);
  }

  for (const match of html.matchAll(/<button\b([^>]*)>/gi)) {
    assert.match(match[1], /\btype=["'](?:button|submit|reset)["']/i, `button must declare explicit type: ${match[1]}`);
  }
});

test('app.css and accounts.css define keyboard focus-visible and reduced-motion rules', () => {
  assert.match(appCss, /\.skip-link:focus-visible/);
  assert.match(appCss, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*html\s*\{\s*scroll-behavior:\s*auto\s*!important;/);
  assert.match(accountsCss, /\.player-user-btn:focus-visible/);
  assert.match(accountsCss, /#player-users-search:focus-visible/);
  assert.match(accountsCss, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
});

test('initShortcutsAndHUD ignores modified browser shortcuts, updates aria-expanded, and focuses nav targets', () => {
  const start = appJs.indexOf('function initShortcutsAndHUD()');
  const end = appJs.indexOf('\nfunction initOpsStatusline()', start);
  assert.ok(start > -1 && end > start, 'initShortcutsAndHUD slice found');
  const slice = appJs.slice(start, end);

  const listeners = {};
  const hudAttrs = {};
  const statsHud = { style: { display: 'none' } };
  const toggleHudBtn = {
    addEventListener: (ev, fn) => { listeners[`hud:${ev}`] = fn; },
    setAttribute: (k, v) => { hudAttrs[k] = v; },
    style: { display: '' }
  };
  let refreshed = 0;
  const shownTargets = [];
  const targetNode = { scrollIntoView: () => {} };
  const playback = { scrollIntoView: () => {} };
  const bundle = { scrollIntoView: () => {} };
  const historyEntries = [];
  let tested = false;
  let passphraseFocused = false;

  const ctx = vm.createContext({
    document: {
      getElementById: (id) => {
        if (id === 'btn-toggle-stats-hud') return toggleHudBtn;
        if (id === 'player-stats-hud') return statsHud;
        if (id === 'btn-test-playback') return { click: () => { tested = true; } };
        if (id === 'bundle-passphrase') return { focus: () => { passphraseFocused = true; } };
        return null;
      },
      querySelector: (sel) => ({
        '#startup-readiness': targetNode,
        '#playback-test-card': playback,
        '#card-encrypted-bundle': bundle
      })[sel],
      addEventListener: (ev, fn) => { listeners[`doc:${ev}`] = fn; }
    },
    window: {
      matchMedia: () => ({ matches: true }),
      portalNavigation: { showTarget: (el, focus) => shownTargets.push({ el, focus }) }
    },
    history: { pushState: (_, title, hash) => historyEntries.push(hash) },
    notify: () => {},
    refreshHealthTelemetry: () => { refreshed += 1; },
    setInterval,
    clearInterval
  });

  vm.runInContext(`${slice}; initShortcutsAndHUD();`, ctx);

  // Ctrl+R / Meta+R / Alt+1 must not hijack browser shortcuts
  let prevented = false;
  listeners['doc:keydown']({ key: 'r', ctrlKey: true, target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; } });
  listeners['doc:keydown']({ key: '1', altKey: true, target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; } });
  assert.equal(prevented, false);
  assert.equal(refreshed, 0);
  assert.equal(shownTargets.length, 0);

  // Single-key '1' navigates with focus=true
  listeners['doc:keydown']({ key: '1', target: { tagName: 'BODY' }, preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true);
  assert.deepEqual(shownTargets, [{ el: targetNode, focus: true }]);

  listeners['doc:keydown']({ key: 'p', target: { tagName: 'INPUT' }, preventDefault() {} });
  assert.equal(tested, false);
  listeners['doc:keydown']({ key: 'p', target: { tagName: 'BODY' }, preventDefault() {} });
  assert.equal(tested, true);
  assert.deepEqual(shownTargets.at(-1), { el: playback, focus: true });
  listeners['doc:keydown']({ key: 'e', target: { tagName: 'BODY' }, preventDefault() {} });
  assert.equal(passphraseFocused, true);
  assert.deepEqual(shownTargets.at(-1), { el: bundle, focus: true });
  assert.deepEqual(historyEntries, ['#startup-readiness', '#playback-test-card', '#card-encrypted-bundle']);

  // Toggling HUD updates aria-expanded
  listeners['hud:click']();
  assert.equal(statsHud.style.display, 'block');
  assert.equal(hudAttrs['aria-expanded'], 'true');
  listeners['hud:click']();
  assert.equal(statsHud.style.display, 'none');
  assert.equal(hudAttrs['aria-expanded'], 'false');
});

test('closeLogDialog and closeLumiereStatsDialog share closeAnimatedDialog and restore focus', () => {
  const start = appJs.indexOf('function closeAnimatedDialog(');
  const end = appJs.indexOf('\nfunction lumiereStatusLabel(', start);
  assert.ok(start > -1 && end > start, 'closeAnimatedDialog slice found');
  const slice = appJs.slice(start, end);

  let focused = false;
  const dialog = {
    open: true,
    classList: {
      set: new Set(),
      add(c) { this.set.add(c); },
      remove(c) { this.set.delete(c); },
      contains(c) { return this.set.has(c); }
    },
    close() { this.open = false; },
    addEventListener(ev, fn) { if (ev === 'animationend') this._onEnd = fn; },
    removeEventListener() {}
  };

  const ctx = vm.createContext({
    window: {},
    document: {
      getElementById: (id) => (id === 'service-log-dialog' ? dialog : null)
    },
    setTimeout: () => 1
  });

  vm.runInContext(`${slice}; activeElementBeforeDialog = { isConnected: true, focus: () => { focused = true; } };`, ctx);
  ctx.focused = false;
  vm.runInContext(`activeElementBeforeDialog = { isConnected: true, focus: () => { focused = true; } }; closeLogDialog();`, ctx);
  assert.equal(dialog.classList.contains('closing'), true);
  dialog._onEnd({ target: dialog });
  assert.equal(dialog.open, false);
  assert.equal(ctx.focused, true);
});
