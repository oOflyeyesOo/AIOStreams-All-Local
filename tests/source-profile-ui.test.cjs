// Node tests for the source-profile picker + anime-sources toggle
// (assets/app.js: SOURCE_PROFILES block, setStreamingMode sync, and
// syncAnimeControlsState mirroring the step-2 anime checkbox).
//
// The picker is two independent choices: a Sources select (Debrid only /
// Usenet only / Debrid + Usenet) and a separate anime-sources toggle. Both
// apply through POST /api/repush-config; the profile switch confirms, the
// anime toggle does not (single reversible flag, failed apply reverts it).
// The anime choice is part of the template (Tamtaro with/without-anime):
// switching sources preserves it, and toggling anime switches the
// template between the two variants when one of them is active.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'assets', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');

function extractFunction(name) {
  const match = source.match(new RegExp(`function ${name}\\([\\s\\S]*?\\n\\}`));
  assert.ok(match, `Missing function ${name} in app.js`);
  return match[0];
}

function makeElement(tag, id = '') {
  return {
    tagName: tag.toUpperCase(), id, value: '', checked: false,
    textContent: '', options: [], children: [], style: {}, dataset: {},
    handlers: {},
    addEventListener(type, fn) { this.handlers[type] = fn; },
    appendChild(child) { this.children.push(child); this.options.push(child); return child; },
    setAttribute(key, value) { this[key] = value; },
    getAttribute(key) { return this[key]; },
  };
}

// The change listeners fire the async apply functions without awaiting
// them, so a test must let the microtask queue drain before asserting.
const flush = async () => {
  await new Promise(setImmediate);
  await new Promise(setImmediate);
};

function createProfileEnv(options = {}) {
  const nodes = new Map();
  const calls = [];
  const confirmCalls = [];
  const notices = [];
  const syncCalls = [];
  const templateCalls = [];
  const cachedEnv = {
    STREAMING_MODE: 'debrid',
    AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-with-anime.json',
    ENABLE_ANIME_SOURCES: 'false',
    ...(options.cachedEnv || {}),
  };
  const document = {
    createElement(tag) { return makeElement(tag); },
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, makeElement('div', id));
      return nodes.get(id);
    },
    querySelectorAll() { return []; },
  };
  // Seed the controls the block and its helpers read.
  document.getElementById('streaming-mode').value = cachedEnv.STREAMING_MODE;
  const profileSelect = document.getElementById('source-profile');
  profileSelect.value = cachedEnv.STREAMING_MODE;
  const templateSelect = document.getElementById('aiometadata-template');
  templateSelect.options = [{ value: 'tamtaro-aiometadata-with-anime.json', textContent: 'Tamtaro · With anime' }];
  templateSelect.value = cachedEnv.AIOMETADATA_TEMPLATE;
  document.getElementById('aio-anime-replicas').value = '0';
  document.getElementById('enable-anime-sources').checked = cachedEnv.ENABLE_ANIME_SOURCES === 'true';

  const context = vm.createContext({
    document,
    cachedEnv,
    confirm: (message) => {
      confirmCalls.push(message);
      if (options.confirmThrows) throw new Error('confirm must not be called here');
      return options.confirmReply !== undefined ? options.confirmReply : true;
    },
    api: async (path, reqOptions) => {
      calls.push({ path, options: reqOptions });
      if (options.api) return options.api(path, reqOptions);
      return { success: true };
    },
    notify: (message, isError) => notices.push({ message, isError: Boolean(isError) }),
    updateTemplateDisplay: () => { templateCalls.push(1); },
    console,
  });
  // Real helpers the block depends on.
  vm.runInContext(extractFunction('migrateLegacyComposeProfilesValue'), context);
  vm.runInContext(extractFunction('isAnimeReplicasActive'), context);
  vm.runInContext(extractFunction('setStreamingMode'), context);
  if (options.stubSync) {
    context.syncAnimeControlsState = () => { syncCalls.push(1); };
  } else {
    vm.runInContext(extractFunction('syncAnimeControlsState'), context);
  }
  const block = source.slice(
    source.indexOf('// Source profiles:'),
    source.indexOf('async function generateProxySnippet()'),
  );
  assert.ok(block.includes('SOURCE_PROFILES'), 'Source profiles block missing from app.js');
  vm.runInContext(block, context);
  return {
    context, document, nodes, calls, confirmCalls, notices, syncCalls,
    templateCalls, cachedEnv,
    profileSelect,
    profileAnime: document.getElementById('profile-anime-sources'),
    templateSelect,
    modeInput: document.getElementById('streaming-mode'),
  };
}

test('index.html places the Sources select and anime toggle in Setup step 2, outside the moved mode section', () => {
  for (const id of ['source-profile', 'profile-anime-sources']) {
    assert.ok(html.includes(`id="${id}"`), `Missing id="${id}" in index.html`);
    assert.ok(html.indexOf('id="step-streaming-providers"') < html.indexOf(`id="${id}"`)
      && html.indexOf(`id="${id}"`) < html.indexOf('id="step-addon-catalogs"'),
      `#${id} must live in Setup step 2`);
  }
  assert.ok(html.includes('id="source-profile"') && html.includes('value="debrid"'),
    'Sources select must offer Debrid only');
  assert.ok(html.includes('value="usenet"'), 'Sources select must offer Usenet only');
  assert.ok(html.includes('value="hybrid"'), 'Sources select must offer Debrid + Usenet');
  // The select sits after the moved .streaming-mode-section closes, not inside it.
  const sectionStart = html.indexOf('class="streaming-mode-section"');
  const selectPos = html.indexOf('id="source-profile"');
  assert.ok(sectionStart < selectPos, 'Sources select must come after the mode section');
  assert.ok(html.indexOf('id="streaming-mode"') < selectPos, 'Hidden mode input stays ahead of the select');
});

test('setStreamingMode mirrors the mode into the Sources select', () => {
  const env = createProfileEnv();
  vm.runInContext("setStreamingMode('usenet')", env.context);
  assert.equal(env.profileSelect.value, 'usenet');
  assert.equal(env.modeInput.value, 'usenet');
  assert.equal(env.document.getElementById('debrid-provider-container').style.display, 'none');
  assert.equal(env.document.getElementById('usenet-primary-container').style.display, 'block');
  assert.equal(env.document.getElementById('enable-usenet').checked, true);
  vm.runInContext("setStreamingMode('debrid')", env.context);
  assert.equal(env.profileSelect.value, 'debrid');
  assert.equal(env.document.getElementById('debrid-provider-container').style.display, 'block');
  assert.equal(env.document.getElementById('usenet-primary-container').style.display, 'none');
});

test('changing Sources to Usenet confirms and re-pushes the mode + template pair', async () => {
  const env = createProfileEnv();
  env.profileSelect.value = 'usenet';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.confirmCalls.length, 1, 'Profile switch must confirm once');
  assert.ok(env.confirmCalls[0].includes('Usenet only'), 'Confirm must name the profile');
  assert.equal(env.calls.length, 1);
  assert.equal(env.calls[0].path, '/api/repush-config');
  assert.equal(env.calls[0].options.method, 'POST');
  assert.deepEqual(JSON.parse(env.calls[0].options.body), {
    STREAMING_MODE: 'usenet', AIOMETADATA_TEMPLATE: 'usenet-only.json',
  });
  assert.ok(env.notices.some((n) => !n.isError && n.message.includes('Usenet only')),
    'Expected success notice naming the profile');
  assert.equal(env.cachedEnv.STREAMING_MODE, 'usenet');
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'usenet-only.json');
  assert.equal(env.modeInput.value, 'usenet');
  assert.equal(env.templateSelect.value, 'usenet-only.json');
  assert.ok(env.templateSelect.options.some((o) => o.value === 'usenet-only.json'),
    'Switching to Usenet-only must add the template option');
});

test('switching Sources preserves anime on (with-anime template)', async () => {
  // Default install state: flag false, with-anime template — anime is
  // effectively on (the template wins), so switching to Debrid + Usenet
  // must keep the with-anime template, not silently turn anime off.
  const env = createProfileEnv();
  env.profileSelect.value = 'hybrid';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.deepEqual(JSON.parse(env.calls[0].options.body), {
    STREAMING_MODE: 'hybrid', AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-with-anime.json',
  });
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'tamtaro-aiometadata-with-anime.json');
});

test('switching Sources preserves anime off (without-anime template)', async () => {
  const env = createProfileEnv({
    cachedEnv: {
      STREAMING_MODE: 'debrid',
      AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-without-anime.json',
      ENABLE_ANIME_SOURCES: 'false',
    },
  });
  env.profileSelect.value = 'hybrid';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.deepEqual(JSON.parse(env.calls[0].options.body), {
    STREAMING_MODE: 'hybrid', AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-without-anime.json',
  });
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'tamtaro-aiometadata-without-anime.json');
});

test('cancelling the profile confirm reverts the select and does not re-push', async () => {
  const env = createProfileEnv({ confirmReply: false });
  env.profileSelect.value = 'usenet';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.calls.length, 0, 'Cancelled switch must not call the API');
  assert.equal(env.profileSelect.value, 'debrid', 'Select must revert to the applied profile');
  assert.equal(env.notices.length, 0);
});

test('profile re-push failure reverts the select and notifies an error', async () => {
  const env = createProfileEnv({
    api: async () => ({ success: false, error: 'fixture push failed' }),
  });
  env.profileSelect.value = 'hybrid';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.profileSelect.value, 'debrid', 'Select must revert on failure');
  assert.equal(env.cachedEnv.STREAMING_MODE, 'debrid', 'Applied mode must not change on failure');
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'tamtaro-aiometadata-with-anime.json');
  assert.ok(env.notices.some((n) => n.isError && n.message.includes('fixture push failed')),
    'Expected error notice with the push failure');
});

test('changing to the already-applied profile does nothing', async () => {
  const env = createProfileEnv({ cachedEnv: { STREAMING_MODE: 'usenet', AIOMETADATA_TEMPLATE: 'usenet-only.json' } });
  env.profileSelect.value = 'usenet';
  env.profileSelect.handlers.change();
  await flush();
  assert.equal(env.confirmCalls.length, 0, 'No confirm for a no-op change');
  assert.equal(env.calls.length, 0, 'No re-push for a no-op change');
});

test('anime toggle applies without a confirm and re-pushes the flag', async () => {
  const env = createProfileEnv({ confirmThrows: true, stubSync: true });
  env.profileAnime.checked = true;
  env.profileAnime.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.equal(env.calls[0].path, '/api/repush-config');
  assert.deepEqual(JSON.parse(env.calls[0].options.body), { ENABLE_ANIME_SOURCES: 'true' });
  assert.ok(env.notices.some((n) => !n.isError && n.message.includes('Anime sources enabled')),
    'Expected success notice for the anime toggle');
  assert.equal(env.cachedEnv.ENABLE_ANIME_SOURCES, 'true');
  assert.equal(env.syncCalls.length, 1, 'Toggle must re-sync the anime controls');
});

test('anime toggle off switches the template to without-anime', async () => {
  const env = createProfileEnv({ confirmThrows: true, stubSync: true });
  // With-anime template active; turning anime off must switch it, because
  // the flag alone cannot turn the presets off against that template.
  env.profileAnime.checked = false;
  env.profileAnime.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.deepEqual(JSON.parse(env.calls[0].options.body), {
    ENABLE_ANIME_SOURCES: 'false', AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-without-anime.json',
  });
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'tamtaro-aiometadata-without-anime.json');
  assert.equal(env.templateSelect.value, 'tamtaro-aiometadata-without-anime.json');
});

test('anime toggle on switches the template to with-anime', async () => {
  const env = createProfileEnv({
    confirmThrows: true,
    stubSync: true,
    cachedEnv: {
      STREAMING_MODE: 'debrid',
      AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-without-anime.json',
      ENABLE_ANIME_SOURCES: 'false',
    },
  });
  env.profileAnime.checked = true;
  env.profileAnime.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.deepEqual(JSON.parse(env.calls[0].options.body), {
    ENABLE_ANIME_SOURCES: 'true', AIOMETADATA_TEMPLATE: 'tamtaro-aiometadata-with-anime.json',
  });
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'tamtaro-aiometadata-with-anime.json');
});

test('anime toggle with a non-Tamtaro template sends the flag only', async () => {
  const env = createProfileEnv({
    confirmThrows: true,
    stubSync: true,
    cachedEnv: {
      STREAMING_MODE: 'usenet',
      AIOMETADATA_TEMPLATE: 'usenet-only.json',
      ENABLE_ANIME_SOURCES: 'false',
    },
  });
  env.profileAnime.checked = true;
  env.profileAnime.handlers.change();
  await flush();
  assert.equal(env.calls.length, 1);
  assert.deepEqual(JSON.parse(env.calls[0].options.body), { ENABLE_ANIME_SOURCES: 'true' });
  assert.equal(env.cachedEnv.AIOMETADATA_TEMPLATE, 'usenet-only.json');
});

test('anime toggle failure reverts the checkbox and notifies an error', async () => {
  const env = createProfileEnv({
    stubSync: true,
    api: async () => ({ success: false, error: 'fixture push failed' }),
  });
  env.profileAnime.checked = true;
  env.profileAnime.handlers.change();
  await flush();
  assert.equal(env.profileAnime.checked, false, 'Checkbox must revert on failure');
  assert.equal(env.cachedEnv.ENABLE_ANIME_SOURCES, 'false');
  assert.ok(env.notices.some((n) => n.isError && n.message.includes('fixture push failed')),
    'Expected error notice with the push failure');
});

test('syncAnimeControlsState shows the effective anime state, not the flag alone', () => {
  // The quirk: a default install has flag false + the with-anime
  // template, so the flag alone reads off while the presets are on.
  // The flag forces the presets on in the builder, so a true flag reads
  // on even with the without-anime template; otherwise the template is
  // authoritative for Tamtaro variants and the flag for other templates.
  const env = createProfileEnv();
  const sources = env.document.getElementById('enable-anime-sources');
  // with-anime template + flag false -> on.
  env.templateSelect.value = 'tamtaro-aiometadata-with-anime.json';
  sources.checked = false;
  vm.runInContext('syncAnimeControlsState()', env.context);
  assert.equal(sources.checked, true, 'with-anime + flag false must read on');
  assert.equal(env.profileAnime.checked, true);
  assert.equal(env.document.getElementById('enable-anime-support').checked, true);
  assert.equal(env.document.getElementById('quick-enable-anime').checked, true);
  // without-anime template + flag true -> on (the flag forces the
  // presets on in the builder).
  env.templateSelect.value = 'tamtaro-aiometadata-without-anime.json';
  sources.checked = true;
  vm.runInContext('syncAnimeControlsState()', env.context);
  assert.equal(sources.checked, true, 'without-anime + flag true must read on');
  assert.equal(env.profileAnime.checked, true);
  assert.equal(env.document.getElementById('enable-anime-support').checked, true);
  // Non-Tamtaro template -> the flag is the authority.
  env.templateSelect.value = 'usenet-only.json';
  sources.checked = true;
  vm.runInContext('syncAnimeControlsState()', env.context);
  assert.equal(sources.checked, true, 'usenet-only + flag true must read on');
  assert.equal(env.profileAnime.checked, true);
  sources.checked = false;
  vm.runInContext('syncAnimeControlsState()', env.context);
  assert.equal(sources.checked, false, 'usenet-only + flag false must read off');
  assert.equal(env.profileAnime.checked, false);
});
