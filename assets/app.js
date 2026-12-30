const providers = [
  ['PREMIUMIZE_API_KEY','Premiumize','P'],['REALDEBRID_API_KEY','Real-Debrid','R'],
  ['TORBOX_API_KEY','TorBox','T'],['ALLDEBRID_API_KEY','AllDebrid','A'],
  ['DEBRIDLINK_API_KEY','Debrid-Link','D'],['EASYDEBRID_API_KEY','EasyDebrid','E']
];
const metadata = [
  ['TMDB_API_KEY','TMDB','T'],
  ['TVDB_API_KEY','TVDB','TV'],
  ['FANART_API_KEY','Fanart.tv (ClearLogos)','F'],
  ['MDBLIST_API_KEY','MDBList','M'],
  ['GEMINI_API_KEY','Gemini AI search','G']
];
const trackingKeys = [
  ['TRAKT_CLIENT_ID','Trakt client ID','TR'],
  ['TRAKT_CLIENT_SECRET','Trakt client secret','TR'],
  ['SIMKL_CLIENT_ID','Simkl client ID','SK'],
  ['SIMKL_CLIENT_SECRET','Simkl client secret','SK'],
  ['ANILIST_CLIENT_ID','AniList client ID','AL'],
  ['ANILIST_CLIENT_SECRET','AniList client secret','AL'],
  ['ANILIST_TOKEN','AniList access token','AL']
];
const extras = [
  ['RPDB_API_KEY','Rating posters (RPDB)','RP'],
  ['OPENSUBTITLES_API_KEY','OpenSubtitles subtitles','OS'],
  ['SUBDL_API_KEY','SubDL subtitles','S'],
  ['SUBSOURCE_API_KEY','SubSource subtitles','SS'],
  ['WYZIE_API_KEY','Wyzie subtitles','W'],
  ['BTTRSUBS_MANIFEST_URL','BttrSubs manifest URL','BS'],
  ['OFFCLOUD_API_KEY','Offcloud','O'],
  ['SEEDR_API_KEY','Seedr','S']
];
const optionalSecrets=[['NZB_INDEXER_API_KEY','AltHUB / AnimeTosho / NZB API key','NZB'],['YOMI_TMDB_TOKEN','Yomi TMDB v4 Read Access Token','YM'],['YOMI_ADMIN_TOKEN','Yomi Admin Token','YM']];
const fields = [...providers,...metadata,...trackingKeys,...extras,...optionalSecrets];

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function safeHttpUrl(value, allowRelative = true) {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const isAbsoluteHttp = /^https?:\/\//i.test(trimmed);
  if (!isAbsoluteHttp) {
    if (!allowRelative || trimmed.startsWith('//')) return null;
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) return null;
  }
  try {
    const base = typeof location !== 'undefined' && /^https?:\/\//i.test(location.origin || '')
      ? location.origin
      : 'http://localhost';
    const parsed = new URL(trimmed, base);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return isAbsoluteHttp ? parsed.href : (parsed.pathname + parsed.search + parsed.hash);
  } catch (_) {
    return null;
  }
}

// Shared UI helpers — single source of truth for status pills and
// button busy state. Previously each handler (and runOperations, below)
// kept its own copy, so some forgot aria-busy or failed to restore
// the button label on error.
function setPill(id, text, state) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  if (el.dataset) el.dataset.state = state;
}
function setBusy(btn, busy, busyLabel) {
  if (!btn) return;
  if (busy) {
    if (btn._origText === undefined) btn._origText = btn.textContent;
    btn.disabled = true;
    btn.setAttribute?.('aria-busy', 'true');
    if (busyLabel) btn.textContent = busyLabel;
  } else {
    btn.disabled = false;
    btn.removeAttribute?.('aria-busy');
    if (btn._origText !== undefined) {
      btn.textContent = btn._origText;
      delete btn._origText;
    }
  }
}
async function withBusy(btn, busyLabel, fn) {
  if (!btn) return fn();
  setBusy(btn, true, busyLabel);
  try {
    return await fn();
  } finally {
    setBusy(btn, false);
  }
}
// One playback-test step: state + icon + colour + description, in one place.
// Colours/icons are the exact values the three result blocks used before.
function setTestStep(stepEl, iconEl, descEl, state, icon, color, text) {
  if (stepEl?.dataset) stepEl.dataset.stepState = state;
  if (iconEl) {
    iconEl.textContent = icon;
    if (iconEl.style) iconEl.style.color = color;
  }
  if (descEl) descEl.textContent = text;
}
function setTestStepResult(stepEl, iconEl, descEl, step) {
  if (!step) return;
  const isPass = step.status === 'pass' || step.status === 'ok';
  const isWarn = step.status === 'warning' || step.status === 'attention';
  setTestStep(
    stepEl, iconEl, descEl,
    isPass ? 'pass' : (isWarn ? 'warn' : 'fail'),
    isPass ? '✓' : (isWarn ? '⚠' : '✗'),
    isPass ? 'var(--green)' : (isWarn ? 'var(--amber)' : 'var(--red)'),
    step.detail || step.status
  );
}
let usenetPasswordSaved=false;
let currentManifest = '';
let currentAiometaManifest = '';
let pollTimer;
let lastJobStatus = 'idle';
let reconnectAttempts = 0;
const savedKeys = new Set();

function deriveAiometaHost(baseUrl) {
  if (!baseUrl) return '';
  try {
    const u = new URL(baseUrl);
    const h = u.hostname;
    if (!h || h === 'localhost' || h === '127.0.0.1' || h.startsWith('192.168.') || h.startsWith('10.') || /^172\.(1[6-9]|2[0-9]|3[0-1])\./.test(h) || h.endsWith('.local') || h.endsWith('.internal') || h.endsWith('.lan') || h.endsWith('.home.arpa')) {
      return `${u.protocol}//${h || 'localhost'}:4005`;
    }
    const parts = h.split('.');
    if (['aio', 'aiostreams', 'stremio'].includes(parts[0])) {
      parts[0] = 'aiometa';
      return `${u.protocol}//${parts.join('.')}`;
    }
    return `${u.protocol}//aiometa.${h}`;
  } catch {
    return '';
  }
}

const SUPPORTED_VALIDATION_PROVIDERS = new Set([
  'tmdb', 'realdebrid', 'premiumize', 'torbox', 'alldebrid', 'debridlink', 'easydebrid', 'nzb',
  'rpdb', 'fanart', 'mdblist', 'gemini', 'opensubtitles', 'subdl', 'subsource', 'wyzie', 'offcloud', 'seedr',
  'tvdb'
]);

function getProviderCode(key) {
  if (key === 'REALDEBRID_API_KEY') return 'realdebrid';
  if (key === 'PREMIUMIZE_API_KEY') return 'premiumize';
  if (key === 'TORBOX_API_KEY') return 'torbox';
  if (key === 'ALLDEBRID_API_KEY') return 'alldebrid';
  if (key === 'DEBRIDLINK_API_KEY') return 'debridlink';
  if (key === 'EASYDEBRID_API_KEY') return 'easydebrid';
  if (key === 'TMDB_API_KEY') return 'tmdb';
  if (key === 'NZB_INDEXER_API_KEY') return 'nzb';
  return key.toLowerCase().replace(/_api_key|_key|_client_id/, '');
}

function supportsSavedKeyValidation(key) {
  return SUPPORTED_VALIDATION_PROVIDERS.has(getProviderCode(key));
}

// Never test a newly entered indexer key against a previously saved URL.
function providerChecks(payload, includeSaved = false) {
  return fields.flatMap(([name, label]) => {
    if (!supportsSavedKeyValidation(name) || name === 'NZB_INDEXER_API_KEY') return [];
    const key = payload[name] || (includeSaved && savedKeys.has(name) ? 'saved' : '');
    return key ? [{provider: getProviderCode(name), key, label}] : [];
  });
}

async function checkProviderKeys(checks) {
  const report = document.getElementById('key-check-report');
  report.hidden = false;
  report.textContent = checks.length ? 'Contacting providers…' : 'Add a supported provider key first.';
  const results = [];
  for (let i = 0; i < checks.length; i += 4) {
    const batch = await Promise.all(checks.slice(i, i + 4).map(async ({provider, key, label}) => {
      try {
        const result = await api('/api/validate-provider', {
          method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({provider, key})
        });
        const status = {valid: 'Verified', ok: 'Verified', rejected: 'Rejected', invalid: 'Invalid', rate_limited: 'Rate limited'}[result.status];
        return {label, status: status || 'Unavailable'};
      } catch {
        return {label, status: 'Unavailable'};
      }
    }));
    results.push(...batch);
  }
  const problems = results.filter(result => result.status !== 'Verified');
  report.dataset.state = problems.length ? 'warn' : 'ok';
  if (results.length) report.textContent = results.map(r => `${r.label} — ${r.status}`).join('\n');
  return problems;
}

function renderFields(id, values) {
  const target = document.getElementById(id);
  const wrappers = [];
  let showAllBtn = null;
  let expanded = false;
  if (values.length > 3) {
    const picker = document.createElement('select');
    picker.setAttribute('aria-label', 'Choose a service');
    picker.className = 'service-picker';
    picker.innerHTML = '<option value="">Add or edit a service…</option>';
    for (const [key, label] of values) {
      const option = document.createElement('option');
      option.value = key;
      option.textContent = label;
      picker.append(option);
    }
    picker.addEventListener('change', () => {
      const input = document.getElementById(picker.value);
      if (input) {
        input.closest('label').hidden = false;
        input.focus();
      }
    });
    target.append(picker);
    showAllBtn = document.createElement('button');
    showAllBtn.type = 'button';
    showAllBtn.id = `${id}-show-all`;
    showAllBtn.className = 'show-all-keys';
    showAllBtn.textContent = 'Show all keys';
    showAllBtn.setAttribute('aria-expanded', 'false');
    showAllBtn.title = 'Show every key in this group';
    target.append(showAllBtn);
  }
  for (const [key,label,icon] of values) {
    const wrapper = document.createElement('label');
    wrapper.hidden = values.length > 3 && key !== values[0][0];
    wrappers.push([key, wrapper]);
    wrapper.htmlFor = key;
    const title = document.createElement('span');
    title.className = 'field-label';
    const name = document.createElement('span');
    name.className = 'field-title';
    const mark = document.createElement('span');
    mark.className = 'provider-icon'; mark.textContent = icon;
    name.append(mark, document.createTextNode(label));
    const saved = document.createElement('small');
    saved.id = `${key}-saved`; saved.className = 'saved-indicator';
    saved.hidden = true;
    title.append(name,saved);

    let testSavedBtn = null;
    if (supportsSavedKeyValidation(key)) {
      testSavedBtn = document.createElement('button');
      testSavedBtn.type = 'button';
      testSavedBtn.id = `${key}-test`;
      testSavedBtn.className = 'test-saved-key';
      testSavedBtn.textContent = 'Test Saved Key';
      testSavedBtn.hidden = true;
      testSavedBtn.title = `Test saved ${label} key without re-entering it`;
      testSavedBtn.addEventListener('click', async event => {
        event.preventDefault();
        await withBusy(testSavedBtn, '…', async () => {
          try {
            const prov = getProviderCode(key);
            const res = await api('/api/validate-provider', {
              method: 'POST',
              headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({ provider: prov, key: 'saved' })
            });
            const isValid = res.status === 'valid' || res.status === 'ok';
            notify(isValid ? `✓ ${label} key is valid: ${res.detail}` : `✗ ${label}: ${res.detail}`, !isValid);
            if (saved) {
              saved.textContent = isValid ? 'SAVED (VALID)' : 'SAVED (INVALID)';
              saved.style.color = isValid ? 'var(--green)' : 'var(--red)';
            }
          } catch (err) {
            notify(`Validation error: ${err.message}`, true);
          }
        });
      });
      title.append(testSavedBtn);
    }

    const remove = document.createElement('button');
    remove.type = 'button'; remove.id = `${key}-remove`; remove.className = 'clear-key';
    remove.textContent = '×'; remove.hidden = true;
    remove.setAttribute('aria-label',`Remove saved ${label} key`);
    remove.addEventListener('click',event=>{
      event.preventDefault();
      savedKeys.delete(key); saved.textContent = ''; saved.hidden = true; remove.hidden = true;
      if (input.dataset) delete input.dataset.saved;
      if (testSavedBtn) testSavedBtn.hidden = true;
      input.value = ''; input.placeholder = key.endsWith('_URL') ? 'Paste configured manifest URL' : 'Paste API key';
      if (typeof setFormDirty === 'function') setFormDirty(true);
    });
    title.append(remove);
    const input = document.createElement('input');
    input.id = key; input.name = key; input.type = 'password';
    input.placeholder = key.endsWith('_URL') ? 'Paste configured manifest URL' : 'Paste API key'; input.autocomplete = 'off'; input.spellcheck = false;
    input.setAttribute('aria-label', label);
    wrapper.append(title,input); target.append(wrapper);
  }
  if (showAllBtn) {
    showAllBtn.addEventListener('click', () => {
      expanded = !expanded;
      for (const [key, wrapper] of wrappers) {
        // Collapse back to the default view: the first field, plus any
        // field with a saved key (loadSettings reveals those).
        wrapper.hidden = !expanded && key !== values[0][0] && !savedKeys.has(key);
      }
      showAllBtn.textContent = expanded ? 'Hide extra keys' : 'Show all keys';
      showAllBtn.setAttribute('aria-expanded', String(expanded));
    });
  }
}
renderFields('provider-fields',providers);
renderFields('metadata-fields',metadata);
renderFields('tracking-fields',trackingKeys);
renderFields('extra-fields',extras);
renderFields('usenet-indexer-key-fields',[optionalSecrets[0]]);

async function api(path, options, attempt=0) {
  try {
    const response = await fetch(new URL(path,location.origin).href, options);
    if (!response.ok) {
      let msg = response.status === 401 ? 'Sign in with your portal password, then retry.' : `The server returned ${response.status}. Check setup details and retry.`;
      const cloned = typeof response.clone === 'function' ? response.clone() : null;
      try {
        const detail = await response.json();
        if (detail) {
          if (detail.errorCode === 'AIOMETADATA_PRESET_FAILED' && typeof detail.error === 'string') {
            msg = detail.error;
          } else if (typeof detail.error === 'string' && detail.error.trim()) {
            msg = detail.error.trim();
          } else if (typeof detail.message === 'string' && detail.message.trim()) {
            msg = detail.message.trim();
          } else if (typeof detail.detail === 'string' && detail.detail.trim()) {
            msg = detail.detail.trim();
          }
        }
      } catch {
        try {
          const textSource = cloned && typeof cloned.text === 'function' ? cloned : (typeof response.text === 'function' ? response : null);
          const rawText = textSource ? await textSource.text() : '';
          if (rawText && typeof rawText === 'string') {
            const trimmed = rawText.trim();
            const looksLikeHtmlOrTrace = /^\s*<(!doctype|html|head|body|\?xml|title|h1|h2|center|pre|script|style)\b/i.test(trimmed)
              || /<\/?[a-z][\s\S]*>/i.test(trimmed)
              || /traceback\s*\(|at\s+\S+\s*\(/i.test(trimmed);
            if (trimmed && trimmed.length < 300 && !looksLikeHtmlOrTrace) {
              msg = trimmed;
            }
          }
        } catch {}
      }
      const error = new Error(msg);
      error.status = response.status;
      throw error;
    }
    try {
      return await response.json();
    } catch {
      throw new Error('The server returned an unexpected non-JSON response. Please retry.');
    }
  } catch(error) {
    const readOnly = !options?.method || options.method === 'GET';
    if (readOnly && attempt < 2 && (!error.status || error.status >= 500)) {
      await new Promise(resolve=>setTimeout(resolve,500*(attempt+1)));
      return api(path,options,attempt+1);
    }
    throw error;
  }
}
function notify(message, isError = false) {
  // Modern Toast Stack (Roadmap §9)
  const container = document.getElementById('toast-container');
  if (container) {
    const card = document.createElement('div');
    card.className = `toast-card ${isError ? 'toast-error' : 'toast-success'}`;
    const icon = document.createElement('span');
    icon.textContent = isError ? '⚠️' : '✓';
    const text = document.createElement('span');
    text.textContent = message;
    card.append(icon, text);
    container.appendChild(card);

    while (container.children.length > 3) {
      container.removeChild(container.firstChild);
    }

    setTimeout(() => {
      card.style.opacity = '0';
      card.style.transform = 'translateX(20px)';
      setTimeout(() => { card.remove(); }, 200);
    }, 3800);
  }
}
function flashStatus(message, isError = false) {
  notify(message, isError);
}
window.showToast = notify;
function setProgress(title,message,running=false) {
  document.getElementById('progress-title').textContent = title;
  document.getElementById('progress-description').textContent = message;
  const panel = document.getElementById('progress-panel');
  panel.hidden = false;
  panel.classList.toggle('running', running);
}
let cachedEnv = {};
const extraUsenetSources = [
  { key: 'USENET_EXTRA_SERVERS', list: 'extra-usenet-servers', template: 'usenet-server-row', add: 'add-usenet-server', secret: 'password' },
  { key: 'USENET_EXTRA_INDEXERS', list: 'extra-nzb-indexers', template: 'nzb-indexer-row', add: 'add-nzb-indexer', secret: 'apiKey' },
];

function detectIndexerName(url) {
  if (!url || typeof url !== 'string') return 'NZB Indexer';
  const raw = url.toLowerCase().trim();
  if (!raw) return 'NZB Indexer';
  if (raw.includes('drunkenslug')) return 'DrunkenSlug';
  if (raw.includes('althub') || raw.includes('alttot')) return 'altHUB';
  if (raw.includes('animetosho')) return 'AnimeTosho';
  if (raw.includes('nzbgeek')) return 'NZBGeek';
  if (raw.includes('nzbplanet')) return 'NZBPlanet';
  if (raw.includes('nzbfinder')) return 'NZBFinder';
  if (raw.includes('ninja-central') || raw.includes('ninjacentral')) return 'NinjaCentral';
  if (raw.includes('omgwtfnzbs')) return 'OMGWTFNZBs';
  if (raw.includes('tabula-rasa')) return 'Tabula Rasa';
  if (raw.includes('miatrix')) return 'Miatrix';
  if (raw.includes('simplynzbs')) return 'SimplyNZBs';
  try {
    const parsed = new URL(raw.includes('://') ? raw : `https://${raw}`);
    const host = parsed.hostname;
    if (host) {
      const parts = host.replace(/^api\./, '').split('.');
      const main = parts.length > 1 ? parts[parts.length - 2] : parts[0];
      if (main) return main.charAt(0).toUpperCase() + main.slice(1);
    }
  } catch {}
  return 'NZB Indexer';
}

function compactUsenetSource(row, source, saved) {
  // Keep the original inputs in the form so saved-key markers and serialization stay intact.
  if (!document.createElement || !row.append || !row.insertBefore) return;
  const indexer = source.key === 'USENET_EXTRA_INDEXERS';
  const header = document.createElement('div');
  header.className = 'source-summary';
  const description = document.createElement('div');
  description.className = 'source-summary-description';
  const title = document.createElement('strong');
  const detail = document.createElement('span');
  detail.className = 'source-summary-detail';
  description.append(title, detail);
  const edit = document.createElement('button');
  edit.type = 'button';
  edit.className = 'text-button source-edit';
  const body = document.createElement('div');
  body.className = 'source-editor';
  const remove = row.querySelector('[data-remove-source]');
  for (const child of Array.from(row.children)) {
    if (child.tagName !== 'LEGEND') body.append(child);
  }
  const actions = document.createElement('div');
  actions.className = 'source-summary-actions';
  actions.append(edit);
  if (remove) actions.append(remove);
  header.append(description, actions);
  row.append(header, body);
  row.classList.add('compact-source');
  const fields = Array.from(row.querySelectorAll('[data-source-field]'));
  const field = name => fields.find(input => input.dataset.sourceField === name);
  function updateSummary() {
    const raw = field(indexer ? 'url' : 'host')?.value?.trim() || '';
    let hostname = '';
    try { hostname = new URL(raw.includes('://') ? raw : 'https://' + raw).hostname; } catch (_) {}
    title.textContent = hostname || (indexer ? 'New NZB indexer' : 'New Usenet server');
    const secret = field(source.secret);
    const credentials = secret?.value ? 'Credentials entered' : row.dataset.secretSaved === 'true' ? 'Credentials saved' : 'Credentials needed';
    detail.textContent = indexer ? credentials : [field('backupOnly')?.checked ? 'Backup' : 'Active', 'Priority ' + (field('priority')?.value || '0'), field('tls')?.checked ? 'TLS' : 'No TLS', credentials].join(' · ');
  }
  function setEditing(editing) {
    body.hidden = !editing;
    edit.textContent = editing ? 'Done' : 'Edit';
    edit.setAttribute('aria-expanded', String(editing));
    edit.setAttribute('aria-label', (editing ? 'Finish editing ' : 'Edit ') + title.textContent);
  }
  edit.addEventListener('click', () => {
    if (!body.hidden) {
      const invalid = fields.find(input => typeof input.checkValidity === 'function' && !input.checkValidity());
      if (invalid) { invalid.reportValidity(); return; }
    }
    setEditing(body.hidden);
    if (!body.hidden) fields[0]?.focus();
  });
  row.addEventListener('invalid', () => setEditing(true), true);
  row.addEventListener('input', updateSummary);
  row.addEventListener('change', updateSummary);
  updateSummary();
  setEditing(!Object.keys(saved).length);
  return { header, body, edit, title, detail, updateSummary, setEditing };
}

function renderUsenetBackboneWarnings(env) {
  const el = document.getElementById('usenet-backbone-warning');
  if (!el) return;
  const warnings = (env && env.USENET_BACKBONE_WARNINGS) || [];
  if (!warnings.length) {
    el.hidden = true;
    el.textContent = '';
    return;
  }
  el.textContent = warnings.map(w => w.message).filter(Boolean).join(' ');
  el.hidden = false;
}

function addUsenetSource(source, saved = {}) {
  const list = document.getElementById(source.list);
  const template = document.getElementById(source.template);
  if (!list || !template || list.children.length >= 12) return;
  const row = template.content.firstElementChild.cloneNode(true);
  if (saved.id) row.dataset.sourceId = saved.id;
  if (saved.secretSaved) row.dataset.secretSaved = 'true';
  if (source.key === 'USENET_EXTRA_SERVERS' && saved.priority === undefined && Object.keys(saved).length) saved = {...saved, priority: saved.backupOnly ? 1 : 0};
  for (const input of row.querySelectorAll('[data-source-field]')) {
    const field = input.dataset.sourceField;
    if (field === source.secret) {
      input.placeholder = saved.secretSaved ? 'Saved · enter to replace' : (field === 'apiKey' ? 'API key or Saved · enter to replace' : '');
      input.required = !saved.secretSaved;
    } else if (field in saved) {
      if (input.type === 'checkbox') input.checked = saved[field];
      else input.value = saved[field];
    }
  }

  if (source.key === 'USENET_EXTRA_INDEXERS') {
    const urlInput = row.querySelector('[data-source-field="url"]');
    const keyInput = row.querySelector('[data-source-field="apiKey"]');
    const nameEls = row.querySelectorAll('[data-indexer-name], [data-indexer-legend]');
    const statusBadge = row.querySelector('[data-indexer-status]');
    const feedbackEl = row.querySelector('[data-indexer-feedback]');
    const testBtn = row.querySelector('[data-test-indexer]');

    const updateName = () => {
      const detected = detectIndexerName(urlInput?.value?.trim() || '');
      nameEls.forEach(el => { el.textContent = detected; });
    };
    updateName();
    urlInput?.addEventListener('input', updateName);
    urlInput?.addEventListener('change', updateName);

    if (testBtn) {
      testBtn.addEventListener('click', async (e) => {
        e.preventDefault();
        const url = urlInput?.value?.trim() || '';
        if (!url) {
          notify('Enter an NZB indexer base address first.', true);
          urlInput?.focus();
          return;
        }
        let keyVal = keyInput?.value?.trim() || '';
        const isSecretSaved = saved.secretSaved || row.dataset.secretSaved === 'true';
        if (!keyVal && isSecretSaved) {
          keyVal = 'saved';
        }
        if (!keyVal) {
          notify('Enter an API key for this NZB indexer.', true);
          keyInput?.focus();
          return;
        }

        testBtn.disabled = true;
        const origText = testBtn.textContent;
        testBtn.textContent = 'Testing…';
        if (statusBadge) {
          statusBadge.style.display = 'inline-block';
          statusBadge.textContent = 'TESTING…';
          statusBadge.style.color = 'var(--text-muted)';
        }
        if (feedbackEl) {
          feedbackEl.style.display = 'block';
          feedbackEl.textContent = 'Connecting to indexer…';
          feedbackEl.style.color = 'var(--text-muted)';
        }

        try {
          const payload = {
            provider: 'nzb',
            url: url,
            key: keyVal
          };
          if (row.dataset.sourceId) payload.id = row.dataset.sourceId;
          const res = await api('/api/test-provider', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
          });
          const isValid = res.status === 'valid' || res.status === 'ok';
          const indexerName = detectIndexerName(url);
          const detailMsg = res.detail || (isValid ? 'Verified successfully' : 'Validation failed');
          if (statusBadge) {
            statusBadge.style.display = 'inline-block';
            statusBadge.textContent = isValid ? 'VALID' : 'INVALID';
            statusBadge.style.color = isValid ? 'var(--green)' : 'var(--red)';
          }
          if (feedbackEl) {
            feedbackEl.style.display = 'block';
            feedbackEl.textContent = detailMsg;
            feedbackEl.style.color = isValid ? 'var(--green)' : 'var(--red)';
          }
          notify(isValid ? `✓ ${indexerName} valid: ${detailMsg}` : `✗ ${indexerName}: ${detailMsg}`, !isValid);
        } catch (err) {
          const indexerName = detectIndexerName(url);
          if (statusBadge) {
            statusBadge.style.display = 'inline-block';
            statusBadge.textContent = 'ERROR';
            statusBadge.style.color = 'var(--red)';
          }
          if (feedbackEl) {
            feedbackEl.style.display = 'block';
            feedbackEl.textContent = err.message;
            feedbackEl.style.color = 'var(--red)';
          }
          notify(`${indexerName} test failed: ${err.message}`, true);
        } finally {
          testBtn.disabled = false;
          testBtn.textContent = origText;
        }
      });
    }
  }

  row.querySelector('[data-remove-source]').addEventListener('click', () => {
    row.remove();
    document.getElementById(source.add).disabled = false;
    setFormDirty(true);
  });
  compactUsenetSource(row, source, saved);
  list.append(row);
  document.getElementById(source.add).disabled = list.children.length >= 12;
  return row;
}

function compactPrimaryUsenet(settings) {
  if (!document.querySelector || !document.createElement) return;
  const card = document.querySelector('.usenet-primary-card');
  if (!card) return;
  let wrapper = card.querySelector('.primary-source-editor');
  if (wrapper) {
    wrapper.dataset.secretSaved = settings.USENET_PASSWORD_SAVED ? 'true' : 'false';
    wrapper._compactSource?.updateSummary();
    return;
  }
  const grid = card.querySelector(':scope > .field-grid');
  if (!grid) return;
  wrapper = document.createElement('div');
  wrapper.className = 'usenet-source-row primary-source-editor';
  wrapper.dataset.secretSaved = settings.USENET_PASSWORD_SAVED ? 'true' : 'false';
  grid.before(wrapper);
  wrapper.append(grid);
  for (const [id, field] of [['usenet-host','host'], ['usenet-port','port'], ['usenet-user','username'], ['usenet-pass','password'], ['usenet-connections','connections'], ['usenet-priority','priority'], ['usenet-tls','tls']]) {
    const input = document.getElementById(id);
    if (input) input.dataset.sourceField = field;
  }
  wrapper._compactSource = compactUsenetSource(wrapper, extraUsenetSources[0], settings.USENET_HOST ? {host:settings.USENET_HOST, secretSaved:!!settings.USENET_PASSWORD_SAVED} : {});
}

function loadExtraUsenetSources(settings) {
  compactPrimaryUsenet(settings);
  for (const source of extraUsenetSources) {
    document.getElementById(source.list)?.replaceChildren();
    const button = document.getElementById(source.add);
    if (button) button.disabled = false;
    if (source.key === 'USENET_EXTRA_INDEXERS') {
      const extraRows = settings[source.key] || [];
      if (settings.NZB_INDEXER_URL) {
        const primaryUrl = settings.NZB_INDEXER_URL.trim();
        const hasNzbKey = Boolean(
          settings.NZB_INDEXER_URL_SAVED ||
          (typeof savedKeys !== 'undefined' && savedKeys.has('NZB_INDEXER_API_KEY')) ||
          (settings.configuredKeys && settings.configuredKeys.includes('NZB_INDEXER_API_KEY'))
        );
        addUsenetSource(source, { url: primaryUrl, secretSaved: hasNzbKey });
        for (const row of extraRows) {
          if (row.url && row.url.trim().toLowerCase() === primaryUrl.toLowerCase()) continue;
          addUsenetSource(source, row);
        }
      } else {
        for (const row of extraRows) addUsenetSource(source, row);
      }
    } else {
      for (const row of settings[source.key] || []) addUsenetSource(source, row);
    }
  }
}

function readExtraUsenetSources(payload) {
  for (const source of extraUsenetSources) {
    const list = document.getElementById(source.list);
    if (!list) continue;
    if (source.key === 'USENET_EXTRA_INDEXERS') {
      const rows = Array.from(list.children);
      if (rows.length === 0) {
        payload.NZB_INDEXER_URL = '';
        payload.NZB_INDEXER_API_KEY = '';
        if (typeof savedKeys !== 'undefined') savedKeys.delete('NZB_INDEXER_API_KEY');
        const hiddenKeyInput = document.getElementById('NZB_INDEXER_API_KEY');
        if (hiddenKeyInput) hiddenKeyInput.value = '';
        const hiddenUrlInput = document.getElementById('nzb-indexer-url');
        if (hiddenUrlInput) hiddenUrlInput.value = '';
        payload.USENET_EXTRA_INDEXERS = [];
      } else {
        const serializeExtraRow = row => {
          const values = row.dataset.sourceId ? { id: row.dataset.sourceId } : {};
          for (const input of row.querySelectorAll('[data-source-field]')) {
            const field = input.dataset.sourceField;
            const val = input.value ? input.value.trim() : '';
            if (field === 'apiKey' && !val) continue;
            values[field] = val;
          }
          return values;
        };
        const row0 = rows[0];
        const url0 = row0.querySelector('[data-source-field="url"]')?.value?.trim() || '';
        const key0 = row0.querySelector('[data-source-field="apiKey"]')?.value?.trim() || '';
        const isRow0Saved = row0.dataset.secretSaved === 'true';
        const promotedExtraWithSavedKey = Boolean(row0.dataset.sourceId && isRow0Saved && !key0);
        const hiddenUrlInput = document.getElementById('nzb-indexer-url');
        const hiddenKeyInput = document.getElementById('NZB_INDEXER_API_KEY');

        if (promotedExtraWithSavedKey) {
          payload.NZB_INDEXER_URL = '';
          payload.NZB_INDEXER_API_KEY = '';
          if (typeof savedKeys !== 'undefined') savedKeys.delete('NZB_INDEXER_API_KEY');
          if (hiddenUrlInput) hiddenUrlInput.value = '';
          if (hiddenKeyInput) hiddenKeyInput.value = '';
          payload.USENET_EXTRA_INDEXERS = rows.map(serializeExtraRow);
        } else {
          payload.NZB_INDEXER_URL = url0;
          if (hiddenUrlInput) hiddenUrlInput.value = url0;

          if (key0) {
            payload.NZB_INDEXER_API_KEY = key0;
            if (hiddenKeyInput) hiddenKeyInput.value = key0;
          } else if (isRow0Saved) {
            if (typeof savedKeys !== 'undefined') savedKeys.add('NZB_INDEXER_API_KEY');
            if (hiddenKeyInput) hiddenKeyInput.value = '';
          } else {
            payload.NZB_INDEXER_API_KEY = '';
            if (typeof savedKeys !== 'undefined') savedKeys.delete('NZB_INDEXER_API_KEY');
            if (hiddenKeyInput) hiddenKeyInput.value = '';
          }

          payload.USENET_EXTRA_INDEXERS = rows.slice(1).map(serializeExtraRow);
        }
      }
    } else {
      payload[source.key] = Array.from(list.children, row => {
        const values = row.dataset.sourceId ? { id: row.dataset.sourceId } : {};
        for (const input of row.querySelectorAll('[data-source-field]')) {
          const field = input.dataset.sourceField;
          const preserveCredential = source.key === 'USENET_EXTRA_SERVERS' && (field === 'username' || field === 'password');
          const val = input.type === 'checkbox' ? input.checked : (preserveCredential ? input.value : (input.value ? input.value.trim() : ''));
          if (field === source.secret && !val) continue;
          values[field] = val;
        }
        return values;
      });
    }
  }
}

for (const source of extraUsenetSources) {
  document.getElementById(source.add)?.addEventListener('click', () => {
    const row = addUsenetSource(source);
    row?.querySelector('input')?.focus();
    if (row) setFormDirty(true);
  });
}

let settingsEditRevision = 0;
let settingsLoadSequence = 0;
let setupSaveInFlight = false;
let easynewsPasswordSaved = false;
let easynewsPasswordCleared = false;
let cfTunnelTokenCleared = false;
let liveTvXtreamPasswordSaved = false;

const STACK_TUNING_FIELD_DEFS = [
  { id: 'zilean-batch-size', key: 'ZILEAN_BATCH_SIZE', default: '5000' },
  { id: 'zilean-threads', key: 'ZILEAN_THREADS', default: '2' },
  { id: 'zilean-gc-server', key: 'ZILEAN_GC_SERVER', type: 'select', default: '0', readEnv: env => (env.ZILEAN_GC_SERVER === '1' ? '1' : '0') },
  { id: 'zilean-scrape-schedule', key: 'ZILEAN_SCRAPE_SCHEDULE', default: '0 6 * * *' },
  { id: 'stack-tz', key: 'TZ', default: 'UTC' },
  { id: 'scraper-timeout-ms', key: 'SCRAPER_TIMEOUT_MS', default: '3000' },
  { id: 'builtin-default-zilean-timeout', key: 'BUILTIN_DEFAULT_ZILEAN_TIMEOUT', default: '5000' },
  { id: 'lumiere-search-result-limit', key: 'LUMIERE_SEARCH_RESULT_LIMIT', default: '12' },
  { id: 'lumiere-search-timeout-ms', key: 'LUMIERE_SEARCH_TIMEOUT_MS', default: '5000' },
  { id: 'lumiere-search-ttl-seconds', key: 'LUMIERE_SEARCH_TTL_SECONDS', default: '86400' },
  { id: 'etl-poll-interval', key: 'ETL_POLL_INTERVAL', default: '12h' },
  { id: 'etl-rebuild-window', key: 'ETL_REBUILD_WINDOW', default: '03:00-05:00' },
  { id: 'zilean-cpu-limit', key: 'ZILEAN_CPU_LIMIT', default: '1.0' },
  { id: 'zilean-cpu-shares', key: 'ZILEAN_CPU_SHARES', default: '256' },
  { id: 'zilean-use-lucene', key: 'ZILEAN_USE_LUCENE', type: 'select', default: 'false', readEnv: env => (env.ZILEAN_USE_LUCENE === 'true' ? 'true' : 'false') },
  { id: 'lumiere-suggest-timeout-ms', key: 'LUMIERE_SUGGEST_TIMEOUT_MS', default: '1500' },
  { id: 'watchdog-interval', key: 'WATCHDOG_INTERVAL', default: '60' },
  { id: 'backup-keep-last', key: 'BACKUP_KEEP_LAST', type: 'select', default: '7' },
];

const MEM_LIMIT_FIELD_DEFS = [
  { id: 'zilean-mem-limit', key: 'ZILEAN_MEM_LIMIT', type: 'select', default: '3072m' },
  { id: 'flaresolverr-mem-limit', key: 'FLARESOLVERR_MEM_LIMIT', type: 'select', default: '2048m' },
  { id: 'aiometadata-mem-limit', key: 'AIOMETADATA_MEM_LIMIT', type: 'select', default: '512m' },
  { id: 'aiostreams-mem-limit', key: 'AIOSTREAMS_MEM_LIMIT', type: 'select', default: '1024m' },
  { id: 'postgres-mem-limit', key: 'POSTGRES_MEM_LIMIT', type: 'select', default: '1024m' },
  { id: 'pictorium-mem-limit', key: 'PICTORIUM_MEM_LIMIT', type: 'select', default: '512m' },
  { id: 'prowlarr-mem-limit', key: 'PROWLARR_MEM_LIMIT', type: 'select', default: '384m' },
  { id: 'bttrsubs-mem-limit', key: 'BTTRSUBS_MEM_LIMIT', type: 'select', default: '256m' },
  { id: 'yomi-mem-limit', key: 'YOMI_MEM_LIMIT', type: 'select', default: '256m' },
  { id: 'lumiere-mem-limit', key: 'LUMIERE_MEM_LIMIT', type: 'select', default: '512m' },
  { id: 'redis-mem-limit', key: 'REDIS_MEM_LIMIT', type: 'select', default: '256m' },
];

const MEM_LIMIT_PRESETS = {
  auto: {
    ZILEAN_MEM_LIMIT: '3072m',
    FLARESOLVERR_MEM_LIMIT: '2048m',
    AIOMETADATA_MEM_LIMIT: '512m',
    AIOSTREAMS_MEM_LIMIT: '1024m',
    POSTGRES_MEM_LIMIT: '1024m',
    PICTORIUM_MEM_LIMIT: '512m',
    PROWLARR_MEM_LIMIT: '384m',
    BTTRSUBS_MEM_LIMIT: '256m',
    YOMI_MEM_LIMIT: '256m',
    LUMIERE_MEM_LIMIT: '512m',
    REDIS_MEM_LIMIT: '256m',
  },
  '4gb': {
    ZILEAN_MEM_LIMIT: '1024m',
    FLARESOLVERR_MEM_LIMIT: '768m',
    AIOMETADATA_MEM_LIMIT: '256m',
    AIOSTREAMS_MEM_LIMIT: '512m',
    POSTGRES_MEM_LIMIT: '512m',
    PICTORIUM_MEM_LIMIT: '256m',
    PROWLARR_MEM_LIMIT: '256m',
    BTTRSUBS_MEM_LIMIT: '128m',
    YOMI_MEM_LIMIT: '128m',
    LUMIERE_MEM_LIMIT: '256m',
    REDIS_MEM_LIMIT: '128m',
  },
  '8gb': {
    ZILEAN_MEM_LIMIT: '2048m',
    FLARESOLVERR_MEM_LIMIT: '1536m',
    AIOMETADATA_MEM_LIMIT: '512m',
    AIOSTREAMS_MEM_LIMIT: '1024m',
    POSTGRES_MEM_LIMIT: '768m',
    PICTORIUM_MEM_LIMIT: '384m',
    PROWLARR_MEM_LIMIT: '384m',
    BTTRSUBS_MEM_LIMIT: '256m',
    YOMI_MEM_LIMIT: '256m',
    LUMIERE_MEM_LIMIT: '512m',
    REDIS_MEM_LIMIT: '256m',
  },
  '16gb': {
    ZILEAN_MEM_LIMIT: '4096m',
    FLARESOLVERR_MEM_LIMIT: '2048m',
    AIOMETADATA_MEM_LIMIT: '1024m',
    AIOSTREAMS_MEM_LIMIT: '1536m',
    POSTGRES_MEM_LIMIT: '1536m',
    PICTORIUM_MEM_LIMIT: '768m',
    PROWLARR_MEM_LIMIT: '512m',
    BTTRSUBS_MEM_LIMIT: '384m',
    YOMI_MEM_LIMIT: '384m',
    LUMIERE_MEM_LIMIT: '768m',
    REDIS_MEM_LIMIT: '384m',
  },
};

const SETUP_ENV_FIELD_DEFS = [
  { id: 'enable-torrentio', key: 'ENABLE_TORRENTIO', type: 'bool', default: 'true' },
  {
    id: 'enable-dmm',
    key: 'ENABLE_DMM',
    type: 'bool',
    default: 'true',
    readEnv: env => !['false', '0'].includes(String(env.ENABLE_DMM ?? 'true').toLowerCase()),
  },
  {
    id: 'zilean-pause-scraping',
    key: 'ZILEAN_ENABLE_SCRAPING',
    type: 'inv-bool',
    default: 'true',
    readEnv: env => ['false', '0'].includes(String(env.ZILEAN_ENABLE_SCRAPING || env.ENABLE_DMM || 'true').toLowerCase()),
  },
  { id: 'enable-remuxdb', key: 'ENABLE_REMUXDB', type: 'bool', default: 'true' },
  { id: 'aio-precache-next-episode', key: 'AIO_PRECACHE_NEXT_EPISODE', type: 'bool', default: 'false' },
  { id: 'aio-precache-failover', key: 'AIO_PRECACHE_FAILOVER', type: 'bool', default: 'false' },
  { id: 'live-tv-enabled', key: 'AIO_LIVE_TV_ENABLED', type: 'bool', default: 'false' },
  { id: 'usenet-par2-rebuild', key: 'USENET_PAR2_REBUILD', type: 'bool', default: 'false' },
  { id: 'aio-auto-remove-downloads', key: 'AIO_AUTO_REMOVE_DOWNLOADS', type: 'bool', default: 'false' },
  { id: 'aio-preload-streams', key: 'AIO_PRELOAD_STREAMS', type: 'bool', default: 'false' },
  { id: 'aio-autoplay-method', key: 'AIO_AUTOPLAY_METHOD', type: 'select', default: 'matchingFile', allowed: ['off', 'matchingFile', 'matchingIndex', 'firstFile'] },
  { id: 'aio-are-you-still-there', key: 'AIO_ARE_YOU_STILL_THERE', type: 'bool', default: 'false' },
  { id: 'aio-ayst-episodes', key: 'AIO_AYST_EPISODES', default: '3' },
  { id: 'transcoder-hwaccel', key: 'TRANSCODER_HWACCEL', type: 'select', default: 'auto', allowed: ['auto', 'vaapi', 'qsv', 'nvenc', 'none'] },
  { id: 'transcoder-preferred-lang', key: 'TRANSCODER_PREFERRED_LANG', default: 'eng,en' },
  { id: 'transcoder-max-bitrate', key: 'TRANSCODER_MAX_BITRATE', type: 'select', default: '', allowed: ['', '12M', '8M', '5M', '3M'] },
  { id: 'transcoder-max-height', key: 'TRANSCODER_MAX_HEIGHT', type: 'select', default: '0', allowed: ['0', '1080', '720'] },
  { id: 'aio-ayst-cooldown-minutes', key: 'AIO_AYST_COOLDOWN_MINUTES', default: '60' },
  { id: 'aio-result-limit-global', key: 'AIO_RESULT_LIMIT_GLOBAL', default: '' },
  { id: 'aio-result-limit-resolution', key: 'AIO_RESULT_LIMIT_RESOLUTION', default: '' },
  { id: 'aio-preferred-resolution', key: 'AIO_PREFERRED_RESOLUTION', type: 'select', default: '2160p', allowed: ['2160p', '1440p', '1080p', '720p'] },
  { id: 'jellyfin-enabled', key: 'JELLYFIN_ENABLED', type: 'bool', default: 'true' },
  { id: 'jellyfin-pin-sign-in', key: 'JELLYFIN_PIN_SIGN_IN', type: 'bool', default: 'true' },
  { id: 'media-info-probe', key: 'MEDIA_INFO_PROBE', type: 'bool', default: 'false' },
  { id: 'media-info-probe-on', key: 'MEDIA_INFO_PROBE_ON', default: 'stremio,jellyfin,library' },
  { id: 'cache-warmup-on-startup', key: 'CACHE_WARMUP_ON_STARTUP', type: 'bool', default: 'false' },
  { id: 'stream-cache-ttl', key: 'STREAM_CACHE_TTL', default: '1800' },
  { id: 'pipeline-cache-ttl', key: 'PIPELINE_CACHE_TTL', default: '1800' },
  { id: 'pictorium-quality-source', key: 'PICTORIUM_QUALITY_SOURCE', default: 'justwatch' },
  { id: 'lumiere-suggest-enabled', key: 'LUMIERE_SUGGEST_ENABLED', type: 'bool', default: 'false' },
  { id: 'prowlarr-extra-indexers', key: 'PROWLARR_EXTRA_INDEXERS', default: '' },
  { id: 'flaresolverr-log-level', key: 'FLARESOLVERR_LOG_LEVEL', type: 'select', default: 'warn' },
  { id: 'bypassarr-http-probe-first', key: 'BYPASSARR_HTTP_PROBE_FIRST', type: 'bool', default: 'false' },
  { id: 'port-flaresolverr', key: 'PORT_FLARESOLVERR', default: '8191' },
  { id: 'yomi-base', key: 'JIKAN_API_BASE', type: 'select', default: 'https://api.tenrai.org/v4' },
  { id: 'yomi-indexer-enabled', key: 'YOMI_INDEXER_ENABLED', type: 'bool', default: 'false' },
  { id: 'yomi-public-url', key: 'YOMI_PUBLIC_URL', default: '' },
  { id: 'port-yomi', key: 'PORT_YOMI', default: '8001' },
  { id: 'port-anime-meta', key: 'PORT_ANIME_META', default: '7006' },
  { id: 'bttrsubs-public-url', key: 'BTTRSUBS_PUBLIC_URL', default: '' },
  { id: 'port-pictorium', key: 'PORT_PICTORIUM', default: '8090' },
  { id: 'aio-root-redirect-to-player', key: 'AIO_ROOT_REDIRECT_TO_PLAYER', type: 'bool', default: 'true' },
  ...STACK_TUNING_FIELD_DEFS,
];

function isValidMemLimit(value) {
  return /^\d+[mgMG]$/.test(String(value || '').trim());
}

function ensureSelectOption(selectEl, value) {
  if (!selectEl || !value || !selectEl.options) return;
  const exists = Array.from(selectEl.options).some(opt => opt.value === value);
  if (exists || typeof document?.createElement !== 'function') return;
  const opt = document.createElement('option');
  opt.value = value;
  opt.textContent = value;
  selectEl.appendChild(opt);
}

function normalizeEnvFieldValue(def, env) {
  const source = env || {};
  if (typeof def.readEnv === 'function') return def.readEnv(source);
  if (def.type === 'bool') {
    return def.default === 'true' ? source[def.key] !== 'false' : source[def.key] === 'true';
  }
  const raw = source[def.key];
  if (def.allowed) {
    return def.allowed.includes(raw) ? raw : def.default;
  }
  return raw || def.default;
}

function applyEnvFieldDefs(defs, env) {
  for (const def of defs) {
    const el = document.getElementById(def.id);
    if (!el) continue;
    const val = normalizeEnvFieldValue(def, env);
    if (def.type === 'bool' || def.type === 'inv-bool') {
      el.checked = Boolean(val);
    } else {
      const strVal = String(val);
      if (def.type === 'select') ensureSelectOption(el, strVal);
      el.value = strVal;
    }
  }
}

function collectEnvFieldDefs(defs) {
  const out = {};
  for (const def of defs) {
    const el = document.getElementById(def.id);
    if (def.type === 'bool') {
      out[def.key] = el?.checked ? 'true' : 'false';
    } else if (def.type === 'inv-bool') {
      out[def.key] = el?.checked ? 'false' : 'true';
    } else if (def.type === 'select') {
      out[def.key] = el?.value || def.default;
    } else {
      out[def.key] = el?.value?.trim() || def.default;
    }
  }
  return out;
}

function areEnvFieldDefsDirty(defs, env) {
  const current = collectEnvFieldDefs(defs);
  const source = env || {};
  return defs.some(def => {
    const expected = def.type === 'select' && typeof def.readEnv === 'function'
      ? def.readEnv(source)
      : String(source[def.key] || def.default);
    return current[def.key] !== expected;
  });
}

function applyMemLimitPreset(presetName) {
  const preset = MEM_LIMIT_PRESETS[presetName];
  if (!preset) return null;
  applyEnvFieldDefs(MEM_LIMIT_FIELD_DEFS, preset);
  for (const btn of (document.querySelectorAll ? document.querySelectorAll('.mem-preset-btn[data-mem-preset]') : [])) {
    const active = btn.dataset?.memPreset === presetName;
    btn.classList?.toggle?.('is-active', active);
    if (typeof btn.setAttribute === 'function') btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  }
  const statusEl = document.getElementById('mem-limits-status');
  if (statusEl) statusEl.textContent = `Applied ${presetName.toUpperCase()} preset — click Save memory limits to persist.`;
  return { ...preset };
}

function getMemLimitsPayload() {
  return collectEnvFieldDefs(MEM_LIMIT_FIELD_DEFS);
}

function migrateLegacyComposeProfilesValue(raw) {
  const parts = String(raw || '')
    .split('#', 1)[0]
    .split(',')
    .map(p => p.trim().replace(/^["']|["']$/g, '').toLowerCase())
    .filter(Boolean)
    .map(p => (p === 'scrapers' ? 'core' : (p === 'anime-db' ? 'anime' : p)));
  const unique = new Set(parts);
  return {
    AIO_ANIME_REPLICAS: (unique.has('anime') || unique.has('all')) ? '1' : '0',
    AIO_TUNNEL_REPLICAS: unique.has('tunnel') ? '1' : '0',
  };
}

function isAnimeReplicasActive(raw) {
  const cleaned = String(raw ?? '0').trim().toLowerCase();
  if (cleaned === 'true' || cleaned === 'yes' || cleaned === 'on') return true;
  const num = Number.parseInt(cleaned, 10);
  return Number.isFinite(num) && num >= 1;
}

function syncAnimeControlsState() {
  const replicasInput = document.getElementById('aio-anime-replicas');
  const templateSelect = document.getElementById('aiometadata-template');
  const sourcesToggle = document.getElementById('enable-anime-sources');
  const masterToggle = document.getElementById('enable-anime-support');
  const card = document.getElementById('anime-section-card');
  const statusPill = document.getElementById('anime-status-pill');
  const profileBadge = document.getElementById('anime-profile-badge');
  const catalogBadge = document.getElementById('anime-catalog-badge');
  const sourcesBadge = document.getElementById('anime-sources-badge');
  const syncNote = document.getElementById('anime-profile-sync-note');

  const replicasVal = replicasInput ? (isAnimeReplicasActive(replicasInput.value) ? '1' : '0') : '0';
  const profileOn = replicasVal === '1';
  const templateVal = templateSelect?.value || '';
  // The checkboxes show the EFFECTIVE anime state (see
  // animeSourcesDisplayOn): the template is authoritative for Tamtaro
  // variants, the flag for other templates. Write it back to the sources
  // checkbox too, so all anime checkboxes agree — a flag-only click
  // against a Tamtaro template cannot change the presets (the template
  // wins in the builder), so the toggle that switches the template is
  // the way to change it.
  const sourcesOn = animeSourcesDisplayOn(templateVal, sourcesToggle?.checked ? 'true' : 'false');
  if (sourcesToggle) sourcesToggle.checked = sourcesOn;
  const catalogAnimeOn = templateVal.includes('with-anime');
  const enabled = profileOn || sourcesOn;

  if (masterToggle) masterToggle.checked = enabled;
  if (card?.dataset) card.dataset.animeEnabled = enabled ? 'true' : 'false';

  if (statusPill) {
    statusPill.textContent = enabled
      ? (profileOn ? 'Enabled · +~256 MiB RAM' : 'Partial · Catalogs/Sources only')
      : 'Off · Saves ~256 MiB RAM';
    if (statusPill.dataset) statusPill.dataset.state = enabled ? (profileOn ? 'ready' : 'partial') : 'off';
  }
  if (profileBadge) {
    profileBadge.textContent = profileOn ? 'Active' : 'Core only';
    if (profileBadge.dataset) profileBadge.dataset.state = profileOn ? 'on' : 'off';
  }
  if (catalogBadge) {
    catalogBadge.textContent = catalogAnimeOn ? 'With Anime' : 'Standard';
    if (catalogBadge.dataset) catalogBadge.dataset.state = catalogAnimeOn ? 'on' : 'off';
  }
  if (sourcesBadge) {
    sourcesBadge.textContent = sourcesOn ? 'Enabled' : 'Off';
    if (sourcesBadge.dataset) sourcesBadge.dataset.state = sourcesOn ? 'on' : 'off';
  }
  if (syncNote) {
    const savedAnime = isAnimeReplicasActive(cachedEnv?.AIO_ANIME_REPLICAS || '0') ? '1' : '0';
    syncNote.hidden = !cachedEnv || savedAnime === replicasVal;
  }
}

function applyAnimeExperienceToggle(enabled) {
  const on = Boolean(enabled);
  const replicasInput = document.getElementById('aio-anime-replicas');
  if (replicasInput) replicasInput.value = on ? '1' : '0';
  const templateSelect = document.getElementById('aiometadata-template');
  if (templateSelect) {
    templateSelect.value = on ? 'tamtaro-aiometadata-with-anime.json' : 'tamtaro-aiometadata-without-anime.json';
    if (typeof updateTemplateDisplay === 'function') updateTemplateDisplay();
    if (typeof syncAnimeControlsState === 'function') syncAnimeControlsState();
  }
  const sourcesToggle = document.getElementById('enable-anime-sources');
  if (sourcesToggle) sourcesToggle.checked = on;

  syncAnimeControlsState();
  if (typeof setFormDirty === 'function') setFormDirty(true);
  if (typeof renderQuickSettingsState === 'function') renderQuickSettingsState();
}

async function loadSettings(options) {
  const {expectedEditRevision = settingsEditRevision, ...requestOptions} = options || {};
  if (expectedEditRevision !== settingsEditRevision) return false;
  const sequence = ++settingsLoadSequence;
  const env = await api('/api/env', requestOptions);
  // An older response must not replace edits or a newer settings response.
  if (expectedEditRevision !== settingsEditRevision || sequence !== settingsLoadSequence) return false;
  const passwordField = document.getElementById('stack-admin-password');
  if (passwordField) passwordField.value = '';
  cachedEnv = env;
  if (typeof window !== 'undefined') window.cachedEnv = env;
  const schedSelect = document.getElementById('backup-schedule-select');
  if (schedSelect && env.BACKUP_SCHEDULE) schedSelect.value = env.BACKUP_SCHEDULE;
  if (typeof renderUsenetBackboneWarnings === 'function') renderUsenetBackboneWarnings(env);
  // Populate simple settings & per-service memory limits from shared tables.
  applyEnvFieldDefs(SETUP_ENV_FIELD_DEFS, env);
  applyEnvFieldDefs(MEM_LIMIT_FIELD_DEFS, env);
  // Secret-bearing URLs and Xtream username never travel back to the page:
  // a SAVED flag keeps the field blank until the user enters a replacement.
  for (const [id, savedKey, placeholder] of [
    ['torrentio-url', 'TORRENTIO_URL_SAVED', 'Saved · paste to replace'],
    ['live-tv-m3u-url', 'AIO_LIVE_TV_M3U_URL_SAVED', 'Saved · paste to replace'],
    ['live-tv-xmltv-url', 'AIO_LIVE_TV_XMLTV_URL_SAVED', 'Saved · paste to replace'],
    ['live-tv-xtream-username', 'AIO_LIVE_TV_XTREAM_USERNAME_SAVED', 'Saved · enter to replace'],
  ]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.value = '';
    if (env[savedKey]) {
      el.placeholder = placeholder;
      if (el.dataset) el.dataset.saved = 'true';
    } else if (el.dataset) {
      delete el.dataset.saved;
    }
  }
  // Dynamic catalog preset list: populate the template select from
  // /api/templates so new templates appear without an HTML edit.
  try {
    const tplData = await api('/api/templates');
    if (expectedEditRevision !== settingsEditRevision || sequence !== settingsLoadSequence) return false;
    const tplSelect = document.getElementById('aiometadata-template');
    if (tplSelect && Array.isArray(tplData?.templates) && tplData.templates.length) {
      const currentTpl = tplSelect.value;
      tplSelect.innerHTML = '';
      for (const tpl of tplData.templates) {
        const opt = document.createElement('option');
        opt.value = tpl.name;
        opt.textContent = tpl.name;
        tplSelect.appendChild(opt);
      }
      if (currentTpl && Array.from(tplSelect.options || []).some((o) => o.value === currentTpl)) {
        tplSelect.value = currentTpl;
      }
    }
  } catch (_) {}
  const animeReplicasEl = document.getElementById('aio-anime-replicas');
  if (animeReplicasEl) {
    const legacyKey = 'COMPOSE_' + 'PROFILES';
    const rawAnime = env.AIO_ANIME_REPLICAS !== undefined
      ? env.AIO_ANIME_REPLICAS
      : (env[legacyKey] ? migrateLegacyComposeProfilesValue(env[legacyKey]).AIO_ANIME_REPLICAS : '0');
    animeReplicasEl.value = isAnimeReplicasActive(rawAnime) ? '1' : '0';
  }
  const liveTvXtreamServerEl = document.getElementById('live-tv-xtream-server');
  if (liveTvXtreamServerEl) liveTvXtreamServerEl.value = env.AIO_LIVE_TV_XTREAM_SERVER || '';
  liveTvXtreamPasswordSaved = !!env.AIO_LIVE_TV_XTREAM_PASSWORD_SAVED;
  const liveTvXtreamPassEl = document.getElementById('live-tv-xtream-password');
  if (liveTvXtreamPassEl) {
    liveTvXtreamPassEl.value = '';
    liveTvXtreamPassEl.placeholder = liveTvXtreamPasswordSaved ? 'Saved · enter to replace' : 'Xtream password';
    if (liveTvXtreamPassEl.dataset) {
      if (liveTvXtreamPasswordSaved) liveTvXtreamPassEl.dataset.saved = 'true';
      else delete liveTvXtreamPassEl.dataset.saved;
    }
  }
  const liveTvXtreamSavedEl = document.getElementById('live-tv-xtream-pass-saved');
  if (liveTvXtreamSavedEl) {
    liveTvXtreamSavedEl.textContent = liveTvXtreamPasswordSaved ? 'SAVED' : '';
    liveTvXtreamSavedEl.hidden = !liveTvXtreamPasswordSaved;
  }
  if (typeof syncLiveTvFields === 'function') syncLiveTvFields();
  // The checkboxes show the EFFECTIVE anime state, not the flag alone
  // (see animeSourcesDisplayOn): a default install has flag false +
  // the with-anime template, so the flag alone reads off while the
  // presets are on.
  document.getElementById('enable-anime-sources').checked = animeSourcesDisplayOn(env.AIOMETADATA_TEMPLATE, env.ENABLE_ANIME_SOURCES);
  document.getElementById('enable-usenet').checked = env.USENET_ENABLED === 'true';
  for(const [id,key] of [['usenet-host','USENET_HOST'],['usenet-port','USENET_PORT'],['usenet-user','USENET_USER'],['usenet-connections','USENET_CONNECTIONS'],['usenet-priority','USENET_PRIORITY'],['nzb-indexer-url','NZB_INDEXER_URL']])document.getElementById(id).value=env[key]||'';
  document.getElementById('usenet-tls').checked=env.USENET_SSL!=='false';
  const usenetPriorityInput = document.getElementById('usenet-priority');
  if (usenetPriorityInput) usenetPriorityInput.value = env.USENET_PRIORITY ?? '0';
  usenetPasswordSaved=!!env.USENET_PASSWORD_SAVED;
  const usenetPassEl = document.getElementById('usenet-pass');
  if (usenetPassEl) {
    usenetPassEl.value = '';
    usenetPassEl.placeholder = usenetPasswordSaved ? 'Saved · enter to replace' : 'Usenet password';
    if (usenetPassEl.dataset) {
      if (usenetPasswordSaved) usenetPassEl.dataset.saved = 'true';
      else delete usenetPassEl.dataset.saved;
    }
  }
  const usenetSavedEl = document.getElementById('usenet-pass-saved');
  if (usenetSavedEl) {
    usenetSavedEl.textContent = usenetPasswordSaved ? 'SAVED' : '';
    usenetSavedEl.hidden = !usenetPasswordSaved;
  }
  savedKeys.clear();
  for (const key of env.configuredKeys || []) savedKeys.add(key);
  if (env.OPENSUBTITLES_API_KEY_SAVED) savedKeys.add('OPENSUBTITLES_API_KEY');
  if (env.BTTRSUBS_MANIFEST_URL_SAVED) savedKeys.add('BTTRSUBS_MANIFEST_URL');
  const easynewsUserEl = document.getElementById('easynews-user');
  if (easynewsUserEl) easynewsUserEl.value = env.EASYNEWS_USER || '';
  easynewsPasswordSaved = Boolean(env.EASYNEWS_PASSWORD_SAVED || savedKeys.has('EASYNEWS_PASSWORD'));
  easynewsPasswordCleared = false;
  cfTunnelTokenCleared = false;
  const easynewsPassEl = document.getElementById('easynews-pass');
  if (easynewsPassEl) {
    easynewsPassEl.value = '';
    easynewsPassEl.placeholder = easynewsPasswordSaved ? 'Saved · enter to replace' : 'Easynews password';
    if (easynewsPassEl.dataset) {
      if (easynewsPasswordSaved) easynewsPassEl.dataset.saved = 'true';
      else delete easynewsPassEl.dataset.saved;
    }
  }
  const easynewsSavedEl = document.getElementById('easynews-pass-saved');
  if (easynewsSavedEl) {
    easynewsSavedEl.textContent = easynewsPasswordSaved ? 'SAVED' : '';
    easynewsSavedEl.hidden = !easynewsPasswordSaved;
  }
  const easynewsRemoveEl = document.getElementById('easynews-pass-remove');
  if (easynewsRemoveEl) easynewsRemoveEl.hidden = !easynewsPasswordSaved;
  if (typeof loadExtraUsenetSources === 'function') loadExtraUsenetSources(env);
  for (const key of savedKeys) {
    const input = document.getElementById(key);
    if (input) {
      input.closest('label').hidden = false;
    }
  }
  const modeVal = env.STREAMING_MODE || (env.USENET_ENABLED === 'true' && !providers.some(([k]) => savedKeys.has(k) || env[k]) ? 'usenet' : (env.USENET_ENABLED === 'true' ? 'hybrid' : 'debrid'));
  if (typeof setStreamingMode === 'function') setStreamingMode(modeVal);
  const detectedServer = new URL(location.origin);
  detectedServer.port = (env.ports && env.ports.aiostreams) || env.PORT_AIOSTREAMS || '3001';
  const defaultBase = detectedServer.origin;
  const baseUrl = !env.BASE_URL || env.BASE_URL.includes('yourdomain.com') ? defaultBase : env.BASE_URL;
  const baseUrlEl = document.getElementById('base-url');
  if (baseUrlEl) baseUrlEl.value = baseUrl;
  if (typeof window !== 'undefined' && window.portalAddress) window.portalAddress.refresh(env);

  const proxyUrlEl = document.getElementById('proxy-url');
  if (proxyUrlEl) {
    proxyUrlEl.value = baseUrl || (typeof window !== 'undefined' && window.location ? window.location.origin : '');
  }
  if (typeof updateGuidePlayerPreview === 'function') updateGuidePlayerPreview();

  const cfTokenInput = document.getElementById('cf-tunnel-token');
  if (cfTokenInput) {
    cfTokenInput.value = '';
    cfTokenInput.placeholder = env.CLOUDFLARE_TUNNEL_TOKEN_SAVED
      ? 'Saved · enter to replace'
      : 'eyJhIjoi... (paste token from Cloudflare Zero Trust)';
    if (cfTokenInput.dataset) {
      if (env.CLOUDFLARE_TUNNEL_TOKEN_SAVED) cfTokenInput.dataset.saved = 'true';
      else delete cfTokenInput.dataset.saved;
    }
  }
  const cfTokenSavedEl = document.getElementById('cf-tunnel-token-saved');
  if (cfTokenSavedEl) {
    cfTokenSavedEl.textContent = env.CLOUDFLARE_TUNNEL_TOKEN_SAVED ? 'SAVED' : '';
    cfTokenSavedEl.hidden = !env.CLOUDFLARE_TUNNEL_TOKEN_SAVED;
  }
  const cfTokenRemoveEl = document.getElementById('cf-tunnel-token-remove');
  if (cfTokenRemoveEl) cfTokenRemoveEl.hidden = !env.CLOUDFLARE_TUNNEL_TOKEN_SAVED;

  const cfOriginInput = document.getElementById('cf-origin-target');
  if (cfOriginInput) {
    cfOriginInput.value = env.CLOUDFLARE_ORIGIN_URL || '';
  }
  const cfOriginPreset = document.getElementById('cf-origin-preset');
  if (cfOriginPreset && env.CLOUDFLARE_ORIGIN_URL) {
    const hasOption = Array.from(cfOriginPreset.options || []).some(opt => opt.value === env.CLOUDFLARE_ORIGIN_URL);
    cfOriginPreset.value = hasOption ? env.CLOUDFLARE_ORIGIN_URL : 'custom';
  }

  const cfZoneInput = document.getElementById('cf-zone-id');
  if (cfZoneInput && env.CLOUDFLARE_ZONE_ID) {
    cfZoneInput.value = env.CLOUDFLARE_ZONE_ID;
  }

  const cfApiInput = document.getElementById('cf-api-token');
  if (cfApiInput) {
    cfApiInput.value = '';
    cfApiInput.placeholder = env.CLOUDFLARE_API_TOKEN_SAVED
      ? 'Saved · enter to replace'
      : 'Cloudflare API Token with Zone.DNS:Edit permissions';
    if (cfApiInput.dataset) {
      if (env.CLOUDFLARE_API_TOKEN_SAVED) cfApiInput.dataset.saved = 'true';
      else delete cfApiInput.dataset.saved;
    }
  }
  const cfApiSavedEl = document.getElementById('cf-api-token-saved');
  if (cfApiSavedEl) {
    cfApiSavedEl.textContent = env.CLOUDFLARE_API_TOKEN_SAVED ? 'SAVED' : '';
    cfApiSavedEl.hidden = !env.CLOUDFLARE_API_TOKEN_SAVED;
  }

  if (env.CLOUDFLARE_TUNNEL_TOKEN_SAVED && env.CLOUDFLARE_TUNNEL_METADATA && env.CLOUDFLARE_TUNNEL_METADATA.valid) {
    const metaBox = document.getElementById('cf-token-meta-preview');
    const metaText = document.getElementById('cf-token-meta-text');
    if (metaBox && metaText) {
      metaText.textContent = `Tunnel ID: ${env.CLOUDFLARE_TUNNEL_METADATA.tunnel_id} · CNAME Target: ${env.CLOUDFLARE_TUNNEL_METADATA.cname_target}`;
      metaBox.style.display = 'block';
    }
    const cnameCard = document.getElementById('cf-cname-guide-card');
    const cnameTargetEl = document.getElementById('cf-cname-target');
    if (cnameCard) {
      cnameCard.style.display = 'block';
      if (cnameTargetEl) {
        cnameTargetEl.textContent = env.CLOUDFLARE_TUNNEL_METADATA.cname_target || `${env.CLOUDFLARE_TUNNEL_METADATA.tunnel_id}.cfargotunnel.com`;
      }
    }
  }

  const isLocal = !baseUrl || baseUrl.includes('localhost') || baseUrl.includes('127.0.0.1') || baseUrl.includes('192.168.') || baseUrl.includes('10.') || /^https?:\/\/(172\.(1[6-9]|2[0-9]|3[0-1])\.|[^\/:]+\.(local|internal|lan|home\.arpa))/.test(baseUrl);
  if (typeof setAccessScope === 'function') setAccessScope(isLocal ? 'local' : 'remote');
  if (typeof refreshCloudflareStatus === 'function') {
    refreshCloudflareStatus().catch(() => {});
  }

  const aiomInput = document.getElementById('aiometadata-host');
  if (aiomInput) {
    if (env.AIOMETADATA_HOST && !env.AIOMETADATA_HOST.includes('yourdomain.com')) {
      aiomInput.value = env.AIOMETADATA_HOST;
    } else {
      aiomInput.value = deriveAiometaHost(baseUrl);
    }
  }

  const templateSelect = document.getElementById('aiometadata-template');
  if (templateSelect && env.AIOMETADATA_TEMPLATE) {
    if (typeof ensureTemplateOption === 'function') {
      const templateLabel = env.AIOMETADATA_TEMPLATE === 'usenet-only.json'
        ? 'Usenet only (base profile)'
        : env.AIOMETADATA_TEMPLATE;
      ensureTemplateOption(env.AIOMETADATA_TEMPLATE, templateLabel);
    }
    templateSelect.value = env.AIOMETADATA_TEMPLATE;
  }
  const webhookInput = document.getElementById('discord-webhook-url');
  if (webhookInput && env.DISCORD_WEBHOOK_URL) {
    webhookInput.value = env.DISCORD_WEBHOOK_URL;
  }
  if (typeof updateTemplateDisplay === 'function') updateTemplateDisplay();
  if (typeof syncAnimeControlsState === 'function') syncAnimeControlsState();

  for (const [key] of fields) {
    const saved = savedKeys.has(key);
    const input = document.getElementById(key);
    if (input) {
      input.value = '';
      input.placeholder = saved ? 'Saved · enter to replace' : key.endsWith('_URL') ? 'Paste configured manifest URL' : 'Paste API key';
      if (input.dataset) {
        if (saved) input.dataset.saved = 'true';
        else delete input.dataset.saved;
      }
    }
    const savedEl = document.getElementById(`${key}-saved`);
    if (savedEl) {
      savedEl.textContent = saved ? 'SAVED' : '';
      savedEl.hidden = !saved;
    }
    const removeEl = document.getElementById(`${key}-remove`);
    if (removeEl) removeEl.hidden = !saved;
    const testEl = document.getElementById(`${key}-test`);
    if (testEl) testEl.hidden = !(saved && supportsSavedKeyValidation(key));
  }
  if (typeof setFormDirty === 'function') setFormDirty(false);
  if (typeof renderQuickSettingsState === 'function') renderQuickSettingsState();
  if (typeof renderZileanScrapingStatus === 'function') renderZileanScrapingStatus();
  return true;
}

function setHubCardStatus(id, state, label) {
  const badge = document.getElementById(id);
  if (!badge) return;
  if (badge.dataset) badge.dataset.state = state;
  badge.textContent = label;
}

let cachedManifestInfo = null;
let manifestLoaded = false;
async function loadManifest() {
  const info = await api('/api/manifest-info');
  cachedManifestInfo = info;
    manifestLoaded = true;
  const aioPort = (cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
  const aioBase = info.baseUrl || `${location.protocol}//${location.hostname}:${aioPort}`;
  const serverUrl = info.jellyfinServer || `${aioBase}/jellyfin`;
  const jfDisplay = document.getElementById('jellyfin-server-url-display');
  if (jfDisplay) {
    jfDisplay.textContent = serverUrl;
    if (jfDisplay.dataset) jfDisplay.dataset.populated = info.directManifest || info.jellyfinServer ? 'true' : 'false';
  }
  const webdavDisplay = document.getElementById('webdav-url');
  if (webdavDisplay) {
    webdavDisplay.textContent = `${aioBase}/webdav`;
    if (webdavDisplay.dataset) webdavDisplay.dataset.populated = info.directManifest ? 'true' : 'false';
  }
  const customization = document.getElementById('addon-customization');
  const cfgAio = document.getElementById('configure-aiostreams');
  const dashAio = document.getElementById('aiostreams-dashboard');
  const cfgAiom = document.getElementById('configure-aiometadata');

  const safeUrl = (value, allowRelative = true) => {
    if (typeof safeHttpUrl === 'function') return safeHttpUrl(value, allowRelative);
    if (typeof value !== 'string') return null;
    const trimmed = value.trim();
    if (!trimmed) return null;
    const isAbs = /^https?:\/\//i.test(trimmed);
    if (!isAbs && (!allowRelative || trimmed.startsWith('//') || /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed))) return null;
    try {
      const base = typeof location !== 'undefined' && /^https?:\/\//i.test(location.origin || '') ? location.origin : 'http://localhost';
      const parsed = new URL(trimmed, base);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
      return isAbs ? parsed.href : (parsed.pathname + parsed.search + parsed.hash);
    } catch (_) { return null; }
  };
  const safeCfgAio = safeUrl(info.aiostreamsConfigure);
  const safeDashAio = safeUrl(info.aiostreamsDashboard);
  const safeCfgAiom = safeUrl(info.aiometadataConfigure);
  if (cfgAio && safeCfgAio) cfgAio.href = safeCfgAio;
  if (dashAio && safeDashAio) dashAio.href = safeDashAio;
  if (cfgAiom && safeCfgAiom) cfgAiom.href = safeCfgAiom;
  if (customization && (safeCfgAio || safeCfgAiom)) {
    customization.hidden = false;
  }
  const safeDirectManifest = safeUrl(info.aliasManifest || info.directManifest);
  if (info.directManifest && safeDirectManifest) {
    currentManifest = safeDirectManifest;
    const manifestEl = document.getElementById('manifest-url');
    if (manifestEl) {
      manifestEl.textContent = currentManifest;
      if (manifestEl.dataset) manifestEl.dataset.populated = 'true';
    }
    setHubCardStatus('hub-status-aiostreams', 'ready', 'Ready');
    const copyBtn = document.getElementById('copy-manifest');
    if (copyBtn) copyBtn.disabled = false;
    const install = document.getElementById('install-stremio');
    if (install) {
      install.href = currentManifest.replace(/^https?:/, 'stremio:');
      install.classList.remove('disabled');
    }
    const installAioWeb = document.getElementById('install-aiostreams-web');
    if (installAioWeb) {
      installAioWeb.href = `https://web.aiostreams.org/#/server/add?serverUrl=${encodeURIComponent(serverUrl)}`;
    }
    const aioPort = (cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
    const playerUrl = safeUrl(info.jellyfinWebPlayer) || `${location.protocol}//${location.hostname}:${aioPort}/jellyfin/web/`;
    const launchEmbedded = document.getElementById('btn-launch-embedded-player');
    if (launchEmbedded) {
      launchEmbedded.href = playerUrl;
    }
    const aioPlayer = document.getElementById('aiostreams-player-action');
    if (aioPlayer) {
      aioPlayer.href = playerUrl;
      aioPlayer.style.display = 'block';
    }
    const hubPlayer = document.getElementById('hub-open-web-player');
    if (hubPlayer) {
      hubPlayer.href = playerUrl;
      hubPlayer.style.display = 'inline-flex';
    }
    const topbarPlayer = document.getElementById('topbar-open-player');
    if (topbarPlayer) {
      topbarPlayer.href = playerUrl;
      topbarPlayer.style.display = 'inline-flex';
    }
    const topbarCopy = document.getElementById('topbar-copy-manifest');
    if (topbarCopy) {
      topbarCopy.style.display = currentManifest ? 'inline-flex' : 'none';
    }
  } else {
    setHubCardStatus('hub-status-aiostreams', 'pending', 'Pending setup');
  }
  if (info.jellyfinEnabled === false) {
    setHubCardStatus('hub-status-mediaserver', info.directManifest ? 'partial' : 'off', info.directManifest ? 'WebDAV only' : 'Jellyfin off');
  } else if (info.directManifest || info.jellyfinServer) {
    setHubCardStatus('hub-status-mediaserver', 'ready', 'Ready');
  } else {
    setHubCardStatus('hub-status-mediaserver', 'pending', 'Pending setup');
  }
  const uuidSpan = document.getElementById('aiom-active-uuid');
  const profileBadge = document.getElementById('aiom-profile-badge');
  const profileId = info.aiometadataProfileUuid;
  if (uuidSpan) uuidSpan.textContent = profileId ? profileId.slice(0, 8) + '…' : 'unavailable';
  if (profileBadge) profileBadge.style.color = profileId ? 'var(--green)' : 'var(--text-muted)';
  if (safeCfgAiom) {
    const quickLink = document.getElementById('quick-configure-aiometa');
    if (quickLink) quickLink.href = safeCfgAiom;
  }
  const safeAiomManifest = safeUrl(info.aiometadataManifest);
  if (safeAiomManifest) {
    currentAiometaManifest = safeAiomManifest;
    setHubCardStatus('hub-status-aiometadata', 'ready', 'Ready');
    const tracking = document.getElementById('connect-tracking');
    const setupTracking = document.getElementById('setup-connect-tracking');
    if (safeCfgAiom) {
      if (tracking) {
        tracking.href = safeCfgAiom;
        tracking.classList.remove('disabled');
      }
      if (setupTracking) {
        setupTracking.href = safeCfgAiom;
        setupTracking.classList.remove('disabled');
      }
    }
    const aiomCode = document.getElementById('aiometa-manifest-url');
    if (aiomCode) {
      aiomCode.textContent = currentAiometaManifest;
      if (aiomCode.dataset) aiomCode.dataset.populated = 'true';
    }
    const copyAiom = document.getElementById('copy-aiometa-manifest');
    if (copyAiom) copyAiom.disabled = false;
    const installAiom = document.getElementById('install-aiometa-stremio');
    if (installAiom) {
      installAiom.href = currentAiometaManifest.replace(/^https?:/, 'stremio:');
      installAiom.classList.remove('disabled');
    }
  } else {
    setHubCardStatus('hub-status-aiometadata', 'pending', 'Pending setup');
  }
}

let activeElementBeforeFrameDialog = null;
let serviceViewerScroll = null;
let serviceViewerCloseTimer = null;
let serviceViewerCloseHandler = null;
let activeFrameOrigin = null;

function closeServiceViewer() {
  const dialog = document.getElementById('service-frame-modal');
  const iframe = document.getElementById('service-frame-iframe');
  if (!dialog || !dialog.open || dialog.classList?.contains?.('closing')) return;
  dialog.classList?.add?.('closing');
  const finishClosing = () => {
    if (serviceViewerCloseTimer) {
      clearTimeout(serviceViewerCloseTimer);
      serviceViewerCloseTimer = null;
    }
    if (serviceViewerCloseHandler) {
      dialog.removeEventListener('animationend', serviceViewerCloseHandler);
      serviceViewerCloseHandler = null;
    }
    if (!dialog.classList?.contains?.('closing')) return;
    dialog.classList?.remove?.('closing');
    if (dialog.open) dialog.close();
    if (iframe) iframe.src = 'about:blank';
    const hud = document.getElementById('player-stats-hud');
    if (hud) hud.style.display = 'none'; // HUD painter self-stops on next tick
    if (activeElementBeforeFrameDialog && activeElementBeforeFrameDialog.isConnected !== false && typeof activeElementBeforeFrameDialog.focus === 'function') {
      try { activeElementBeforeFrameDialog.focus({preventScroll: true}); } catch (_) {}
    }
    if (serviceViewerScroll) window.scrollTo(serviceViewerScroll);
    activeElementBeforeFrameDialog = null;
    serviceViewerScroll = null;
    activeFrameOrigin = null;
  };
  const onAnimationEnd = event => {
    if (event.target === dialog) finishClosing();
  };
  serviceViewerCloseHandler = onAnimationEnd;
  serviceViewerCloseTimer = setTimeout(finishClosing, 250);
  dialog.addEventListener('animationend', onAnimationEnd);
}
window.closeServiceViewer = closeServiceViewer;

function canEmbedService(value) {
  if (!value) return false;
  try {
    const url = new URL(value, location.origin);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return false;
    return url.origin === location.origin || url.protocol === 'https:' || (url.protocol === 'http:' && location.protocol === 'http:');
  } catch (_) {
    return false;
  }
}

function openServiceViewer(title, url, directUrl) {
  const resolveSafeUrl = (value) => {
    if (typeof safeHttpUrl === 'function') return safeHttpUrl(value);
    if (typeof value !== 'string') return null;
    const trimmed = value.trim();
    if (!trimmed || trimmed.startsWith('//') || trimmed.startsWith('\\\\') || trimmed.startsWith('/\\')) return null;
    if (!/^https?:\/\//i.test(trimmed) && /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) return null;
    try {
      const base = typeof location !== 'undefined' && /^https?:\/\//i.test(location.origin || '') ? location.origin : 'http://localhost';
      const parsed = new URL(trimmed, base);
      return (parsed.protocol === 'http:' || parsed.protocol === 'https:') ? trimmed : null;
    } catch (_) { return null; }
  };
  const safeUrl = resolveSafeUrl(url);
  if (!safeUrl) {
    if (typeof notify === 'function') notify('Blocked unsafe service URL.', true);
    return;
  }
  let effectiveUrl = safeUrl;
  let effectiveDirectUrl = resolveSafeUrl(directUrl);
  const isUnauthJellyfinWeb = (value) => typeof value === 'string' && /\/jellyfin(?:\/web)?\/?(?:[?#].*)?$/i.test(value);
  const appendSuffix = (baseUrl, sourceUrl) => {
    if (!baseUrl || !sourceUrl) return baseUrl;
    const match = sourceUrl.match(/([?#][\s\S]*)$/);
    if (!match || /[?#]/.test(baseUrl)) return baseUrl;
    return `${baseUrl}${match[1]}`;
  };
  const isWebPlayer = (title && title.toLowerCase().includes('player')) || /\/jellyfin(?:\/|$)/i.test(safeUrl);
  if (isWebPlayer && typeof cachedManifestInfo !== 'undefined' && cachedManifestInfo) {
    const authProxyUrl = resolveSafeUrl(cachedManifestInfo.jellyfinWebPlayerProxy);
    const authDirectUrl = resolveSafeUrl(cachedManifestInfo.jellyfinWebPlayer);
    const hasAuthProxy = authProxyUrl && !isUnauthJellyfinWeb(authProxyUrl);
    const hasAuthDirect = authDirectUrl && !isUnauthJellyfinWeb(authDirectUrl);
    if (isUnauthJellyfinWeb(effectiveUrl)) {
      const upgraded = hasAuthProxy ? authProxyUrl : (hasAuthDirect ? authDirectUrl : null);
      if (upgraded) effectiveUrl = appendSuffix(upgraded, effectiveUrl);
    }
    if (!effectiveDirectUrl || isUnauthJellyfinWeb(effectiveDirectUrl)) {
      const upgradedDirect = hasAuthDirect ? authDirectUrl : (hasAuthProxy ? authProxyUrl : null);
      if (upgradedDirect) effectiveDirectUrl = appendSuffix(upgradedDirect, effectiveDirectUrl || effectiveUrl);
    }
  }
  const manifestProxyOrigin = (typeof cachedManifestInfo !== 'undefined' && cachedManifestInfo?.proxyOrigin)
    ? resolveSafeUrl(cachedManifestInfo.proxyOrigin)
    : null;
  if (manifestProxyOrigin && effectiveUrl.startsWith('/') && !effectiveUrl.startsWith('//') && /^\/(?:service-proxy|jellyfin|stremio|u)(?:\/|$)/.test(effectiveUrl)) {
    effectiveUrl = `${manifestProxyOrigin.replace(/\/+$/, '')}${effectiveUrl}`;
  }
  const dialog = document.getElementById('service-frame-modal');
  const titleEl = document.getElementById('service-frame-title');
  const iframe = document.getElementById('service-frame-iframe');
  const external = document.getElementById('service-frame-external');
  const direct = document.getElementById('service-frame-direct');
  if (!dialog || !iframe || (typeof canEmbedService === 'function' && !canEmbedService(effectiveUrl))) {
    if (dialog && iframe && typeof notify === 'function') {
      notify('Opened in a new tab because this URL cannot be embedded safely on this origin.', false);
    }
    window.open(effectiveUrl, '_blank', 'noopener,noreferrer');
    return;
  }
  activeElementBeforeFrameDialog = document.activeElement;
  serviceViewerScroll = {left: window.scrollX, top: window.scrollY, behavior: 'instant'};
  if (titleEl) titleEl.textContent = title || 'Service Viewer';
  if (external) {
    external.href = effectiveUrl;
    external.rel = 'noopener noreferrer';
  }
  if (direct) {
    if (effectiveDirectUrl) {
      direct.href = effectiveDirectUrl;
      direct.rel = 'noopener noreferrer';
      direct.style.display = '';
      const hasSensitiveUrl = /\/(?:jellyfin|stremio)\/[^/?#]+/i.test(effectiveDirectUrl) || /[?#]/.test(effectiveDirectUrl);
      direct.title = hasSensitiveUrl
        ? `Open ${title || 'service'} directly on native host port`
        : `Open ${title || 'service'} directly on native host port (${effectiveDirectUrl})`;
    } else {
      direct.style.display = 'none';
    }
  }
  iframe.title = title || 'Embedded service';
  try {
    const base = typeof location !== 'undefined' && /^https?:\/\//i.test(location.origin || '') ? location.origin : 'http://localhost';
    activeFrameOrigin = new URL(effectiveUrl, base).origin;
  } catch (_) {
    activeFrameOrigin = null;
  }
  iframe.src = effectiveUrl;

  const playerHelper = document.getElementById('service-frame-player-helper');
  const toggleHudBtn = document.getElementById('btn-toggle-stats-hud');
  if (toggleHudBtn) toggleHudBtn.style.display = isWebPlayer ? '' : 'none';
  if (playerHelper) {
    playerHelper.style.display = isWebPlayer ? 'flex' : 'none';
    if (isWebPlayer) {
      const userEl = document.getElementById('player-helper-user');
      if (userEl) userEl.textContent = playerLoginIdentity() || 'Finish setup first';
    }
  }

  if (typeof serviceViewerCloseTimer !== 'undefined' && serviceViewerCloseTimer) {
    clearTimeout(serviceViewerCloseTimer);
    serviceViewerCloseTimer = null;
  }
  if (typeof serviceViewerCloseHandler !== 'undefined' && serviceViewerCloseHandler) {
    dialog.removeEventListener?.('animationend', serviceViewerCloseHandler);
    serviceViewerCloseHandler = null;
  }
  if (dialog.classList?.contains?.('closing')) {
    dialog.classList.remove('closing');
  }
  if (typeof dialog.showModal === 'function') {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.open = true;
  }
}
window.openServiceViewer = openServiceViewer;

function closeAnimatedDialog(dialogId, getActiveEl, clearActiveEl) {
  const dialog = document.getElementById(dialogId);
  if (!dialog || !dialog.open || dialog.classList?.contains?.('closing')) return;
  dialog.classList?.add?.('closing');
  const finish = () => {
    dialog.removeEventListener?.('animationend', onAnimationEnd);
    dialog.classList?.remove?.('closing');
    if (dialog.open) dialog.close();
    const prev = getActiveEl();
    if (prev && prev.isConnected !== false && typeof prev.focus === 'function') {
      try { prev.focus({ preventScroll: true }); } catch (_) {}
    }
    clearActiveEl();
  };
  const onAnimationEnd = (event) => {
    if (!event || event.target === dialog) finish();
  };
  dialog.addEventListener?.('animationend', onAnimationEnd);
  if (typeof setTimeout === 'function') {
    setTimeout(() => {
      if (dialog.classList?.contains?.('closing')) finish();
    }, 250);
  }
}

let activeElementBeforeDialog = null;

function closeLogDialog() {
  closeAnimatedDialog(
    'service-log-dialog',
    () => activeElementBeforeDialog,
    () => { activeElementBeforeDialog = null; }
  );
}
window.closeLogDialog = closeLogDialog;

let activeElementBeforeLumiereDialog = null;

function closeLumiereStatsDialog() {
  closeAnimatedDialog(
    'lumiere-stats-dialog',
    () => activeElementBeforeLumiereDialog,
    () => { activeElementBeforeLumiereDialog = null; }
  );
}
window.closeLumiereStatsDialog = closeLumiereStatsDialog;

function lumiereStatusLabel(stats) {
  if (stats.online === false || stats.phase === 'offline') return 'Offline · cached metrics only';
  if (stats.phase === 'idle') return stats.ready === true ? 'Ready (idle)' : 'Not ready (idle)';
  if (stats.phase) return `Reported phase: ${stats.phase}`;
  return stats.ready === true ? 'Ready' : 'Readiness not confirmed';
}

async function showLumiereStats() {
  const dialog = document.getElementById('lumiere-stats-dialog');
  const content = document.getElementById('lumiere-stats-content');
  if (!dialog || !content) return;
  activeElementBeforeLumiereDialog = document.activeElement;
  if (!dialog.open) {
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.open = true;
  }
  content.innerHTML = '<p style="color:var(--text-muted);padding:1rem;">Loading LumiereDB metrics…</p>';
  try {
    const res = await api('/api/lumiere/stats');
    if (!res || !res.success) throw new Error(res?.error || 'Failed to fetch stats');
    const metric = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value)) && Number(value) >= 0 ? Number(value).toLocaleString() : 'Not reported';
    const docCount = metric(res.docs);
    const epCount = metric(res.episodes);
    const peopleCount = metric(res.people);
    const nameCount = metric(res.names);
    const statusText = lumiereStatusLabel(res);
    const datasetDate = res.datasetDate || 'Not reported';
    const date = res.builtAt ? new Date(res.builtAt) : null;
    const builtAt = date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : 'Not reported';
    const genId = res.generationId || 'Not reported';
    const pollFmt = (v) => { if (!v) return 'Not reported'; const d = new Date(v); return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString(); };
    const lastPoll = pollFmt(res.lastPollAt);
    const nextPoll = pollFmt(res.nextPollAt);

    content.innerHTML = `
      <div class="lumiere-progress-card">
        <div class="lumiere-progress-header">
          <span>Index status: <strong>${escapeHtml(statusText)}</strong></span>
          <span>Progress percentage is not reported.</span>
        </div>
      </div>
      <div class="lumiere-stats-grid">
        <div class="lumiere-stat-box">
          <span class="lumiere-stat-num">${docCount}</span>
          <span class="lumiere-stat-lbl">Indexed Titles (Movies/Series)</span>
        </div>
        <div class="lumiere-stat-box">
          <span class="lumiere-stat-num">${epCount}</span>
          <span class="lumiere-stat-lbl">Episodes Mapped</span>
        </div>
        <div class="lumiere-stat-box">
          <span class="lumiere-stat-num">${peopleCount}</span>
          <span class="lumiere-stat-lbl">Cast &amp; Crew Indexed</span>
        </div>
        <div class="lumiere-stat-box">
          <span class="lumiere-stat-num">${nameCount}</span>
          <span class="lumiere-stat-lbl">Canonical Names</span>
        </div>
      </div>
      <div class="lumiere-details-list">
        <div class="lumiere-detail-row"><span>Index Status</span><strong>${escapeHtml(statusText)}</strong></div>
        <div class="lumiere-detail-row"><span>IMDb Snapshot Date</span><strong>${escapeHtml(datasetDate)}</strong></div>
        <div class="lumiere-detail-row"><span>Current Generation</span><code>${escapeHtml(genId)}</code></div>
        <div class="lumiere-detail-row"><span>Last Index Build</span><strong>${escapeHtml(builtAt)}</strong></div>
        <div class="lumiere-detail-row"><span>Last Poll</span><strong>${escapeHtml(lastPoll)}</strong></div>
        <div class="lumiere-detail-row"><span>Next Poll</span><strong>${escapeHtml(nextPoll)}</strong></div>
      </div>
    `;
  } catch (err) {
    content.innerHTML = `<p style="color:var(--red);padding:1rem;">Could not load stats: ${escapeHtml(err.message)}</p>`;
  }
}
window.showLumiereStats = showLumiereStats;

async function handleLumiereSandboxSearch(e) {
  if (e && typeof e.preventDefault === 'function') e.preventDefault();
  const input = document.getElementById('lumiere-test-input');
  const resultsEl = document.getElementById('lumiere-test-results');
  const btn = document.getElementById('btn-lumiere-test-search');
  if (!input || !resultsEl) return;
  const query = input.value.trim();
  if (!query) {
    resultsEl.innerHTML = '<span style="color:var(--text-muted);font-size:0.78rem;">Enter a movie or TV show title above to test query latency.</span>';
    return;
  }
  if (btn) btn.disabled = true;
  resultsEl.innerHTML = '<span style="color:var(--text-muted);font-size:0.78rem;">Searching Pebble LSM index…</span>';
  try {
    const res = await api(`/api/lumiere/search?q=${encodeURIComponent(query)}&limit=8`);
    if (!res || !res.success) throw new Error(res?.error || 'Search lookup failed');
    const items = Array.isArray(res.items) ? res.items.filter(item => item && typeof item === 'object') : [];
    if (!items.length) {
      resultsEl.innerHTML = `<span style="color:var(--text-muted);font-size:0.78rem;">No titles found for "${escapeHtml(query)}" (Latency: ${escapeHtml(res.latencyMs ?? 'unknown')}ms)</span>`;
      return;
    }
    const html = items.map(item => `
      <div class="lumiere-result-item">
        <div class="lumiere-result-main">
          <strong class="lumiere-result-title">${escapeHtml(item.title)}</strong>
          ${item.year ? `<span class="lumiere-result-year">(${escapeHtml(item.year)})</span>` : ''}
          <span class="lumiere-result-type">${escapeHtml(item.type || 'title')}</span>
        </div>
        <div class="lumiere-result-meta">
          ${/^tt\d+$/.test(item.imdbId) ? `<a href="https://www.imdb.com/title/${item.imdbId}/" target="_blank" rel="noopener noreferrer" class="lumiere-result-imdb">${item.imdbId}</a>` : '<span>IMDb link unavailable</span>'}
          <span class="lumiere-result-pop">★ ${escapeHtml(item.popularity ?? 'Not reported')}</span>
        </div>
      </div>
    `).join('');
    resultsEl.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:0.25rem 0.2rem 0.4rem;font-size:0.75rem;color:var(--text-muted);border-bottom:1px solid rgba(255,255,255,0.06);">
        <span>Found <strong>${escapeHtml(res.count ?? items.length)}</strong> matches</span>
        <span class="lumiere-latency-tag">⚡ ${escapeHtml(res.latencyMs ?? 'unknown')}ms</span>
      </div>
      ${html}
    `;
  } catch (err) {
    resultsEl.innerHTML = `<span style="color:var(--red);font-size:0.78rem;">Lookup error: ${escapeHtml(err.message)}</span>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}
window.handleLumiereSandboxSearch = handleLumiereSandboxSearch;
document.getElementById('lumiere-sandbox-form')?.addEventListener?.('submit', handleLumiereSandboxSearch);

let lumiereRebuildPending = false;

async function startLumiereRebuild(button, badge) {
  if (lumiereRebuildPending) {
    showToast('A LumiereDB rebuild is already being monitored.');
    return false;
  }
  lumiereRebuildPending = true;
  if (button) {
    button.disabled = true;
    button.setAttribute?.('aria-busy', 'true');
    button.textContent = 'Requesting rebuild…';
  }
  if (badge) {
    badge.textContent = 'Requesting rebuild…';
    if (badge.dataset) badge.dataset.state = 'busy';
  }
  try {
    let baseline = null;
    try { baseline = await api('/api/lumiere/stats'); } catch (_) {}
    const result = await api('/api/lumiere/rebuild', { method: 'POST' });
    if (!result?.success) throw new Error(result?.error || 'The rebuild request was not accepted.');
    showToast('LumiereDB rebuild request accepted. Waiting for completion evidence…');
    return await pollLumiereRebuildProgress(button, badge, baseline);
  } catch (error) {
    if (badge) {
      badge.textContent = 'Rebuild request failed';
      if (badge.dataset) badge.dataset.state = 'error';
    }
    showToast('Failed to request rebuild: ' + error.message);
    return false;
  } finally {
    lumiereRebuildPending = false;
    if (button) {
      button.disabled = false;
      button.removeAttribute?.('aria-busy');
      button.textContent = 'Rebuild index ↻';
    }
  }
}

function pollLumiereRebuildProgress(button, badge, baseline = null) {
  let attempts = 0;
  let observedActivity = false;
  const baselineGeneration = baseline?.success && baseline.online === true && typeof baseline.generationId === 'string' ? baseline.generationId : null;
  if (button) button.textContent = 'Waiting for rebuild…';
  if (badge) {
    badge.textContent = 'Waiting for rebuild…';
    if (badge.dataset) badge.dataset.state = 'busy';
  }
  return new Promise(resolve => {
    const poll = async () => {
      attempts++;
      try {
        const stats = await api('/api/lumiere/stats');
        if (stats?.success && stats.online === true) {
          if (['error', 'failed'].includes(stats.phase)) {
            if (badge) {
              badge.textContent = 'Index reports a failure; check logs';
              if (badge.dataset) badge.dataset.state = 'error';
            }
            showToast('LumiereDB reports a failure. Rebuild completion was not verified.');
            resolve(false);
            return;
          }
          const active = typeof stats.phase === 'string' && stats.phase && !['idle', 'offline', 'unknown'].includes(stats.phase);
          if (active) observedActivity = true;
          const changedGeneration = baselineGeneration && typeof stats.generationId === 'string' && stats.generationId && stats.generationId !== baselineGeneration;
          if (stats.phase === 'idle' && stats.ready === true && (changedGeneration || observedActivity)) {
            if (badge) {
              badge.textContent = 'Ready · rebuild completion observed';
              if (badge.dataset) badge.dataset.state = 'ok';
            }
            showToast('LumiereDB returned to ready after an observed index update.');
            resolve(true);
            return;
          }
          if (badge) {
            badge.textContent = active ? `Reported phase: ${stats.phase}` : 'Waiting for rebuild completion evidence…';
            if (badge.dataset) badge.dataset.state = 'busy';
          }
          if (button) button.textContent = active ? `Index: ${stats.phase}…` : 'Waiting for rebuild…';
        } else if (badge) {
          badge.textContent = 'Index unavailable · rebuild not verified';
          if (badge.dataset) badge.dataset.state = 'warn';
        }
      } catch (_) {
        if (badge) {
          badge.textContent = 'Status unavailable · rebuild not verified';
          if (badge.dataset) badge.dataset.state = 'warn';
        }
      }
      if (attempts >= 60) {
        if (badge) {
          badge.textContent = 'Rebuild completion not verified; check logs';
          if (badge.dataset) badge.dataset.state = 'warn';
        }
        showToast('Could not verify rebuild completion. It may still be running; check service logs before retrying.');
        resolve(false);
        return;
      }
      setTimeout(poll, 2500);
    };
    setTimeout(poll, 2500);
  });
}
window.pollLumiereRebuildProgress = pollLumiereRebuildProgress;

async function showContainerLogs(containerName) {
  const dialog = document.getElementById('service-log-dialog');
  const select = document.getElementById('logs-container-select');
  const output = document.getElementById('container-logs-output');
  const status = document.getElementById('service-log-status');
  const refresh = document.getElementById('btn-fetch-logs');
  const copy = document.getElementById('copy-service-logs');
  if (!dialog || !select || !output) return;

  if (containerName && Array.from(select.options).some(option => option.value === containerName)) {
    select.value = containerName;
  }
  const target = select.value || 'aiostreams';
  const label = select.selectedOptions?.[0]?.textContent || target;
  if (dialog.classList?.contains?.('closing')) {
    dialog.classList.remove('closing');
  }
  if (!dialog.open) {
    if (typeof activeElementBeforeDialog !== 'undefined' && typeof document !== 'undefined') {
      activeElementBeforeDialog = document.activeElement;
    }
    dialog.showModal();
    if (typeof setTimeout === 'function') {
      setTimeout(() => {
        try { select.focus?.(); } catch (_) {}
      }, 40);
    } else {
      try { select.focus?.(); } catch (_) {}
    }
  }
  const request = Symbol();
  showContainerLogs.pending = request;
  status.textContent = `Loading ${label} logs…`;
  output.textContent = '';
  refresh.disabled = true;
  copy.disabled = true;
  try {
    const result = await api(`/api/logs?container=${encodeURIComponent(target)}`);
    if (showContainerLogs.pending !== request) return;
    output.textContent = result.logs || 'No recent output.';
    output.scrollTop = output.scrollHeight;
    status.textContent = `Recent output for ${label}`;
    copy.disabled = !result.logs;
  } catch (error) {
    if (showContainerLogs.pending === request) status.textContent = `Could not load logs: ${error.message}`;
  } finally {
    if (showContainerLogs.pending === request) refresh.disabled = false;
  }
}

async function refreshServices() {
  const result = await api('/api/integrations');
  const integrations = Array.isArray(result?.integrations) ? result.integrations : [];
  const grid = document.getElementById('service-grid');
  if (grid) grid.replaceChildren();
  let onlineCount = 0;
  let attentionCount = 0;
  let disabledCount = 0;

  // Card-building helpers. Defined inside refreshServices so the vm
  // suites that extract this function carry them along (a top-level
  // helper would not be in the extracted context).
  const makeEl = (tag, className, opts = {}) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (opts.text !== undefined) node.textContent = opts.text;
    if (opts.title !== undefined) node.title = opts.title;
    if (opts.ariaLabel !== undefined) node.setAttribute?.('aria-label', opts.ariaLabel);
    if (opts.id !== undefined) node.id = opts.id;
    if (opts.dataset) for (const [k, v] of Object.entries(opts.dataset)) node.dataset[k] = v;
    return node;
  };
  // Action element (button or link) in a service card. Always stops
  // propagation so the card's own click handler does not also fire;
  // opts.onClick, if given, runs after that and receives (event, node).
  const safeServiceUrl = (value) => {
    if (typeof safeHttpUrl === 'function') return safeHttpUrl(value);
    if (typeof value !== 'string') return null;
    const trimmed = value.trim();
    if (!trimmed || trimmed.startsWith('//')) return null;
    if (!/^https?:\/\//i.test(trimmed) && /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) return null;
    try {
      const base = typeof location !== 'undefined' && /^https?:\/\//i.test(location.origin || '')
        ? location.origin
        : 'http://localhost';
      const parsed = new URL(trimmed, base);
      return (parsed.protocol === 'http:' || parsed.protocol === 'https:') ? trimmed : null;
    } catch (_) {
      return null;
    }
  };
  const makeAction = (tag, className, text, opts = {}) => {
    const node = makeEl(tag, className, { text, title: opts.title, ariaLabel: opts.ariaLabel });
    if (tag === 'button') node.type = 'button';
    if (opts.href !== undefined) {
      const hrefStr = String(opts.href);
      const safeHref = hrefStr.startsWith('#') ? hrefStr : safeServiceUrl(hrefStr);
      if (safeHref) node.href = safeHref;
    }
    if (opts.target !== undefined) node.target = opts.target;
    if (opts.rel !== undefined) node.rel = opts.rel;
    if (opts.disabled !== undefined) node.disabled = opts.disabled;
    if (opts.ariaBusy) node.setAttribute?.('aria-busy', 'true');
    node.addEventListener('click', (e) => {
      e.stopPropagation();
      if (opts.onClick) opts.onClick(e, node);
    });
    return node;
  };

  // Per-browser card fold memory (Easy grab): which service cards this
  // browser has folded, persisted in localStorage.
  const FOLD_STORAGE_KEY = 'aio-card-fold';
  const loadFoldPrefs = () => {
    try {
      const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(FOLD_STORAGE_KEY) : null;
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (_) { return {}; }
  };
  const saveFoldPrefs = (prefs) => {
    try {
      if (typeof localStorage !== 'undefined') localStorage.setItem(FOLD_STORAGE_KEY, JSON.stringify(prefs));
    } catch (_) {}
  };
  const foldPrefs = loadFoldPrefs();

  // Build one service card. Every service goes through this builder;
  // only the AIOStreams and LumiereDB extras differ, and those stay as
  // conditional blocks below because their structure (not just their
  // data) differs from the common card.
  const buildServiceCard = (service, serviceKey, statusMeta) => {
    const catalogEntry = getServiceCatalogEntry(service, serviceKey);

    const card = makeEl('div', 'service-card', { dataset: {
      serviceKey,
      serviceState: statusMeta.state,
      filterBucket: statusMeta.filterBucket,
      roleTone: catalogEntry.tone,
    } });
    serviceCardSnapshots.set(card, service);

    const icon = makeEl('span', 'service-icon', {
      dataset: { roleTone: catalogEntry.tone },
      text: (service.name || serviceKey).replace(/[^A-Z0-9]/g, '').slice(0, 2) || (service.name || serviceKey).slice(0, 2).toUpperCase(),
    });
    const identity = makeEl('div', 'service-card-identity');
    const titleRow = makeEl('div', 'service-card-title-row');
    const name = makeEl('strong', '', { text: service.name });
    const roleBadge = makeEl('span', 'service-role-badge', {
      dataset: { roleTone: catalogEntry.tone },
      text: catalogEntry.role,
    });
    const setupChip = makeEl('span', `service-setup-dot ${statusMeta.setupState || 'not-responding'}`, {
      dataset: { setupState: statusMeta.setupState || 'not-responding' },
      title: `Setup state: ${statusMeta.setupLabel || 'Not responding'}`,
      text: `● ${statusMeta.setupLabel || 'Not responding'}`,
    });
    const foldedInitially = foldPrefs[serviceKey] === true;
    if (foldedInitially) card.classList?.add?.('is-folded');
    const foldBtn = makeAction('button', 'service-fold-btn', foldedInitially ? '▸' : '▾', {
      title: foldedInitially ? 'Expand card' : 'Fold card',
      ariaLabel: `${foldedInitially ? 'Expand' : 'Fold'} ${service.name || serviceKey} card`,
      onClick: (e, node) => {
        card.classList.toggle('is-folded');
        const folded = card.classList.contains('is-folded');
        foldPrefs[serviceKey] = folded;
        saveFoldPrefs(foldPrefs);
        node.textContent = folded ? '▸' : '▾';
        node.title = folded ? 'Expand card' : 'Fold card';
        node.setAttribute?.('aria-expanded', String(!folded));
      },
    });
    foldBtn.setAttribute?.('aria-expanded', String(!foldedInitially));
    titleRow.append(name, roleBadge, setupChip, foldBtn);
    const desc = makeEl('small', 'service-card-desc', { text: catalogEntry.summary || service.group || 'Service' });
    identity.append(titleRow, desc);
    const status = makeEl('span', `service-state ${statusMeta.state}`, {
      title: statusMeta.title,
      ariaLabel: `${service.name}: ${statusMeta.label}. ${statusMeta.title}`,
    });
    setStatusPillElement(status, statusMeta);
    const topRow = makeEl('div', 'service-card-top');
    topRow.append(icon, identity, status);

    const body = makeEl('div', 'service-card-body');
    const actions = makeEl('div', 'service-card-actions');

    const serviceProxyOrigin = safeServiceUrl(result?.proxyOrigin || (typeof cachedManifestInfo !== 'undefined' ? cachedManifestInfo?.proxyOrigin : null));
    const rawProxyPath = (service.proxyUrl && typeof service.proxyUrl === 'string' && service.proxyUrl.startsWith('/') && !service.proxyUrl.startsWith('//') && serviceProxyOrigin)
      ? `${serviceProxyOrigin.replace(/\/+$/, '')}${service.proxyUrl}`
      : service.proxyUrl;
    const rawEmbedUrl = rawProxyPath || service.uiUrl;
    const embedUrl = safeServiceUrl(rawEmbedUrl);
    if (embedUrl && service.enabled !== false) {
      if (serviceKey === 'flaresolverr') {
        actions.append(makeAction('a', 'service-embed-btn service-open-btn', 'API :8191 ↗', {
          href: embedUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: 'Open Bypassarr stats',
          ariaLabel: 'Open Bypassarr stats in new tab',
        }));
        actions.append(makeAction('button', 'service-embed-btn', 'Quick Probe ⚡', {
          title: 'Test Bypassarr Cloudflare challenge solver',
          ariaLabel: 'Run Bypassarr quick probe',
          onClick: async (e, btn) => {
            btn.disabled = true;
            const prev = btn.textContent;
            btn.textContent = 'Probing…';
            try {
              const res = await api('/api/bypassarr/probe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
              notify(res.success ? `Bypassarr probe OK (HTTP ${res.httpStatus || 200}, ${res.elapsedMs} ms)` : `Bypassarr probe failed: ${res.message || res.error || 'unknown'}`, !res.success);
            } catch (err) {
              notify(`Bypassarr probe error: ${err.message}`, true);
            } finally {
              btn.disabled = false;
              btn.textContent = prev;
            }
          },
        }));
      } else if (service.infra) {
        actions.append(makeAction('a', 'service-embed-btn service-open-btn', 'API ↗', {
          href: embedUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: `Open ${service.name} API`,
          ariaLabel: `Open ${service.name} API in new tab`,
        }));
      } else if (canEmbedService(embedUrl)) {
        card.classList?.add?.('service-card-interactive');
        card.addEventListener?.('click', (e) => {
          if (!e.target?.closest?.('a') && !e.target?.closest?.('button')) {
            openServiceViewer(service.name, embedUrl, service.uiUrl);
          }
        });
        actions.append(makeAction('button', 'service-embed-btn service-open-btn', 'Open UI ⧉', {
          title: `Open ${service.name} dashboard`,
          ariaLabel: `Open ${service.name} UI`,
          onClick: () => openServiceViewer(service.name, embedUrl, service.uiUrl),
        }));
      } else {
        actions.append(makeAction('a', 'service-embed-btn service-open-btn', 'Open UI ↗', {
          href: embedUrl,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: `Open ${service.name} in new tab`,
          ariaLabel: `Open ${service.name} UI in new tab`,
        }));
      }
    }

    actions.append(makeAction('button', 'service-log-link', 'Logs', {
      title: `View logs for ${service.name}`,
      ariaLabel: `View ${service.name} logs`,
      onClick: () => showContainerLogs(serviceKey),
    }));

    if (RESTARTABLE_SERVICES.has(serviceKey) && service.enabled !== false) {
      const isRestarting = restartingServices.has(serviceKey);
      actions.append(makeAction('button', 'service-restart-btn', isRestarting ? 'Restarting…' : 'Restart ↻', {
        title: `Restart ${service.name} container`,
        ariaLabel: `Restart ${service.name}`,
        disabled: isRestarting,
        ariaBusy: isRestarting,
        onClick: (e, btn) => restartServiceCard(service, serviceKey, btn, card, status),
      }));
    }

    const quickSettingTarget = {
      AIOStreams: '#step-streaming-providers',
      AIOMetadata: '#step-addon-catalogs',
      Zilean: '#stack-tuning-panel'
    }[service.name];
    if (quickSettingTarget) {
      actions.append(makeAction('a', 'service-embed-btn', 'Quick settings ↗', {
        href: quickSettingTarget,
        ariaLabel: `Open ${service.name} quick settings`,
      }));
    }

    if (serviceKey === 'aiostreams' || service.host === 'aiostreams' || service.name === 'AIOStreams') {
      const aioPort = (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
      let aioOrigin = `${(typeof location !== 'undefined' && location.protocol === 'https:') ? 'https:' : 'http:'}//${location.hostname}:${aioPort}`;
      const safeUiUrl = safeServiceUrl(service.uiUrl);
      if (safeUiUrl) {
        try {
          aioOrigin = new URL(safeUiUrl, location.origin).origin;
        } catch (_) {}
      }
      const infoObj = typeof cachedManifestInfo !== 'undefined' ? cachedManifestInfo : null;
      const playerUrl = safeServiceUrl(infoObj?.jellyfinWebPlayer) || `${aioOrigin}/jellyfin/web/`;

      // Version badge: the AIOStreams version comes from /api/env via
      // cachedEnv. Settings may still be loading when services first
      // render, so fill it in once known (like the LumiereDB stats);
      // nothing is shown when no version is reported.
      const aioVersion = (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.AIOSTREAMS_VERSION) || '';
      const appendVersionBadge = (version, latest) => {
        if (!version) return;
        const updateAvail = Boolean(latest && latest !== version);
        titleRow.append(makeEl('span', updateAvail ? 'service-role-badge service-update-badge' : 'service-role-badge', {
          dataset: { roleTone: 'core' },
          text: updateAvail ? `v${version} · ↑ v${latest}` : `v${version}`,
          title: updateAvail
            ? `AIOStreams ${version} running — v${latest} is available upstream`
            : `AIOStreams ${version}`,
        }));
      };
      const aioLatest = (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.AIOSTREAMS_LATEST_VERSION) || '';
      appendVersionBadge(aioVersion, aioLatest);
      const configuredKeys = (typeof cachedEnv !== 'undefined' && cachedEnv && Array.isArray(cachedEnv.configuredKeys)) ? cachedEnv.configuredKeys.length : 0;
      if (configuredKeys) {
        body.append(makeEl('div', 'service-meta-stats', { text: `${configuredKeys} provider keys configured` }));
      }
      if (!aioVersion) {
        api('/api/env').then((env) => {
          const v = env && env.AIOSTREAMS_VERSION;
          if (v) appendVersionBadge(v, env && env.AIOSTREAMS_LATEST_VERSION);
        }).catch(() => {});
      }

      actions.append(makeAction('a', 'service-embed-btn', 'Player ↗', {
        href: playerUrl,
        target: '_blank',
        rel: 'noopener noreferrer',
        title: 'Open AIOStreams Web Player in new tab',
        ariaLabel: 'Open AIOStreams Web Player in new tab',
      }));
      actions.append(makeAction('button', 'service-log-link', 'Jellyfin URL ⧉', {
        title: 'Copy Jellyfin server URL for Infuse, Swiftfin, Findroid, Kodi, or AIOStreams app',
        ariaLabel: 'Copy Jellyfin server address',
        onClick: (e, btn) => {
          const latestInfo = typeof cachedManifestInfo !== 'undefined' ? cachedManifestInfo : infoObj;
          copyToClipboard(safeServiceUrl(latestInfo?.jellyfinServer) || `${latestInfo?.baseUrl || aioOrigin}/jellyfin`, 'Jellyfin server URL copied. Use in Infuse, Swiftfin, Findroid, Kodi, or AIOStreams app.', btn);
        },
      }));
      actions.append(makeAction('button', 'service-log-link', 'Re-push config ↻', {
        title: 'Rebuild the AIOStreams configuration from the saved settings and push it again, without rerunning full setup',
        ariaLabel: 'Re-push AIOStreams configuration',
        onClick: (e, btn) => repushAiostreamsConfig(btn),
      }));
    }

    if (serviceKey === 'lumiere-db' || service.host === 'lumiere-db' || service.name === 'LumiereDB') {
      const statsBadge = makeEl('div', 'service-meta-stats', { id: 'lumiere-card-stats', text: 'Checking index metrics…' });
      body.append(statsBadge);

      api('/api/lumiere/stats').then((res) => {
        if (res && res.success) {
          if (res.online === false || res.phase !== 'idle' || res.ready !== true) {
            statsBadge.textContent = lumiereStatusLabel(res);
          } else if (res.docs !== null && res.docs !== undefined) {
            const docStr = (typeof res.docs === 'number' && res.docs >= 1000) ? (res.docs / 1000).toFixed(1) + 'k' : (res.docs ?? '0');
            const epStr = (res.episodes !== null && res.episodes !== undefined && !isNaN(res.episodes))
              ? (res.episodes >= 1000000 ? (res.episodes / 1000000).toFixed(2) + 'M' : (res.episodes >= 1000 ? (res.episodes / 1000).toFixed(0) + 'k' : res.episodes))
              : 'unknown';
            statsBadge.textContent = `Index · ${docStr} titles · ${epStr} episodes`;
          } else {
            statsBadge.textContent = 'Index metrics not reported';
          }
        } else {
          statsBadge.textContent = 'Index metrics unavailable';
        }
      }).catch(() => {
        statsBadge.textContent = 'Index metrics unavailable';
      });

      actions.append(makeAction('button', 'service-embed-btn', 'Database stats ⓘ', {
        title: 'View detailed LumiereDB IMDb index statistics',
        ariaLabel: 'View LumiereDB database statistics',
        onClick: () => showLumiereStats(),
      }));
      actions.append(makeAction('button', 'service-embed-btn', 'Rebuild index ↻', {
        title: 'Trigger immediate IMDb dataset sync and index rebuild',
        ariaLabel: 'Rebuild LumiereDB search index',
        onClick: (e, btn) => startLumiereRebuild(btn, statsBadge),
      }));
    }

    if (serviceKey === 'cloudflared' && service.enabled !== false) {
      const tunnelAction = (action, label) => makeAction('button', 'service-log-link', label, {
        title: `${label} Cloudflare tunnel`,
        ariaLabel: `${label} Cloudflare tunnel`,
        onClick: async () => {
          try {
            const res = await api('/api/cloudflare/tunnel', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action }),
            });
            notify(res?.success ? `✓ Tunnel ${action}` : `Tunnel ${action} failed: ${res?.error || 'Unknown error'}`, !res?.success);
            if (typeof refreshCloudflareStatus === 'function') await refreshCloudflareStatus();
          } catch (err) {
            notify(`Could not ${action} tunnel: ${err.message}`, true);
          }
        },
      });
      actions.append(tunnelAction('start', 'Tunnel start'), tunnelAction('stop', 'Tunnel stop'), tunnelAction('restart', 'Tunnel restart'));
    }

    if (serviceKey === 'bttrsubs' || service.host === 'bttrsubs') {
      body.append(makeEl('div', 'service-meta-stats', {
        text: service.configured ? 'Configured · BttrSubs manifest URL saved' : 'Not configured · set BTTRSUBS_MANIFEST_URL',
      }));
    }

    if (serviceKey === 'zilean' || service.host === 'zilean' || service.name === 'Zilean') {
      body.append(makeEl('div', 'service-meta-stats', { dataset: { zileanBadge: 'true' }, text: 'Zilean status pending…' }));
    }

    if (serviceKey === 'yomi' || service.host === 'yomi') {
      const widget = makeEl('div', 'service-yomi-widget');
      const searchInput = makeEl('input', 'service-yomi-input');
      searchInput.type = 'text';
      searchInput.placeholder = 'Search anime on Yomi…';
      const searchOut = makeEl('div', 'service-meta-stats', { text: '' });
      const runYomiSearch = async () => {
        const q = searchInput.value.trim();
        if (!q) return;
        searchOut.textContent = 'Searching…';
        try {
          const res = await api(`/service-proxy/yomi/v4/anime?q=${encodeURIComponent(q)}`);
          const first = res?.data?.[0];
          searchOut.textContent = first ? `${first.title || 'Result'}${first.year ? ` (${first.year})` : ''}` : 'No results';
        } catch (_) {
          searchOut.textContent = 'Yomi search unavailable';
        }
      };
      const searchBtn = makeAction('button', 'service-log-link', 'Try', {
        title: 'Search Yomi',
        ariaLabel: 'Search Yomi',
        onClick: () => runYomiSearch(),
      });
      widget.append(searchInput, searchBtn, searchOut);
      body.append(widget);
    }

    const resourcesEl = makeEl('div', 'service-card-resources', { dataset: { resourcesFor: serviceKey } });
    resourcesEl.hidden = true;
    body.append(resourcesEl, actions);
    card.append(topRow, body);
    return card;
  };

  const flowEntries = [];
  for (const service of integrations) {
    const serviceKey = resolveServiceKey(service);
    const statusMeta = resolveServiceStatus(service, serviceKey);
    if (!service.infra) flowEntries.push({ service, serviceKey, statusMeta });
    if (statusMeta.filterBucket === 'online') onlineCount++;
    else if (statusMeta.filterBucket === 'attention') attentionCount++;
    else disabledCount++;
    const targetGrid = service.infra ? (document.getElementById('service-infra-grid') || grid) : grid;
    if (targetGrid) targetGrid.append(buildServiceCard(service, serviceKey, statusMeta));
  }

  // Request-flow strip (Easy AIOStreams pattern): headline plus one
  // dot per enabled service in chain order. Lives inside refreshServices
  // so the vm suites that extract this function carry it along.
  const strip = document.getElementById('service-status-strip');
  if (strip) {
    strip.replaceChildren?.();
    const chainOrder = ['aiostreams', 'aiometadata', 'prowlarr', 'zilean', 'lumiere-db', 'bttrsubs', 'pictorium', 'yomi'];
    const ordered = flowEntries
      .filter((entry) => entry.service.enabled !== false)
      .sort((a, b) => {
        const ia = chainOrder.indexOf(a.serviceKey);
        const ib = chainOrder.indexOf(b.serviceKey);
        return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      });
    const upCount = ordered.filter((entry) => entry.statusMeta.filterBucket === 'online').length;
    const attentionCount = ordered.length - upCount;
    const headline = ordered.length === 0
      ? 'No services enabled'
      : attentionCount === 0 ? 'All running'
      : upCount === 0 ? 'Stack down'
      : attentionCount === 1 ? '1 needs attention'
      : `${attentionCount} need attention`;
    strip.append(makeEl('span', 'service-flow-headline', { text: headline }));
    ordered.forEach((entry, index) => {
      if (index > 0) strip.append(makeEl('span', 'service-flow-arrow', { text: '→', ariaLabel: 'then' }));
      const node = makeEl('span', 'service-flow-node', {
        dataset: { serviceKey: entry.serviceKey, state: entry.statusMeta.filterBucket },
        title: `${entry.service.name}: ${entry.statusMeta.label}`,
        ariaLabel: `${entry.service.name}: ${entry.statusMeta.label}`,
      });
      node.append(makeEl('span', 'service-flow-dot'), makeEl('span', '', { text: entry.service.name }));
      strip.append(node);
    });
  }

  // Log alerts digest (Easy AIOStreams pattern): latest warning/error
  // lines across enabled services, one click away from the full log.
  try {
    if (typeof refreshLogAlerts === 'function') {
      Promise.resolve(refreshLogAlerts(flowEntries)).catch(() => {});
    }
  } catch (_) {}

  const active = integrations.filter(item => item.enabled !== false);
  const reachableCount = active.filter(item => resolveServiceStatus(item, resolveServiceKey(item)).filterBucket === 'online').length;
  const summaryEl = document.getElementById('services-summary');
  if (summaryEl) {
    summaryEl.textContent = `${reachableCount} of ${active.length} enabled services reachable · ${disabledCount} optional off`;
  }
  const healthState = active.length === 0 ? 'warn' : (reachableCount === active.length ? 'ok' : (reachableCount > 0 ? 'warn' : 'error'));
  const summaryDot = document.getElementById('services-summary-dot');
  if (summaryDot?.dataset) summaryDot.dataset.state = healthState;
  const onlinePill = document.getElementById('services-online-pill');
  if (onlinePill) {
    onlinePill.textContent = `${reachableCount}/${active.length} Online`;
    if (onlinePill.dataset) onlinePill.dataset.state = healthState;
  }

  const countAll = document.getElementById('filter-count-all');
  const countOnline = document.getElementById('filter-count-online');
  const countAttention = document.getElementById('filter-count-attention');
  if (countAll) countAll.textContent = String(integrations.length);
  if (countOnline) countOnline.textContent = String(onlineCount);
  if (countAttention) countAttention.textContent = String(attentionCount);
  applyServiceFilter(activeServiceFilter);
  try { if (typeof updateServiceCardResources === 'function') updateServiceCardResources(); } catch (_) {}

  const topbarHealth = document.getElementById('topbar-health-text');
  const topbarDot = document.getElementById('topbar-status-dot');
  if (topbarHealth) {
    topbarHealth.textContent = `${reachableCount}/${active.length} Online`;
  }
  if (topbarDot) {
    topbarDot.style.background = reachableCount === active.length ? 'var(--green)' : (reachableCount > 0 ? 'var(--amber)' : 'var(--red)');
  }

  const aioSvc = integrations.find(s => s.name === 'AIOStreams' || s.host === 'aiostreams');
  const info = typeof cachedManifestInfo !== 'undefined' ? cachedManifestInfo : null;
  const enabled = info?.jellyfinEnabled === true && info.uuid && aioSvc && aioSvc.enabled !== false;
  const aioAction = document.getElementById('aiostreams-player-action');
  const hubPlayer = document.getElementById('hub-open-web-player');
  const topbarPlayer = document.getElementById('topbar-open-player');
  const aioPort = (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
  const directPlayerUrl = safeServiceUrl(info?.jellyfinWebPlayer) || `${location.protocol}//${location.hostname}:${aioPort}/jellyfin/web/`;
  if (aioAction) {
    aioAction.style.display = enabled ? 'block' : 'none';
    if (enabled) {
      aioAction.href = directPlayerUrl;
      aioAction.textContent = 'Open AIOStreams Web Player ↗';
    }
  }
  if (hubPlayer) {
    hubPlayer.style.display = enabled ? 'inline-flex' : 'none';
    if (enabled) {
      hubPlayer.href = directPlayerUrl;
    }
  }
  if (topbarPlayer) {
    topbarPlayer.style.display = enabled ? 'inline-flex' : 'none';
    if (enabled) {
      topbarPlayer.href = directPlayerUrl;
    }
  }
  const launchEmbedded = document.getElementById('btn-launch-embedded-player');
  if (launchEmbedded) {
    launchEmbedded.href = directPlayerUrl;
  }
  const signInHelp = document.getElementById('player-sign-in-help');
  if (signInHelp) signInHelp.hidden = !enabled;
  const hosted = document.getElementById('install-aiostreams-web');
  if (hosted) {
    const baseUrlStr = String(info?.baseUrl || '');
    hosted.hidden = !enabled || !baseUrlStr.startsWith('https://');
    if (!hosted.hidden) {
      const serverUrl = baseUrlStr + '/jellyfin';
      hosted.href = `https://web.aiostreams.org/#/server/add?serverUrl=${encodeURIComponent(serverUrl)}`;
    }
  }

}

const LOG_ALERT_KEYS = new Set([
  'aiostreams', 'aiometadata', 'prowlarr', 'zilean', 'lumiere-db',
  'bttrsubs', 'pictorium', 'anime-meta', 'yomi',
  'flaresolverr', 'shared-postgres', 'shared-redis', 'portal',
  'controller', 'cloudflared',
]);
let logAlertsLastRun = 0;
let logAlertsDismissed = false;

async function refreshLogAlerts(flowEntries) {
  const card = document.getElementById('log-alerts-card');
  const list = document.getElementById('log-alerts-list');
  if (!card || !list || logAlertsDismissed || !Array.isArray(flowEntries)) return;
  const now = Date.now();
  if (logAlertsLastRun && now - logAlertsLastRun < 60000) return;
  logAlertsLastRun = now;
  const keys = [];
  const names = {};
  for (const entry of flowEntries) {
    if (!entry || entry.service?.enabled === false) continue;
    const key = entry.serviceKey;
    if (key && LOG_ALERT_KEYS.has(key) && !keys.includes(key)) {
      keys.push(key);
      names[key] = entry.service?.name || key;
    }
  }
  if (!keys.length) return;
  const results = await Promise.allSettled(
    keys.map((key) => api(`/api/logs?container=${encodeURIComponent(key)}&tail=200`))
  );
  if (logAlertsDismissed) return;
  const alertRe = /\b(error|err|warn|warning|fatal|panic|exception|failed|failure)\b/i;
  const noiseRe = /health[^\n]{0,40}(ok|pass|healthy|200)/i;
  const rows = [];
  results.forEach((result, index) => {
    if (result.status !== 'fulfilled') return;
    const text = result.value?.logs;
    if (typeof text !== 'string' || !text) return;
    const hits = text.split('\n').filter((line) => alertRe.test(line) && !noiseRe.test(line));
    const key = keys[index];
    for (const line of hits.slice(-3).reverse()) {
      rows.push({ key, name: names[key], line: line.trim().slice(0, 220) });
    }
  });
  list.replaceChildren?.();
  if (!rows.length) {
    card.hidden = true;
    return;
  }
  for (const row of rows.slice(0, 12)) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'log-alerts-row';
    const chip = document.createElement('span');
    chip.className = 'log-alerts-service';
    chip.textContent = row.name;
    const body = document.createElement('span');
    body.className = 'log-alerts-text';
    body.textContent = row.line;
    btn.append(chip, body);
    btn.addEventListener('click', () => {
      if (typeof showContainerLogs === 'function') showContainerLogs(row.key);
    });
    list.append(btn);
  }
  const count = document.getElementById('log-alerts-count');
  if (count) count.textContent = `${rows.length} line${rows.length === 1 ? '' : 's'} in recent logs — tap one to open that service's log`;
  card.hidden = false;
  const clear = document.getElementById('log-alerts-clear');
  if (clear && !clear.dataset?.wired) {
    if (clear.dataset) clear.dataset.wired = '1';
    clear.addEventListener('click', () => {
      logAlertsDismissed = true;
      card.hidden = true;
    });
  }
}

const SERVICE_KEY_MAP = {
  aiostreams: 'aiostreams',
  prowlarr: 'prowlarr',
  bypassarr: 'flaresolverr',
  flaresolverr: 'flaresolverr',
  zilean: 'zilean',
  aiometadata: 'aiometadata',
  posters: 'pictorium',
  postersplus: 'pictorium',
  bttrsubs: 'bttrsubs',
  yomianimemeta: 'anime-meta',
  animemeta: 'anime-meta',
  'anime-meta': 'anime-meta',
  lumieredb: 'lumiere-db',
  'lumiere-db': 'lumiere-db',
  cloudflared: 'cloudflared',
  reclassified: 'flaresolverr',
  yomi: 'yomi',
  'shared-postgres': 'shared-postgres',
  postgresql: 'shared-postgres',
  postgres: 'shared-postgres',
  'shared-redis': 'shared-redis',
  redisshared: 'shared-redis',
  redis: 'shared-redis',
  cloudflaretunnel: 'cloudflared',
};

const RESTARTABLE_SERVICES = new Set([
  'aiostreams', 'zilean', 'prowlarr', 'aiometadata',
  'bttrsubs', 'cloudflared', 'shared-postgres', 'shared-redis',
  'anime-meta', 'lumiere-db',
  'pictorium', 'flaresolverr', 'yomi',
]);

const SERVICE_CATALOG = {
  aiostreams: { role: 'Debrid/Store', tone: 'core', summary: 'Core addon hub & stream aggregator' },
  prowlarr: { role: 'Indexer', tone: 'indexer', summary: 'Torrent & Usenet indexer manager' },
  flaresolverr: { role: 'Indexer', tone: 'indexer', summary: 'Challenge solver for indexers' },
  zilean: { role: 'Indexer', tone: 'indexer', summary: 'DebridMediaManager hash indexer' },
  aiometadata: { role: 'Metadata', tone: 'metadata', summary: 'Catalogs, lists & metadata' },
  'anime-meta': { role: 'Metadata', tone: 'metadata', summary: 'Yomi anime catalogs & rich MAL metadata' },
  pictorium: { role: 'Metadata', tone: 'metadata', summary: 'Dynamic poster & rating artwork' },
  'lumiere-db': { role: 'Metadata', tone: 'metadata', summary: 'Local IMDb search index' },
  bttrsubs: { role: 'Media/Subtitles', tone: 'subtitles', summary: 'Retimed subtitles synced to your file' },
  cloudflared: { role: 'Tunnel/Proxy', tone: 'proxy', summary: 'Cloudflare edge tunnel' },
  yomi: { role: 'Metadata', tone: 'metadata', summary: 'Anime metadata and cross-provider ID mappings' },
  'shared-postgres': { role: 'Infra', tone: 'infra', summary: 'Stack database — health only, no UI' },
  'shared-redis': { role: 'Infra', tone: 'infra', summary: 'Shared Redis cache (volatile)' },
};

const restartingServices = new Set();
const serviceCardSnapshots = new WeakMap();
let lastCardResources = null;
let lastCardCheckedAt = '';
let lastZileanStats = null;
let activeServiceFilter = 'all';

function resolveServiceKey(service) {
  const raw = String(service?.host || service?.name || '').trim().toLowerCase();
  const compact = raw.replace(/[^a-z0-9_-]/g, '');
  return SERVICE_KEY_MAP[raw] || SERVICE_KEY_MAP[compact] || compact || 'service';
}

function getServiceCatalogEntry(service, serviceKey) {
  if (SERVICE_CATALOG[serviceKey]) return SERVICE_CATALOG[serviceKey];
  const group = String(service?.group || '').toLowerCase();
  if (group.includes('index')) return { role: 'Indexer', tone: 'indexer', summary: service?.group || 'Indexer service' };
  if (group.includes('meta')) return { role: 'Metadata', tone: 'metadata', summary: service?.group || 'Metadata service' };
  if (group.includes('sub') || group.includes('media')) return { role: 'Media/Subtitles', tone: 'subtitles', summary: service?.group || 'Media & subtitles' };
  if (group.includes('prox') || group.includes('tunnel')) return { role: 'Tunnel/Proxy', tone: 'proxy', summary: service?.group || 'Tunnel & proxy' };
  if (group.includes('debrid') || group.includes('store') || group.includes('core')) return { role: 'Debrid/Store', tone: 'core', summary: service?.group || 'Debrid & store' };
  return { role: service?.group || 'Service', tone: 'core', summary: service?.group || 'Stack service' };
}

function resolveServiceStatus(service, serviceKey) {
  const setupState = service?.setupState || (service?.enabled === false ? 'not-set-up' : (service?.reachable === true ? 'set-up' : 'not-responding'));
  const setupLabels = { 'set-up': 'Set up', 'not-responding': 'Not responding', 'not-set-up': 'Not set up' };
  const setup = { setupState, setupLabel: setupLabels[setupState] || 'Not responding' };
  if (service?.enabled === false) {
    return {
      ...setup,
      state: 'profile-disabled',
      label: 'Profile Off',
      filterBucket: 'disabled',
      title: 'Service is disabled in stack configuration',
    };
  }
  const rawStatus = String(service?.status || service?.state || '').toLowerCase();
  if (restartingServices.has(serviceKey) || service?.starting === true || rawStatus === 'starting' || rawStatus === 'restarting') {
    return {
      ...setup,
      state: 'starting',
      label: 'Starting',
      filterBucket: 'attention',
      title: 'Service is starting or restarting',
    };
  }
  if (service?.reachable === true || rawStatus === 'ready' || rawStatus === 'online') {
    return {
      ...setup,
      state: 'reachable',
      label: 'Online',
      filterBucket: 'online',
      title: 'TCP endpoint accepts connections; this does not verify authorization or playback',
    };
  }
  return {
    ...setup,
    state: 'unreachable',
    label: 'Stopped',
    filterBucket: 'attention',
    title: 'Expected service endpoint did not respond',
  };
}

function setStatusPillElement(statusEl, statusMeta) {
  if (!statusEl) return;
  statusEl.className = `service-state ${statusMeta.state}`;
  statusEl.title = statusMeta.title;
  if (typeof statusEl.replaceChildren === 'function') {
    const dot = document.createElement('span');
    dot.className = 'service-state-dot';
    dot.setAttribute?.('aria-hidden', 'true');
    const text = document.createElement('span');
    text.className = 'service-state-label';
    text.textContent = statusMeta.label;
    statusEl.replaceChildren(dot, text);
  } else {
    statusEl.textContent = statusMeta.label;
  }
}

function applyServiceFilter(filter = activeServiceFilter) {
  const normalized = ['all', 'online', 'attention'].includes(filter) ? filter : 'all';
  activeServiceFilter = normalized;
  const filterButtons = [
    ['all', document.getElementById('filter-services-all')],
    ['online', document.getElementById('filter-services-online')],
    ['attention', document.getElementById('filter-services-attention')],
  ];
  for (const [key, btn] of filterButtons) {
    if (!btn) continue;
    const isActive = key === normalized;
    btn.classList?.toggle?.('is-active', isActive);
    btn.setAttribute?.('aria-pressed', isActive ? 'true' : 'false');
  }
  const grids = ['service-grid', 'service-infra-grid']
    .map((id) => document.getElementById(id))
    .filter(Boolean);
  if (!grids.length) return;
  const children = grids.flatMap((grid) => Array.from(grid.children || []));
  let visibleCards = 0;
  let totalCards = 0;
  for (const child of children) {
    if (child.classList?.contains?.('service-empty-state')) {
      child.remove?.();
      continue;
    }
    if (!child.dataset || !child.dataset.filterBucket) continue;
    totalCards++;
    const bucket = child.dataset.filterBucket;
    const show = normalized === 'all' || bucket === normalized;
    child.hidden = !show;
    if (child.style) child.style.display = show ? '' : 'none';
    if (show) visibleCards++;
  }
  if (totalCards > 0 && visibleCards === 0) {
    const empty = document.createElement('div');
    empty.className = 'service-empty-state';
    const msg = document.createElement('p');
    msg.textContent = normalized === 'attention'
      ? 'All enabled services are online.'
      : 'No services are currently online.';
    const resetBtn = document.createElement('button');
    resetBtn.type = 'button';
    resetBtn.className = 'text-button';
    resetBtn.textContent = 'Show all services';
    resetBtn.addEventListener('click', () => setServiceFilter('all'));
    empty.append(msg, resetBtn);
    grids[0].append(empty);
  }
}

function setServiceFilter(filter) {
  applyServiceFilter(filter);
}

async function restartServiceCard(service, serviceKey, button, card, statusEl) {
  if (!RESTARTABLE_SERVICES.has(serviceKey) || service?.enabled === false) return false;
  if (restartingServices.has(serviceKey)) return false;
  if (typeof confirm === 'function' && !confirm(`Restart ${service.name}? Active requests to ${service.name} may pause briefly.`)) {
    return false;
  }

  const origText = button?.textContent || 'Restart ↻';
  let restartFailed = false;
  restartingServices.add(serviceKey);
  if (button) {
    button.disabled = true;
    button.setAttribute?.('aria-busy', 'true');
    button.textContent = 'Restarting…';
  }
  const startingMeta = {
    state: 'starting',
    label: 'Starting',
    filterBucket: 'attention',
    title: `Restarting ${service.name}…`,
  };
  if (statusEl) {
    setStatusPillElement(statusEl, startingMeta);
    statusEl.setAttribute?.('aria-label', `${service.name}: Starting. Restarting ${service.name}…`);
  }
  if (card?.dataset) {
    card.dataset.serviceState = 'starting';
    card.dataset.filterBucket = 'attention';
  }
  applyServiceFilter();

  try {
    const res = await api('/api/restart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ service: serviceKey }),
    });
    if (res && res.success === false) {
      throw new Error(res.error || res.message || `Failed to restart ${service.name}`);
    }
    notify(res?.message || `Restart initiated for ${service.name}.`, false);
    if (typeof setTimeout === 'function') {
      setTimeout(() => {
        if (typeof refreshServices === 'function') refreshServices().catch(() => {});
      }, 2500);
    }
    return true;
  } catch (error) {
    restartFailed = true;
    notify(`Could not restart ${service.name}: ${error.message}`, true);
    return false;
  } finally {
    restartingServices.delete(serviceKey);
    // A status refresh may have replaced the original card during the request.
    const currentCards = [
      ...Array.from(document.getElementById('service-grid')?.children || []),
      ...Array.from(document.getElementById('service-infra-grid')?.children || []),
    ].filter(item => item.dataset?.serviceKey === serviceKey);
    for (const currentCard of new Set([card, ...currentCards])) {
      if (!currentCard) continue;
      const currentButton = currentCard.querySelector('.service-restart-btn');
      if (currentButton) {
        currentButton.disabled = false;
        currentButton.removeAttribute?.('aria-busy');
        currentButton.textContent = 'Restart ↻';
      }
      if (restartFailed) {
        const snapshot = serviceCardSnapshots.get(currentCard) || service;
        const restored = resolveServiceStatus(snapshot, serviceKey);
        const pill = currentCard.querySelector('.service-state');
        setStatusPillElement(pill, restored);
        pill?.setAttribute?.('aria-label', `${snapshot.name}: ${restored.label}. ${restored.title}`);
        currentCard.dataset.serviceState = restored.state;
        currentCard.dataset.filterBucket = restored.filterBucket;
      }
    }
    applyServiceFilter();
    if (button) {
      button.disabled = false;
      button.removeAttribute?.('aria-busy');
      button.textContent = origText;
    }
  }
}

async function repushAiostreamsConfig(button) {
  if (!button) return false;
  const origText = button.textContent;
  button.disabled = true;
  button.textContent = 'Re-pushing…';
  try {
    const res = await api('/api/repush-config', { method: 'POST' });
    if (res && res.success === false) {
      throw new Error(res.error || res.message || 'Re-push failed.');
    }
    notify(res?.message || 'AIOStreams configuration re-pushed.', false);
    return true;
  } catch (error) {
    notify(`Could not re-push AIOStreams configuration: ${error.message}`, true);
    return false;
  } finally {
    button.disabled = false;
    button.textContent = origText;
  }
}

function bindServiceFilterControls() {
  for (const [filterKey, id] of [
    ['all', 'filter-services-all'],
    ['online', 'filter-services-online'],
    ['attention', 'filter-services-attention'],
  ]) {
    const btn = document.getElementById(id);
    if (btn && !btn.dataset?.bound) {
      if (btn.dataset) btn.dataset.bound = '1';
      btn.addEventListener('click', () => setServiceFilter(filterKey));
    }
  }
}

let isPollSetupInFlight = false;
let pendingSetupAuthHeaders = null;
async function pollSetup(authHeaders) {
  clearTimeout(pollTimer);
  if (authHeaders) pendingSetupAuthHeaders = authHeaders;
  if (isPollSetupInFlight) return;
  isPollSetupInFlight = true;
  try {
    const job = await api('/api/setup-status', pendingSetupAuthHeaders ? { headers: pendingSetupAuthHeaders } : undefined);
    reconnectAttempts = 0;
    const setupDetails = document.getElementById('setup-details');
    const setupLogs = document.getElementById('setup-logs');
    const toggleBtn = document.getElementById('btn-toggle-setup-logs');
    if (setupLogs && Array.isArray(job.logs)) {
      setupLogs.textContent = job.logs.join('\n');
      if (job.status === 'running' || job.status === 'failed') {
        setupLogs.scrollTop = setupLogs.scrollHeight;
      }
    }
    if (setupDetails) {
      setupDetails.hidden = job.status === 'idle';
      if (job.status !== lastJobStatus && job.status === 'failed') {
        setupDetails.open = true;
      }
    }
    if (toggleBtn) {
      toggleBtn.hidden = job.status === 'idle';
      toggleBtn.textContent = (setupDetails && setupDetails.open) ? 'Hide details' : 'Show details';
    }
    const running = job.status === 'running';
    const finished = job.status === 'complete' || job.status === 'partial';
    document.getElementById('setup-button').disabled = running;
    document.getElementById('setup-button').firstElementChild.textContent = running ? 'Connecting your stack…' : 'Connect my stack';
    if (running || job.status === 'failed' || job.status === 'partial') {
      const detail = running
        ? 'Setup is running. Open details if you need the live log.'
        : (job.status === 'partial'
          ? 'Manifest is ready, but some optional setup steps need attention.'
          : 'Setup hit an error. Open details for the last log lines.');
      setProgress(job.step || (running ? 'Connecting your stack' : 'Setup needs attention'), detail, running);
    } else if (job.status === 'idle') {
      const progressPanel = document.getElementById('progress-panel');
      if (progressPanel) progressPanel.hidden = true;
    }
    const progressPanel = document.getElementById('progress-panel');
    if (progressPanel) progressPanel.classList.toggle('setup-complete', finished);
    if (finished && lastJobStatus !== job.status) {
      pendingSetupAuthHeaders = null;
      if (progressPanel) progressPanel.hidden = false;
      if (setupDetails) setupDetails.open = job.status === 'partial';
      await Promise.allSettled([loadManifest().finally(refreshServices)]);
      if (lastJobStatus === 'running') {
        notify(
          job.status === 'partial'
            ? '⚠ Stack connected with warnings. Manifest & Web Player ready.'
            : '✓ Stack connected successfully! Manifest & Web Player ready.',
          false
        );
        const readiness = document.getElementById('startup-readiness') || document.getElementById('progress-panel');
        if (readiness) {
          readiness.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      }
    }
    lastJobStatus = job.status;
    renderQuickSettingsState();
    renderPlaybackReadiness();
    pollTimer = setTimeout(pollSetup, running ? 1600 : (finished ? 30000 : 5000));
  } catch(error) {
    if (lastJobStatus === 'running' && ++reconnectAttempts < 90) {
      setProgress('Services are restarting','Reconnecting to the setup controller…',true);
      pollTimer = setTimeout(pollSetup,2000);
      return;
    }
    playbackReadiness = null;
    renderPlaybackReadiness();
    setProgress('Connection interrupted',error.message);
    document.getElementById('setup-button').disabled = false;
    pollTimer = setTimeout(pollSetup, 5000);
  } finally {
    isPollSetupInFlight = false;
  }
}

const baseUrlInput = document.getElementById('base-url');
const aiomInput = document.getElementById('aiometadata-host');
if (baseUrlInput && aiomInput) {
  let prevBase = baseUrlInput.value.trim();
  baseUrlInput.addEventListener('input', () => {
    const currentBase = baseUrlInput.value.trim();
    const prevDerived = deriveAiometaHost(prevBase);
    if (!aiomInput.value || aiomInput.value === prevDerived || aiomInput.value.includes('yourdomain.com')) {
      aiomInput.value = deriveAiometaHost(currentBase);
    }
    prevBase = currentBase;
  });
}

document.getElementById('setup-form').addEventListener('submit',async event=>{
  event.preventDefault();
  if (setupSaveInFlight) return;
  const payload = {
    ...collectEnvFieldDefs(SETUP_ENV_FIELD_DEFS),
    AIO_LIVE_TV_XTREAM_SERVER: document.getElementById('live-tv-xtream-server')?.value.trim() || '',
    ENABLE_ANIME_SOURCES:document.getElementById('enable-anime-sources').checked?'true':'false',
    USENET_ENABLED: document.getElementById('enable-usenet').checked ? 'true' : 'false',
    USENET_HOST: document.getElementById('usenet-host').value.trim(),
    USENET_PRIORITY: document.getElementById('usenet-priority')?.value || '0',
    USENET_PORT: document.getElementById('usenet-port').value,
    USENET_USER: document.getElementById('usenet-user').value,
    USENET_CONNECTIONS: document.getElementById('usenet-connections').value,
    USENET_SSL: document.getElementById('usenet-tls').checked ? 'true' : 'false',
    NZB_INDEXER_URL: document.getElementById('nzb-indexer-url').value.trim(),
    BASE_URL: document.getElementById('base-url').value.trim(),
    STREAMING_MODE: document.getElementById('streaming-mode')?.value || 'debrid',
    AIOMETADATA_HOST: document.getElementById('aiometadata-host')?.value.trim() || '',
    AIOMETADATA_TEMPLATE: document.getElementById('aiometadata-template')?.value || 'tamtaro-aiometadata-with-anime.json'
  };
  const animeReplicasEl = document.getElementById('aio-anime-replicas');
  if (animeReplicasEl) {
    payload.AIO_ANIME_REPLICAS = isAnimeReplicasActive(animeReplicasEl.value) ? '1' : '0';
  }
  const easynewsUserEl = document.getElementById('easynews-user');
  if (easynewsUserEl && easynewsUserEl.value !== undefined) {
    payload.EASYNEWS_USER = String(easynewsUserEl.value).trim();
  }
  const easynewsPass = document.getElementById('easynews-pass')?.value || '';
  if (easynewsPass) {
    payload.EASYNEWS_PASSWORD = easynewsPass;
  } else if (easynewsPasswordCleared) {
    payload.EASYNEWS_PASSWORD = '';
  }
  // Blank webhook field preserves the saved value (masked in /api/env).
  const discordWebhook = document.getElementById('discord-webhook-url')?.value.trim() || '';
  if (discordWebhook) payload.DISCORD_WEBHOOK_URL = discordWebhook;
  const newPassword = document.getElementById('stack-admin-password')?.value;
  if (newPassword) payload.ADDON_PASSWORD = newPassword;
  const usenetPassword=document.getElementById('usenet-pass').value;
  if(usenetPassword||!usenetPasswordSaved)payload.USENET_PASS=usenetPassword;
  const liveTvXtreamPass = document.getElementById('live-tv-xtream-password')?.value || '';
  if (liveTvXtreamPass || !liveTvXtreamPasswordSaved) payload.AIO_LIVE_TV_XTREAM_PASSWORD = liveTvXtreamPass;
  // Secret-bearing URLs and the Xtream username are only sent when the
  // user typed a value: a blank field preserves the saved value server
  // side. The playlist and guide URLs are the exception when Live TV is
  // being disabled — saving with the feature off clears the saved
  // sources so the UI and the effective config cannot drift apart.
  const liveTvEnabledChecked = document.getElementById('live-tv-enabled')?.checked;
  for (const [key, fieldId] of [
    ['TORRENTIO_URL', 'torrentio-url'],
    ['AIO_LIVE_TV_M3U_URL', 'live-tv-m3u-url'],
    ['AIO_LIVE_TV_XMLTV_URL', 'live-tv-xmltv-url'],
    ['AIO_LIVE_TV_XTREAM_USERNAME', 'live-tv-xtream-username'],
  ]) {
    const value = document.getElementById(fieldId)?.value.trim() || '';
    if (value) payload[key] = value;
    else if (!liveTvEnabledChecked && (key === 'AIO_LIVE_TV_M3U_URL' || key === 'AIO_LIVE_TV_XMLTV_URL')) payload[key] = '';
  }
  if (typeof readExtraUsenetSources === 'function') readExtraUsenetSources(payload);
  for (const [key] of fields) {
    const value = document.getElementById(key).value.trim();
    if (value || !savedKeys.has(key)) payload[key] = value;
  }
  const cfTunnelInput = document.getElementById('cf-tunnel-token');
  const rawCfTunnel = cfTunnelInput ? cfTunnelInput.value.trim() : '';
  if (rawCfTunnel) {
    let sanitizedToken = rawCfTunnel;
    const tokenMatch = sanitizedToken.match(/(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["']?)([A-Za-z0-9_.\-+/=]+)\1/i);
    if (tokenMatch) {
      sanitizedToken = tokenMatch[2];
    } else {
      sanitizedToken = sanitizedToken.replace(/^["']|["']$/g, '').trim();
      const words = sanitizedToken.split(/\s+/);
      if (words.length > 1) {
        const longest = words.reduce((a, b) => b.length > a.length ? b : a, '');
        if (longest.length >= 20) sanitizedToken = longest;
      }
    }
    payload.CLOUDFLARE_TUNNEL_TOKEN = sanitizedToken;
    cfTunnelTokenCleared = false;
  } else if (cfTunnelTokenCleared) {
    payload.CLOUDFLARE_TUNNEL_TOKEN = '';
    payload.AIO_TUNNEL_REPLICAS = '0';
  }
  const cfOriginInput = document.getElementById('cf-origin-target');
  if (cfOriginInput && cfOriginInput.value !== undefined) {
    const originVal = cfOriginInput.value.trim();
    if (originVal || (typeof cachedEnv !== 'undefined' && cachedEnv && cachedEnv.CLOUDFLARE_ORIGIN_URL)) {
      payload.CLOUDFLARE_ORIGIN_URL = originVal;
    }
  }
  const cfZoneInput = document.getElementById('cf-zone-id');
  const rawCfZone = cfZoneInput ? cfZoneInput.value.trim() : '';
  if (rawCfZone) {
    payload.CLOUDFLARE_ZONE_ID = rawCfZone;
  }
  const cfApiTokenInput = document.getElementById('cf-api-token');
  const rawCfApiToken = cfApiTokenInput ? cfApiTokenInput.value.trim() : '';
  if (rawCfApiToken) {
    payload.CLOUDFLARE_API_TOKEN = rawCfApiToken;
  }
  const mode = payload.STREAMING_MODE;
  if (mode === 'usenet') {
    payload.USENET_ENABLED = 'true';
    if (!payload.USENET_HOST || !payload.USENET_USER || (!payload.USENET_PASS && !usenetPasswordSaved)) {
      notify('Enter your Usenet server hostname, username, and password.', true);
      return;
    }
  } else if (mode === 'hybrid') {
    payload.USENET_ENABLED = 'true';
    if (!providers.some(([key]) => payload[key] || savedKeys.has(key))) {
      notify('Add at least one debrid provider key for Hybrid mode.', true);
      return;
    }
  } else if (!providers.some(([key])=>payload[key] || savedKeys.has(key))&&payload.USENET_ENABLED!=='true'&&!usenetPasswordSaved) {
    notify('Add a provider key or enable Usenet.', true);
    return;
  }
  const button = document.getElementById('setup-button'); button.disabled = true;
  setupSaveInFlight = true;
  if (typeof setFormDirty === 'function') setFormDirty(true);
  const submittedRevision = settingsEditRevision;
  try {
    const checks = providerChecks(payload);
    if (checks.length) {
      setProgress('Checking new keys', 'Verifying access with each provider before saving.', true);
      const problems = await checkProviderKeys(checks);
      if (submittedRevision !== settingsEditRevision) {
        setProgress('Settings changed', 'Review your edits and connect again.');
        button.disabled = false;
        return;
      }
      const rejected = problems.filter(r => ['Rejected', 'Invalid'].includes(r.status));
      if (rejected.length) {
        setProgress('Check your keys', 'Replace or remove rejected keys for ' + rejected.map(r => r.label).join(', ') + '.');
        button.disabled = false;
        return;
      }
      if (problems.length && !confirm('Unable to verify ' + problems.map(r => r.label).join(', ') + '. Save and connect anyway?')) {
        setProgress('Setup paused', 'No changes saved. Retry when providers are available.');
        button.disabled = false;
        return;
      }
    }
    setProgress('Saving your configuration','Connecting local services.',true);
    await api('/api/save-env',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const headers = newPassword ? {Authorization: 'Basic ' + btoa('admin:' + newPassword)} : undefined;
    await api('/api/setup', {method:'POST', headers});
    await loadSettings({headers, expectedEditRevision: submittedRevision});
    lastJobStatus = 'running';
    renderPlaybackReadiness();
    await pollSetup(headers);
  } catch(error) { setProgress('Setup needs attention',error.message); button.disabled=false; notify(error.message, true); }
  finally {
    setupSaveInFlight = false;
    if (typeof renderQuickSettingsState === 'function') renderQuickSettingsState();
  }
});

document.getElementById('refresh-services').addEventListener('click',()=>refreshServices().catch(error=>notify(error.message, true)));
bindServiceFilterControls();
document.getElementById('verify-keys')?.addEventListener('click', async event => {
  if (setupSaveInFlight) return;
  await withBusy(event.currentTarget, 'Checking…', async () => {
    const values = Object.fromEntries(fields.map(([key]) => [key, document.getElementById(key)?.value.trim()]));
    await checkProviderKeys(providerChecks(values, true));
  });
});
document.getElementById('quick-settings-apply')?.addEventListener('click', () => {
  const setupButton = document.getElementById('setup-button');
  if (setupButton && !setupButton.disabled) setupButton.click();
});

async function copyToClipboard(text, successMsg, triggerBtn) {
  if (!text) return false;
  let copied = false;
  try {
    await navigator.clipboard.writeText(text);
    copied = true;
  } catch {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
    document.body.append(textarea);
    try {
      textarea.select();
      copied = document.execCommand('copy');
    } catch (_) {
      copied = false;
    } finally {
      textarea.remove();
    }
  }
  if (!copied) {
    notify('Could not copy. Select the value and copy it manually.', true);
    return false;
  }
  if (triggerBtn && !triggerBtn._origContent) {
    triggerBtn._origContent = triggerBtn.innerHTML || triggerBtn.textContent || '';
    triggerBtn.textContent = 'Copied! ✓';
    if (triggerBtn.classList && typeof triggerBtn.classList.add === 'function') {
      triggerBtn.classList.add('copied-active');
    }
    const card = triggerBtn.closest?.('.addon-hub-card');
    const preview = triggerBtn.closest?.('.hub-compact-share-item')?.querySelector?.('.manifest-preview') || card?.querySelector?.('.manifest-preview');
    const feedback = card?.querySelector?.('.manifest-copy-feedback');
    if (preview?.dataset) preview.dataset.copied = 'true';
    if (feedback) feedback.textContent = 'Copied to clipboard ✓';
    if (typeof setTimeout !== 'undefined') {
      setTimeout(() => {
        if (triggerBtn._origContent !== null) {
          triggerBtn.innerHTML = triggerBtn._origContent;
          triggerBtn._origContent = null;
        }
        if (triggerBtn.classList && typeof triggerBtn.classList.remove === 'function') {
          triggerBtn.classList.remove('copied-active');
        }
        if (preview?.dataset) delete preview.dataset.copied;
        if (feedback) feedback.textContent = '';
      }, 2000);
    }
  }
  notify(successMsg);
  return true;
}

document.getElementById('btn-test-playback')?.addEventListener('click', () => {
  if (typeof runPlaybackTest === 'function') runPlaybackTest();
});

for (const [id, key] of [['backup-schedule-select','BACKUP_SCHEDULE'], ['backup-keep-last','BACKUP_KEEP_LAST']]) {
  const selector = document.getElementById(id);
  selector?.addEventListener('change', async () => {
    const val = selector.value;
    selector.disabled = true;
    try {
      const res = await api('/api/save-env', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({[key]:val})});
      if (!res?.success) throw new Error('Backup setting rejected');
      if (cachedEnv) cachedEnv[key] = val;
      notify(key === 'BACKUP_SCHEDULE' ? `Automatic backups set to ${val}.` : `Keeping ${val} archives on future backups.`);
    } catch {
      selector.value = cachedEnv?.[key] || (key === 'BACKUP_SCHEDULE' ? 'daily' : '7');
      notify('Failed to update backup settings', true);
    } finally {
      selector.disabled = false;
      refreshBackupsList().catch(() => notify('Refresh archives to check the schedule.', true));
    }
  });
}

document.getElementById('copy-manifest')?.addEventListener('click', e => {
  copyToClipboard(currentManifest, 'AIOStreams manifest URL copied. Paste it into your player.', e.currentTarget);
});

const copyAiomBtn = document.getElementById('copy-aiometa-manifest');
if (copyAiomBtn) {
  copyAiomBtn.addEventListener('click', e => {
    copyToClipboard(currentAiometaManifest, 'AIOMetadata manifest URL copied. Paste it into your player.', e.currentTarget);
  });
}

const copyAniskipApi = document.getElementById('copy-aniskip-api');
if (copyAniskipApi) {
  copyAniskipApi.addEventListener('click', e => {
    const endpoint = `${location.protocol}//${location.host}/api/aniskip`;
    copyToClipboard(endpoint, 'AniSkip API URL copied. Paste into MPV or outside player.', e.currentTarget);
  });
}

const copyAniskipBtn = document.getElementById('copy-aniskip-endpoint-btn');
if (copyAniskipBtn) {
  copyAniskipBtn.addEventListener('click', e => {
    const endpoint = `${location.protocol}//${location.host}/api/aniskip`;
    copyToClipboard(endpoint, 'AniSkip API URL copied. Paste into MPV or outside player.', e.currentTarget);
  });
}

const copyJellyfinBtn = document.getElementById('copy-jellyfin-server-url');
if (copyJellyfinBtn) {
  copyJellyfinBtn.addEventListener('click', e => {
    const aioPort = (cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
    const aioBase = cachedManifestInfo?.baseUrl || `${location.protocol}//${location.hostname}:${aioPort}`;
    const url = (cachedManifestInfo && cachedManifestInfo.jellyfinServer) || `${aioBase}/jellyfin`;
    copyToClipboard(url, 'Jellyfin server URL copied.', e.currentTarget);
  });
}

const copyWebdavBtn = document.getElementById('copy-webdav-url');
if (copyWebdavBtn) {
  copyWebdavBtn.addEventListener('click', e => {
    const aioPort = (cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
    const aioBase = cachedManifestInfo?.baseUrl || `${location.protocol}//${location.hostname}:${aioPort}`;
    copyToClipboard(`${aioBase}/webdav`, 'WebDAV URL copied. Use in Infuse, Kodi, or VLC.', e.currentTarget);
  });
}

function playerLoginIdentity() {
  // UUID works on both generic and profile-specific player pages. Older portal
  // responses incorrectly advertised the portal admin username as a profile.
  return cachedManifestInfo?.uuid ||
    (cachedManifestInfo?.jellyfinUser !== 'admin' ? cachedManifestInfo?.jellyfinUser : '') || '';
}

function copyPlayerCred(which, trigger) {
  if (which !== 'user') {
    notify('Use the password last applied to this profile. The new-password field is not a saved login password.', true);
    return false;
  }
  const user = playerLoginIdentity();
  if (!user) {
    notify('Finish setup before copying a player profile ID.', true);
    return false;
  }
  return copyToClipboard(user, 'Player profile ID copied. Paste into UUID or alias.', trigger);
}
window.copyPlayerCred = copyPlayerCred;
document.getElementById('copy-jellyfin-username')?.addEventListener('click', e => copyPlayerCred('user', e.currentTarget));
document.getElementById('copy-player-helper-user')?.addEventListener?.('click', e => copyPlayerCred('user', e.currentTarget));

document.getElementById('test-saved-usenet-btn')?.addEventListener('click', async (e) => {
  await withBusy(e.currentTarget, 'Testing…', async () => {
    try {
      const res = await api('/api/validate-provider', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: 'usenet' })
      });
      const isValid = res.status === 'valid' || res.status === 'ok';
      notify(isValid ? `✓ Usenet NNTP valid: ${res.detail}` : `✗ Usenet: ${res.detail}`, !isValid);
    } catch (err) {
      notify(`Usenet test failed: ${err.message}`, true);
    }
  });
});

document.getElementById('test-saved-nzb-btn')?.addEventListener('click', async (e) => {
  await withBusy(e.currentTarget, 'Testing…', async () => {
    try {
      const res = await api('/api/test-provider', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: 'nzb' })
      });
      const isValid = res.status === 'valid' || res.status === 'ok';
      notify(isValid ? `✓ NZB indexer valid: ${res.detail}` : `✗ NZB indexer: ${res.detail}`, !isValid);
    } catch (err) {
      notify(`NZB indexer test failed: ${err.message}`, true);
    }
  });
});

const setupFormEl = document.getElementById('setup-form');
if (setupFormEl) {
  setupFormEl.addEventListener('input', event => {
    const target = event.target;
    if (target && (target.id === 'playback-test-id' || target.id === 'playback-test-kind')) return;
    if (typeof setFormDirty === 'function') setFormDirty(true);
  });
  setupFormEl.addEventListener('change', event => {
    const target = event.target;
    if (target && (target.id === 'playback-test-id' || target.id === 'playback-test-kind')) return;
    if (typeof setFormDirty === 'function') setFormDirty(true);
  });
}
// Setup controls live on their own pages now, outside the form shell.
// The pages host is created at runtime, so dirty tracking is delegated at
// the document level for anything inside a portal page (or the status card);
// no static id lookup for the runtime-created host is needed.
const isSetupDirtyTarget = target => {
  if (!target || target.id === 'playback-test-id' || target.id === 'playback-test-kind') return false;
  if (target.getAttribute?.('form') === 'setup-form') return true;
  const pageEl = target.closest?.('[data-portal-page]');
  if (!pageEl) return false;
  const pageId = pageEl.getAttribute?.('data-portal-page') || pageEl.dataset?.portalPage || '';
  return ['streaming', 'catalog-playback', 'extras', 'remote-access'].includes(pageId);
};
document.addEventListener('input', event => {
  if (isSetupDirtyTarget(event.target)) {
    if (typeof setFormDirty === 'function') setFormDirty(true);
  }
});
document.addEventListener('change', event => {
  if (isSetupDirtyTarget(event.target)) {
    if (typeof setFormDirty === 'function') setFormDirty(true);
    if (typeof renderZileanScrapingStatus === 'function') renderZileanScrapingStatus();
  }
});

document.getElementById('cf-tunnel-token-remove')?.addEventListener('click', event => {
  event.preventDefault();
  cfTunnelTokenCleared = true;
  const tokenInput = document.getElementById('cf-tunnel-token');
  if (tokenInput) {
    tokenInput.value = '';
    tokenInput.placeholder = 'eyJhIjoi... (paste token from Cloudflare Zero Trust)';
    if (tokenInput.dataset) delete tokenInput.dataset.saved;
  }
  const savedEl = document.getElementById('cf-tunnel-token-saved');
  if (savedEl) {
    savedEl.textContent = '';
    savedEl.hidden = true;
  }
  event.currentTarget.hidden = true;
  if (typeof setFormDirty === 'function') setFormDirty(true);
});

document.getElementById('easynews-pass-remove')?.addEventListener('click', event => {
  event.preventDefault();
  easynewsPasswordSaved = false;
  easynewsPasswordCleared = true;
  const passInput = document.getElementById('easynews-pass');
  if (passInput) {
    passInput.value = '';
    passInput.placeholder = 'Easynews password';
    if (passInput.dataset) delete passInput.dataset.saved;
  }
  const savedEl = document.getElementById('easynews-pass-saved');
  if (savedEl) {
    savedEl.textContent = '';
    savedEl.hidden = true;
  }
  event.currentTarget.hidden = true;
  if (typeof setFormDirty === 'function') setFormDirty(true);
});

function updateTemplateDisplay() {
  const select = document.getElementById('aiometadata-template');
  if (!select) return;
  const val = select.value || 'tamtaro-aiometadata-with-anime.json';
  const isAnime = val.includes('with-anime');
  const isUsenetOnly = val === 'usenet-only.json';
  const href = isUsenetOnly
    ? '/templates/aiometadata-configs/tamtaro-aiometadata-with-anime.json'
    : `/templates/aiometadata-configs/${encodeURIComponent(val)}`;
  const downloadLink = document.getElementById('download-template-json');
  if (downloadLink) {
    downloadLink.href = href;
    downloadLink.download = val;
  }
  const manifestLink = document.getElementById('download-aiometa-json');
  if (manifestLink) {
    manifestLink.href = isUsenetOnly ? '/templates/aiometadata-configs/tamtaro-aiometadata-with-anime.json' : href;
    manifestLink.download = isUsenetOnly ? 'tamtaro-aiometadata-with-anime.json' : val;
    manifestLink.textContent = isAnime
      ? 'Download AIOMetadata anime config JSON ↓'
      : 'Download AIOMetadata config JSON ↓';
  }
  const desc = document.getElementById('template-description');
  if (desc) {
    desc.textContent = isUsenetOnly
      ? 'Usenet-only AIOStreams profile using native NNTP and direct Newznab indexers, paired with the full AIOMetadata catalog preset.'
      : isAnime
      ? 'Includes 20+ Anime catalogs (Jikan MAL airing schedule, upcoming, seasons, studios, top rankings) mapped to TVDB/IMDb with Pictorium rating badges.'
      : val.includes('grabberhawk')
      ? 'Curated Grabberhawk metadata configuration with extensive movie & TV series discovery, spotlight collections, and Pictorium artwork.'
      : 'Clean standard Tamtaro configuration with TMDB & TVDB catalogs without anime collections. Fast loading with Pictorium ratings.';
  }
  }


const templateSelectEl = document.getElementById('aiometadata-template');
if (templateSelectEl) {
  templateSelectEl.addEventListener('change', () => {
    updateTemplateDisplay();
    if (typeof setFormDirty === 'function') setFormDirty(true);
  });
  templateSelectEl.addEventListener('input', updateTemplateDisplay);
}

const copyTemplateBtn = document.getElementById('copy-template-json');
if (copyTemplateBtn) {
  copyTemplateBtn.addEventListener('click', async e => {
    const select = document.getElementById('aiometadata-template');
    const val = select ? (select.value || 'tamtaro-aiometadata-with-anime.json') : 'tamtaro-aiometadata-with-anime.json';
    try {
      const primaryHref = val === 'usenet-only.json'
        ? '/templates/aiometadata-configs/tamtaro-aiometadata-with-anime.json'
        : `/templates/aiometadata-configs/${encodeURIComponent(val)}`;
      let res = await fetch(primaryHref);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const text = await res.text();
      copyToClipboard(text, `${val} JSON copied to clipboard.`, e.currentTarget);
    } catch (err) {
      flashStatus(`Failed to copy template JSON: ${err.message}`, true);
    }
  });
}



const syncAiomBtn = document.getElementById('btn-sync-aiometadata');
if (syncAiomBtn) {
  syncAiomBtn.addEventListener('click', async e => {
    const select = document.getElementById('aiometadata-template');
    const val = select ? select.value : 'tamtaro-aiometadata-with-anime.json';
    syncAiomBtn.disabled = true;
    syncAiomBtn.textContent = 'Applying preset…';
    try {
      const res = await api('/api/aiometadata/apply-template', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ template: val })
      });
      if (res && res.success) {
        cachedEnv.AIOMETADATA_APPLIED_TEMPLATE = res.template || val;
                flashStatus(`✓ Applied ${val} to AIOMetadata!`);
        const safeConfigureUrl = safeHttpUrl(res.configureUrl);
        if (safeConfigureUrl) {
          const quickLink = document.getElementById('quick-configure-aiometa');
          if (quickLink) quickLink.href = safeConfigureUrl;
          const confAiom = document.getElementById('configure-aiometadata');
          if (confAiom) confAiom.href = safeConfigureUrl;
        }
        if (res.uuid) {
          const uuidSpan = document.getElementById('aiom-active-uuid');
          if (uuidSpan) uuidSpan.textContent = res.uuid.slice(0, 8) + '...';
          const profileBadge = document.getElementById('aiom-profile-badge');
          if (profileBadge) profileBadge.style.color = 'var(--green)';
        }
      } else {
        flashStatus(res.error || 'Failed to apply preset', true);
      }
    } catch (err) {
      flashStatus(`Preset sync error: ${err.message}`, true);
    } finally {
      syncAiomBtn.disabled = false;
      syncAiomBtn.textContent = 'Apply Preset ⚡';
    }
  });
}

function setFormDirty(dirty) {
  if (dirty) {
    settingsEditRevision++;
    const report = document.getElementById('key-check-report');
    if (report) report.hidden = true;
  }
  setupFormDirty = dirty;
  if (typeof renderQuickSettingsState === 'function') renderQuickSettingsState();
  renderPlaybackReadiness();
  const setupForm = document.getElementById('setup-form');
  if (setupForm) {
    if (setupForm.dataset) setupForm.dataset.dirty = dirty ? 'true' : 'false';
    setupForm.classList?.toggle?.('is-dirty', Boolean(dirty));
  }
  const dirtyBadge = document.getElementById('setup-dirty-badge');
  if (dirtyBadge) {
    dirtyBadge.hidden = !dirty;
  }
  const stickyBar = document.getElementById('sticky-save-bar');
  if (stickyBar) {
    stickyBar.hidden = !dirty;
  }
}

function renderZileanScrapingStatus() {
  if (typeof syncZileanCacheCardIndicator === 'function') syncZileanCacheCardIndicator();
}

function renderQuickSettingsState() {
  const status = document.getElementById('quick-settings-state');
  const apply = document.getElementById('quick-settings-apply');
  if (typeof renderZileanScrapingStatus === 'function') renderZileanScrapingStatus();
  if (!status) return;
  const state = setupFormDirty ? 'draft' : lastJobStatus === 'running' ? 'running' : lastJobStatus === 'failed' ? 'failed' : (lastJobStatus === 'complete' || lastJobStatus === 'partial') ? 'applied' : 'saved';
  const labels = {
    draft: 'Unsaved changes',
    running: 'Applying settings…',
    failed: 'Setup needs attention',
    applied: 'Setup completed',
    saved: 'Saved settings'
  };
  status.dataset.state = state;
  status.textContent = labels[state];
  if (apply) {
    apply.disabled = setupSaveInFlight || lastJobStatus === 'running';
    apply.setAttribute('aria-busy', lastJobStatus === 'running' ? 'true' : 'false');
    if (apply.dataset) apply.dataset.dirty = setupFormDirty ? 'true' : 'false';
    apply.title = setupFormDirty ? 'Validate and apply the unsaved settings' : 'Validate settings and apply them to the stack';
  }
}

function setStreamingMode(mode) {
  const hiddenInput = document.getElementById('streaming-mode');
  if (hiddenInput) hiddenInput.value = mode;


  const modePills = document.querySelectorAll ? document.querySelectorAll('.streaming-mode-section .mode-pill') : [];
  modePills.forEach(btn => {
    const isActive = btn.getAttribute?.('data-mode') === mode;
    if (btn.classList && typeof btn.classList.toggle === 'function') {
      btn.classList.toggle('active', isActive);
    }
    if (typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-checked', isActive ? 'true' : 'false');
    }
  });

  const debridContainer = document.getElementById('debrid-provider-container');
  const usenetContainer = document.getElementById('usenet-primary-container');
  const enableUsenet = document.getElementById('enable-usenet');

  // Tab panels own visibility. A late settings response must not blank
  // the tab the user opened while the request was in flight.
  for (const [container, active] of [
    [debridContainer, mode !== 'usenet'],
    [usenetContainer, mode === 'usenet' || mode === 'hybrid'],
  ]) {
    if (!container?.style) continue;
    const tabbed = container.parentElement?.matches?.('[data-portal-task]');
    container.style.display = tabbed || active ? 'block' : 'none';
  }
  if (enableUsenet && (mode === 'usenet' || mode === 'hybrid')) enableUsenet.checked = true;
}

// Live TV presets: the iptv-org playlist addresses offered in Setup step 2.
// Kept in one place so the select and the sync below cannot drift apart.
const LIVE_TV_M3U_PRESETS = [
  'https://iptv-org.github.io/iptv/index.m3u',
  'https://iptv-org.github.io/iptv/countries/us.m3u',
  'https://iptv-org.github.io/iptv/countries/uk.m3u',
  'https://iptv-org.github.io/iptv/countries/ca.m3u',
  'https://iptv-org.github.io/iptv/countries/au.m3u',
  'https://iptv-org.github.io/iptv/countries/de.m3u',
  'https://iptv-org.github.io/iptv/categories/news.m3u',
  'https://iptv-org.github.io/iptv/categories/sports.m3u',
  'https://iptv-org.github.io/iptv/categories/movies.m3u',
  'https://iptv-org.github.io/iptv/languages/eng.m3u',
];

function syncLiveTvFields(mirrorSelect) {
  const enabled = document.getElementById('live-tv-enabled');
  const fields = document.getElementById('live-tv-fields');
  if (fields && fields.style) fields.style.display = enabled && enabled.checked ? 'block' : 'none';
  if (mirrorSelect === false) return;
  const preset = document.getElementById('live-tv-preset');
  const urlInput = document.getElementById('live-tv-m3u-url');
  if (!preset || !urlInput) return;
  const url = (urlInput.value || '').trim();
  // The select mirrors the address: a preset address selects itself, any
  // other address is Custom, and a blank address selects nothing.
  if (LIVE_TV_M3U_PRESETS.includes(url)) preset.value = url;
  else if (url) preset.value = 'custom';
  else preset.value = '';
}

function onLiveTvPresetChange() {
  const preset = document.getElementById('live-tv-preset');
  const urlInput = document.getElementById('live-tv-m3u-url');
  if (preset && urlInput) {
    // Picking a preset fills the address; picking none clears it; Custom
    // leaves the address alone for hand-editing.
    if (LIVE_TV_M3U_PRESETS.includes(preset.value)) urlInput.value = preset.value;
    else if (preset.value === '') urlInput.value = '';
  }
  // Do not mirror the select back here: a user who just picked Custom
  // must keep Custom while they edit the address.
  syncLiveTvFields(false);
}

function setAccessScope(scope) {
  const scopePills = document.querySelectorAll ? document.querySelectorAll('.access-scope-section .mode-pill') : [];
  scopePills.forEach(btn => {
    const isActive = btn.getAttribute?.('data-scope') === scope;
    if (btn.classList && typeof btn.classList.toggle === 'function') {
      btn.classList.toggle('active', isActive);
    }
    if (typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-checked', isActive ? 'true' : 'false');
    }
  });
  const baseUrlInput = document.getElementById('base-url');
  const proxyUrlInput = document.getElementById('proxy-url');
  const aiomInput = document.getElementById('aiometadata-host');
  const baseUrlHelp = document.getElementById('base-url-help');
  const aiomHelp = document.getElementById('aiometa-url-help');
  const guide = document.getElementById('remote-access-guide');
  const guidePreview = document.getElementById('guide-player-preview');
  const env = (typeof cachedEnv !== 'undefined') ? cachedEnv : {};
  const aioPort = (env && env.ports && env.ports.aiostreams) || (env && env.PORT_AIOSTREAMS) || '3001';
  const aiomPort = (env && env.ports && env.ports.aiometadata) || (env && env.PORT_AIOMETADATA) || '4005';

  if (guide) {
    const tabbed = guide.parentElement?.matches?.('[data-portal-task]');
    guide.hidden = scope === 'local' && !tabbed;
    if (guide.style) guide.style.display = guide.hidden ? 'none' : 'block';
  }
  if (scope === 'local') {
    const localBase = `${location.protocol}//${location.hostname}:${aioPort}`;
    const localAiom = `${location.protocol}//${location.hostname}:${aiomPort}`;
    if (baseUrlInput && (!baseUrlInput.value || baseUrlInput.value.includes('yourdomain.com'))) {
      baseUrlInput.value = localBase;
      if (proxyUrlInput) proxyUrlInput.value = localBase;
    }
    if (aiomInput && (!aiomInput.value || aiomInput.value.includes('yourdomain.com'))) {
      aiomInput.value = localAiom;
    }
    if (baseUrlHelp) baseUrlHelp.textContent = `Use your server’s LAN address (published port ${aioPort}). No domain or tunnel required.`;
    if (aiomHelp) aiomHelp.textContent = `Use your server’s LAN address (published port ${aiomPort}) for metadata catalogs.`;
  } else {
    if (proxyUrlInput && baseUrlInput) {
      if (baseUrlInput.value && proxyUrlInput.value !== baseUrlInput.value) {
        proxyUrlInput.value = baseUrlInput.value;
      } else if (proxyUrlInput.value && baseUrlInput.value !== proxyUrlInput.value) {
        baseUrlInput.value = proxyUrlInput.value;
      }
    }
    if (guidePreview) {
      const val = (baseUrlInput && baseUrlInput.value) ? baseUrlInput.value.trim() : (proxyUrlInput && proxyUrlInput.value ? proxyUrlInput.value.trim() : 'https://watch.yourdomain.com');
      guidePreview.textContent = val.replace(/\/+$/, '');
    }
    if (baseUrlHelp) baseUrlHelp.textContent = `Use your public HTTPS address. Point your reverse proxy or tunnel to the published streaming port (${aioPort}); keep Docker service ports internal.`;
    if (aiomHelp) aiomHelp.textContent = 'Optional subdomain: only needed for native Stremio app outside home. Keep local when using the Web Player!';
    if (typeof generateProxySnippet === 'function') {
      try {
        generateProxySnippet();
      } catch (_) {}
    }
  }
}

// Source profiles: the Sources select picks the streaming sources, and the
// pair it sets matches what build_default_config already recognises
// (STREAMING_MODE + AIOMETADATA_TEMPLATE). The templates are the Tamtaro
// with/without-anime variants (our own addons and services on Tamtaro's
// structure), so the anime choice is part of the template: Debrid only
// and Debrid + Usenet take the with-anime template when anime sources are
// on and the without-anime template when they are off, and switching
// sources preserves the anime choice. Usenet-only always takes
// usenet-only.json (it has no anime variant); there the flag alone gates
// the anime presets. Hybrid is Debrid + Usenet, not a separate profile.
const TAMTARO_ANIME_TEMPLATE = 'tamtaro-aiometadata-with-anime.json';
const TAMTARO_NO_ANIME_TEMPLATE = 'tamtaro-aiometadata-without-anime.json';

// Whether anime sources are effectively on, mirroring the builder: the
// flag forces them on, the template's anime variant turns them on, and
// otherwise they default on unless Usenet-only, the flag is off, or the
// template explicitly says without-anime. (The checkboxes show the
// template-authoritative display state — see animeSourcesDisplayOn — so
// on a default install they read on with the with-anime template even
// though the flag is false; the builder-effective state is what a
// profile switch must preserve, not the checkbox.)
function templateIndicatesAnime(name) {
  const lowered = String(name || '').toLowerCase();
  return lowered.includes('anime') && !lowered.includes('without-anime');
}

// The anime checkboxes show the EFFECTIVE anime state, not the flag
// alone: a default install has flag false + the with-anime template, so
// the flag alone reads off while the presets are on. The flag forces the
// presets on in the builder (see anime_flag in setup_stack.py), so a
// true flag reads on even with the without-anime template — that state
// only arises from a hand-edited .env, since the toggle keeps flag and
// template in agreement. Otherwise the template is authoritative for
// Tamtaro variants (with-anime → on, without-anime → off) and the flag
// is the authority for other templates (usenet-only, grabberhawk).
// This differs from isAnimeSourcesOn() below, which mirrors the builder
// (the flag alone forces the presets on) and is what a profile switch
// must preserve.
function animeSourcesDisplayOn(template, flag) {
  if (String(flag || '').toLowerCase() === 'true') return true;
  const lowered = String(template || '').toLowerCase();
  if (lowered.includes('without-anime')) return false;
  if (lowered.includes('anime')) return true;
  return false;
}

function isAnimeSourcesOn() {
  const env = (typeof cachedEnv !== 'undefined' && cachedEnv) || {};
  const flag = String(env.ENABLE_ANIME_SOURCES || '').toLowerCase();
  const template = String(env.AIOMETADATA_TEMPLATE || '');
  const mode = String(env.STREAMING_MODE || 'debrid').toLowerCase();
  if (flag === 'true') return true;
  if (templateIndicatesAnime(template)) return true;
  if (mode === 'usenet' || template.includes('usenet-only')) return false;
  if (flag === 'false') return false;
  return !template.toLowerCase().includes('without-anime');
}

// The template select only lists the AIOMetadata catalog presets, so a
// profile template that is not one of them (usenet-only.json) needs its
// option added before the select can show it. The form save then writes
// the same value back, so the profile is not clobbered by a later Apply.
function ensureTemplateOption(value, label) {
  const templateSelect = document.getElementById('aiometadata-template');
  if (!templateSelect) return;
  if (!Array.from(templateSelect.options || []).some(opt => opt.value === value)) {
    if (typeof document.createElement !== 'function') return;
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    templateSelect.appendChild(opt);
  }
  templateSelect.value = value;
  if (typeof updateTemplateDisplay === 'function') updateTemplateDisplay();
}

const liveTvEnabledEl = document.getElementById('live-tv-enabled');
if (liveTvEnabledEl) {
  liveTvEnabledEl.addEventListener('change', () => syncLiveTvFields());
}
const liveTvPresetEl = document.getElementById('live-tv-preset');
if (liveTvPresetEl) {
  liveTvPresetEl.addEventListener('change', () => onLiveTvPresetChange());
}

async function generateProxySnippet() {
  const formatEl = document.getElementById('proxy-format');
  const format = formatEl ? formatEl.value : 'cloudflare';
  const proxyUrlEl = document.getElementById('proxy-url');
  const baseUrlEl = document.getElementById('base-url');
  const targetUrl = (proxyUrlEl && proxyUrlEl.value && proxyUrlEl.value.trim()) ||
                    (baseUrlEl && baseUrlEl.value && baseUrlEl.value.trim()) ||
                    (typeof window !== 'undefined' && window.location ? window.location.origin : '');
  const outputEl = document.getElementById('proxy-output');

  const snippetPanel = document.getElementById('proxy-snippet-container');
  if (snippetPanel) snippetPanel.style.display = format === 'cloudflare' ? 'none' : 'block';
  const cfPanel = document.getElementById('cloudflare-automation-panel');
  if (cfPanel) {
    cfPanel.style.display = (format === 'cloudflare') ? 'block' : 'none';
    if (format === 'cloudflare' && typeof refreshCloudflareStatus === 'function') {
      refreshCloudflareStatus();
    }
  }

  if (!outputEl) return;
  try {
    if (typeof fetch === 'undefined') return;
    const response = await fetch(`/api/proxy-config?format=${encodeURIComponent(format)}&base_url=${encodeURIComponent(targetUrl)}`);
    outputEl.textContent = response.ok ? await response.text() : `Server returned ${response.status}`;
  } catch (error) {
    outputEl.textContent = error.message;
  }
}
if (typeof window !== 'undefined') window.generateProxySnippet = generateProxySnippet;

// Cloudflare Tunnel & Automated DNS Management
let cachedCloudflareStatus = null;
let cfOriginUserEdited = false;

function parseClientTunnelToken(token) {
  if (!token || typeof token !== 'string') return null;
  let str = token.trim();
  if (!str) return null;

  // 1. Direct JSON check if someone pasted raw JSON
  if (str.startsWith('{') && str.endsWith('}')) {
    try {
      const parsed = JSON.parse(str);
      const tid = parsed.t || parsed.tunnel_id || parsed.TunnelID;
      if (tid) {
        return {
          tunnel_id: String(tid).trim(),
          account_id: String(parsed.a || parsed.account_id || parsed.AccountTag || '').trim(),
          cname_target: `${String(tid).trim()}.cfargotunnel.com`
        };
      }
    } catch (_) {}
  }

  // 2. Extract token from command flags or assignments: --token <token>, token="<token>", TOKEN=<token>
  const tokenMatch = str.match(/(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["']?)([A-Za-z0-9_.\-+/=]+)\1/i);
  if (tokenMatch) {
    str = tokenMatch[2];
  } else {
    str = str.replace(/^["']|["']$/g, '');
    const words = str.split(/\s+/);
    if (words.length > 1) {
      const longest = words.reduce((a, b) => b.length > a.length ? b : a, '');
      if (longest.length >= 20) {
        str = longest;
      }
    }
  }

  // 3. Decode base64 (standard Cloudflare token format: eyJh...)
  try {
    let b64 = str.trim().replace(/-/g, '+').replace(/_/g, '/');
    b64 += '='.repeat((4 - (b64.length % 4)) % 4);
    const decoded = (typeof atob === 'function')
      ? atob(b64)
      : (typeof Buffer !== 'undefined' ? Buffer.from(b64, 'base64').toString('utf-8') : '');
    const parsed = JSON.parse(decoded);
    const tid = parsed && (parsed.t || parsed.tunnel_id || parsed.TunnelID);
    if (parsed && tid) {
      const cleanTid = String(tid).trim();
      return {
        tunnel_id: cleanTid,
        account_id: String(parsed.a || parsed.account_id || parsed.AccountTag || '').trim(),
        cname_target: `${cleanTid}.cfargotunnel.com`,
        is_run_token: true
      };
    }
  } catch (_) {}

  // 4. Plain tunnel UUID check (e.g. 84144369-15de-4d76-a2a5-48faea71a4f0 or 84144369-15de-4d76-a2a5-48faea71a4f0.cfargotunnel.com)
  const uuidMatch = str.match(/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i);
  if (uuidMatch) {
    const tid = uuidMatch[1].toLowerCase();
    return {
      tunnel_id: tid,
      account_id: '',
      cname_target: `${tid}.cfargotunnel.com`,
      is_run_token: false
    };
  }

  return null;
}
if (typeof window !== 'undefined') window.parseClientTunnelToken = parseClientTunnelToken;

function updateClientTokenPreview() {
  const tokenInput = document.getElementById('cf-tunnel-token');
  const previewBox = document.getElementById('cf-token-meta-preview');
  const previewText = document.getElementById('cf-token-meta-text');
  const cnameCard = document.getElementById('cf-cname-guide-card');
  const cnameTargetEl = document.getElementById('cf-cname-target');
  const cnameSubdomainEl = document.getElementById('cf-cname-subdomain');
  const proxyUrlInput = document.getElementById('proxy-url');
  const baseUrlInput = document.getElementById('base-url');
  if (!tokenInput) return;

  const raw = tokenInput.value ? tokenInput.value.trim() : '';
  const meta = parseClientTunnelToken(raw)
    || (cachedCloudflareStatus && cachedCloudflareStatus.tunnel_metadata?.valid ? cachedCloudflareStatus.tunnel_metadata : null)
    || (typeof cachedEnv !== 'undefined' && cachedEnv?.CLOUDFLARE_TUNNEL_METADATA?.valid ? cachedEnv.CLOUDFLARE_TUNNEL_METADATA : null);

  if (meta && (meta.tunnel_id || meta.cname_target)) {
    const target = meta.cname_target || `${meta.tunnel_id}.cfargotunnel.com`;
    let previewContent = `Tunnel ID: <code>${escapeHtml(meta.tunnel_id || 'valid')}</code> · CNAME Target: <code>${escapeHtml(target)}</code>`;
    if (meta.is_run_token === false) {
      previewContent += ` <span style="color:var(--amber);font-size:11px;">(UUID detected — paste full token for connector)</span>`;
    }
    if (previewText) previewText.innerHTML = previewContent;
    if (previewBox) previewBox.style.display = 'block';

    if (cnameCard) {
      cnameCard.style.display = 'block';
      if (cnameTargetEl) cnameTargetEl.textContent = target;
      const hostUrl = (proxyUrlInput?.value?.trim()) || (baseUrlInput?.value?.trim()) || '';
      const ipWarningEl = document.getElementById('cf-cname-ip-warning');
      const isLocalOrIp = (h) => {
        if (!h) return true;
        const lower = h.toLowerCase();
        if (lower === 'localhost' || lower.endsWith('.local') || lower.includes(':')) return true;
        return /^\d{1,3}(\.\d{1,3}){3}$/.test(lower);
      };
      if (cnameSubdomainEl) {
        if (hostUrl) {
          try {
            const parsed = new URL(hostUrl.startsWith('http') ? hostUrl : `https://${hostUrl}`);
            if (isLocalOrIp(parsed.hostname)) {
              cnameSubdomainEl.textContent = '<subdomain>';
              if (ipWarningEl) {
                ipWarningEl.textContent = `Your Streaming address is still a local address (${parsed.hostname}). Enter your public subdomain above (e.g. https://watch.yourdomain.com) to fill in the DNS Name.`;
                ipWarningEl.hidden = false;
              }
            } else {
              const parts = parsed.hostname.split('.');
              cnameSubdomainEl.textContent = parts.length > 2 ? parts.slice(0, -2).join('.') : '@';
              if (ipWarningEl) ipWarningEl.hidden = true;
            }
          } catch (_) {
            cnameSubdomainEl.textContent = 'watch';
            if (ipWarningEl) ipWarningEl.hidden = true;
          }
        } else {
          cnameSubdomainEl.textContent = 'watch';
          if (ipWarningEl) ipWarningEl.hidden = true;
        }
      }
    }
  } else {
    if (previewBox) previewBox.style.display = 'none';
    if (cnameCard) cnameCard.style.display = 'none';
  }
}
if (typeof window !== 'undefined') window.updateClientTokenPreview = updateClientTokenPreview;

function isUnreachablePort3000Origin(url) {
  if (!url || typeof url !== 'string') return false;
  return /:3000(\/|$)/i.test(url.trim()) || /\baiostreams:3000\b/i.test(url.trim());
}

function syncOriginPresetFromValue(value) {
  const presetEl = document.getElementById('cf-origin-preset');
  if (!presetEl) return;
  const trimmed = String(value || '').trim();
  if (!trimmed) {
    presetEl.value = '';
    return;
  }
  const options = Array.isArray(presetEl.options)
    ? presetEl.options
    : (presetEl.options ? Array.from(presetEl.options) : []);
  const match = options.find(opt => opt && opt.value === trimmed);
  presetEl.value = match ? trimmed : 'custom';
}

function updateCloudflareOriginWarning(statusRes) {
  const warnBox = document.getElementById('cf-origin-warning');
  const originInput = document.getElementById('cf-origin-target');
  if (!warnBox) return;

  const status = statusRes || cachedCloudflareStatus || {};
  const recommended = status.recommended_origin || 'http://host.docker.internal:3001';
  const detected = status.detected_origin || '';
  const currentVal = (originInput && originInput.value ? originInput.value.trim() : '') || '';
  const connectorMode = status.connector_mode || '';
  const isExternal = Boolean(status.has_external || connectorMode === 'external_host' || connectorMode === 'external_bridge');
  const currentIs3000 = isUnreachablePort3000Origin(currentVal);
  const detectedIs3000 = isUnreachablePort3000Origin(detected);
  const recommendedIs3001 = /:3001(\/|$)/.test(recommended);

  let html = '';
  let level = 'info';

  if (currentIs3000 && (isExternal || recommendedIs3001)) {
    level = 'danger';
    html = `<strong>⚠️ Unreachable Origin (:3000):</strong> <code>${escapeHtml(currentVal)}</code> is only reachable inside the private <code>stremio-net</code> Docker network. External Cloudflare connectors cannot reach <code>aiostreams:3000</code> and will return HTTP 502. Use <code>${escapeHtml(recommended)}</code> (port <code>:3001</code>) instead.`;
  } else if (detectedIs3000 && recommendedIs3001) {
    level = 'warn';
    html = `<strong>⚠️ Stale :3000 Origin Detected:</strong> Existing origin <code>${escapeHtml(detected)}</code> is unreachable from external connectors. Origin target is pre-filled with <code>${escapeHtml(recommended)}</code> — click <strong>Push DNS to Cloudflare 🚀</strong> to repair ingress rules to <code>:3001</code>.`;
  } else if (status.origin_warning) {
    level = 'warn';
    html = `<strong>⚠️ Origin Notice:</strong> ${escapeHtml(status.origin_warning)}`;
  } else if (isExternal) {
    level = 'info';
    html = `<strong>☁️ External Connector Active (${escapeHtml(connectorMode || 'external')}):</strong> Route Cloudflare Zero Trust Public Hostname to <code>${escapeHtml(recommended)}</code> (port <code>:3001</code>), never <code>aiostreams:3000</code>.`;
  }

  if (html) {
    warnBox.innerHTML = html;
    warnBox.style.display = 'block';
    if (warnBox.classList && typeof warnBox.classList.remove === 'function' && typeof warnBox.classList.add === 'function') {
      warnBox.classList.remove('cf-origin-warning-danger', 'cf-origin-warning-info');
      if (level === 'danger') warnBox.classList.add('cf-origin-warning-danger');
      else if (level === 'info') warnBox.classList.add('cf-origin-warning-info');
    }
  } else {
    warnBox.innerHTML = '';
    warnBox.style.display = 'none';
  }
}

function populateCloudflareOriginControls(statusRes) {
  const originInput = document.getElementById('cf-origin-target');
  const datalist = document.getElementById('cf-origin-candidates');
  const presetEl = document.getElementById('cf-origin-preset');
  const candidates = Array.isArray(statusRes?.origin_candidates) && statusRes.origin_candidates.length > 0
    ? statusRes.origin_candidates
    : [
        { label: 'External Bridge / DinD (:3001)', url: 'http://host.docker.internal:3001' },
        { label: 'Host-Network Connector (:3001)', url: 'http://127.0.0.1:3001' },
        { label: 'Built-in aio-tunnel (:3000)', url: 'http://aiostreams:3000' }
      ];

  if (datalist) {
    datalist.innerHTML = candidates
      .filter(c => c && c.url)
      .map(c => `<option value="${escapeHtml(c.url)}" label="${escapeHtml(c.label || c.url)}"></option>`)
      .join('');
  }

  if (presetEl && typeof presetEl.innerHTML === 'string') {
    const prevVal = presetEl.value;
    const seen = new Set();
    const optionHtml = ['<option value="">Auto (Recommended)</option>'];
    candidates.forEach(c => {
      if (!c || !c.url || seen.has(c.url)) return;
      seen.add(c.url);
      const shortUrl = String(c.url).replace(/^https?:\/\//i, '');
      const shortLabel = c.label ? String(c.label).split('(')[0].trim() : '';
      optionHtml.push(`<option value="${escapeHtml(c.url)}">${escapeHtml(shortUrl)}${shortLabel ? ` (${escapeHtml(shortLabel)})` : ''}</option>`);
    });
    optionHtml.push('<option value="custom">Custom origin URL…</option>');
    presetEl.innerHTML = optionHtml.join('');
    if (prevVal) presetEl.value = prevVal;
  }

  if (originInput) {
    const recommended = statusRes?.recommended_origin || '';
    if (recommended && (!cfOriginUserEdited || !originInput.value || !originInput.value.trim())) {
      originInput.value = recommended;
    }
    if (recommended) {
      originInput.placeholder = recommended;
    }
    syncOriginPresetFromValue(originInput.value);
  }

  updateCloudflareOriginWarning(statusRes);
}

async function refreshCloudflareStatus() {
  const banner = document.getElementById('cf-connectors-banner');
  const body = document.getElementById('cf-connectors-body');

  try {
    if (body) body.innerHTML = '<em>Scanning Docker for Cloudflare connectors…</em>';
    if (banner && body) banner.style.display = 'block';

    const res = await api('/api/cloudflare/status');
    cachedCloudflareStatus = res;

    const tokenInput = document.getElementById('cf-tunnel-token');
    if (tokenInput && !tokenInput.value) {
      if (res.token_configured) {
        tokenInput.placeholder = 'Saved · enter to replace';
      } else {
        tokenInput.placeholder = 'eyJhIjoi... (paste token from Cloudflare Zero Trust)';
      }
    }

    populateCloudflareOriginControls(res);
    updateClientTokenPreview();

    if (!body) return;

    const hostBadge = document.getElementById('cf-host-badge');
    const hintBox = document.getElementById('cf-detected-hint');
    const recommendedOrigin = res.recommended_origin || `http://${res.current_host || '127.0.0.1'}:3001`;

    let html = '';
    if (res.has_external && res.external_connectors && res.external_connectors.length > 0) {
      const primary = res.external_connectors[0].name || 'Connector';
      if (hostBadge) {
        hostBadge.textContent = `☁️ ${primary}`;
        hostBadge.style.display = 'inline-block';
        hostBadge.title = `Detected running host connector: ${primary}`;
      }
      if (hintBox) {
        hintBox.innerHTML = `💡 Detected running Cloudflare connector <strong>${escapeHtml(primary)}</strong> on this Docker host. Recommended origin: <code>${escapeHtml(recommendedOrigin)}</code>. Switch to <strong>Remote Access</strong> to route or repair DNS.`;
        hintBox.style.display = 'block';
      }

      html += '<div style="color:var(--accent-cyan);font-weight:700;margin-bottom:6px;">☁️ Detected External Cloudflare Connector on Host:</div>';
      res.external_connectors.forEach(c => {
        html += `<div class="cf-connector-item">
          <span><strong>${escapeHtml(c.name)}</strong> <span style="color:var(--text-muted);font-size:11px;">(${escapeHtml(c.image)})</span></span>
          <span style="color:var(--green);font-weight:600;">${escapeHtml(c.status || c.state)}</span>
        </div>`;
      });
      html += `<div style="font-size:11.5px;color:var(--text-muted);margin-top:8px;line-height:1.4;">
        💡 <strong>Host Connector Advice:</strong> Point your Cloudflare Public Hostname to <code>${escapeHtml(recommendedOrigin)}</code> (AIOStreams published port <code>:3001</code> — <code>aiostreams:3000</code> is unreachable from external connectors), OR click <strong>Push DNS to Cloudflare 🚀</strong> below to apply/repair the ingress rule automatically.
      </div>`;
    } else {
      if (hostBadge) hostBadge.style.display = 'none';
      if (hintBox) hintBox.style.display = 'none';
      if (res.local_tunnel && (res.local_tunnel.state === 'running' || String(res.local_tunnel.status || '').toLowerCase().includes('up'))) {
        html += `<div style="color:var(--green);font-weight:700;">✓ Local aio-tunnel container is running (Origin: <code>${escapeHtml(recommendedOrigin)}</code>). Remote connectivity is not verified.</div>
                 <div style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">Status: ${escapeHtml(res.local_tunnel.status)}</div>`;
      } else if (res.token_configured) {
        html += `<div style="color:var(--amber);font-weight:600;">⚠️ Tunnel token is saved, but local container aio-tunnel is stopped. Click 'Start' below to route traffic.</div>`;
      } else {
        html += `<div style="color:var(--text-muted);font-size:12px;">ℹ️ No running Cloudflare connectors detected. Enter your Tunnel Token below and click 'Start'. Recommended origin: <code>${escapeHtml(recommendedOrigin)}</code>.</div>`;
      }
    }

    if (res.origin_warning) {
      html += `<div style="margin-top:6px;color:var(--amber);font-size:11.5px;">⚠️ ${escapeHtml(res.origin_warning)}</div>`;
    }

    body.innerHTML = html;
    if (banner) banner.style.display = 'block';
    return true;
  } catch (err) {
    if (body) body.innerHTML = `<span style="color:var(--red);">⚠️ Could not scan Docker host: ${escapeHtml(err.message)}</span>`;
    return false;
  }
}
if (typeof window !== 'undefined') window.refreshCloudflareStatus = refreshCloudflareStatus;

function updateGuidePlayerPreview() {
  const baseUrlInput = document.getElementById('base-url');
  const proxyUrlInput = document.getElementById('proxy-url');
  const preview = document.getElementById('guide-player-preview');
  const val = (baseUrlInput && baseUrlInput.value) ? baseUrlInput.value.trim() : (proxyUrlInput && proxyUrlInput.value ? proxyUrlInput.value.trim() : 'https://watch.yourdomain.com');
  const clean = val.replace(/\/+$/, '');
  if (preview) {
    preview.textContent = clean;
  }
  if (typeof updateClientTokenPreview === 'function') {
    try {
      updateClientTokenPreview();
    } catch (_) {}
  }
}

function syncBaseToProxy() {
  const baseUrlInput = document.getElementById('base-url');
  const proxyUrlInput = document.getElementById('proxy-url');
  if (baseUrlInput && proxyUrlInput && proxyUrlInput.value !== baseUrlInput.value) {
    proxyUrlInput.value = baseUrlInput.value;
  }
  updateGuidePlayerPreview();
}

function syncProxyToBase() {
  const baseUrlInput = document.getElementById('base-url');
  const proxyUrlInput = document.getElementById('proxy-url');
  if (baseUrlInput && proxyUrlInput && baseUrlInput.value !== proxyUrlInput.value) {
    baseUrlInput.value = proxyUrlInput.value;
    if (typeof Event !== 'undefined' && typeof baseUrlInput.dispatchEvent === 'function') {
      try {
        baseUrlInput.dispatchEvent(new Event('input'));
      } catch (_) {}
    }
  }
  updateGuidePlayerPreview();
}

const copyGuidePlayerBtn = document.getElementById('btn-copy-guide-player-url');
if (copyGuidePlayerBtn) {
  copyGuidePlayerBtn.addEventListener('click', (e) => {
    const preview = document.getElementById('guide-player-preview');
    const text = (preview && preview.textContent && preview.textContent.trim()) ||
                 document.getElementById('base-url')?.value?.trim() ||
                 document.getElementById('proxy-url')?.value?.trim() ||
                 'https://watch.yourdomain.com';
    copyToClipboard(text, 'Remote Web Player URL copied!', e.currentTarget);
  });
}

const baseUrlEl = document.getElementById('base-url');
if (baseUrlEl) {
  baseUrlEl.addEventListener('input', () => {
    syncBaseToProxy();
  });
  baseUrlEl.addEventListener('change', () => {
    syncBaseToProxy();
    const guide = document.getElementById('remote-access-guide');
    if (guide && guide.style && guide.style.display !== 'none' && !guide.hidden) {
      if (typeof generateProxySnippet === 'function') generateProxySnippet();
    }
  });
}

const proxyUrlEl = document.getElementById('proxy-url');
if (proxyUrlEl) {
  proxyUrlEl.addEventListener('input', () => {
    syncProxyToBase();
  });
  proxyUrlEl.addEventListener('change', () => {
    syncProxyToBase();
    const guide = document.getElementById('remote-access-guide');
    if (guide && guide.style && guide.style.display !== 'none' && !guide.hidden) {
      if (typeof generateProxySnippet === 'function') generateProxySnippet();
    }
  });
}

document.getElementById('btn-scan-cf-connectors')?.addEventListener('click', async (e) => {
  const btn = e?.currentTarget || document.getElementById('btn-scan-cf-connectors');
  await withBusy(btn, 'Scanning…', async () => {
    const ok = await refreshCloudflareStatus();
    if (ok) notify('Scanned Docker host for Cloudflare connectors ↻');
    else notify('Could not scan Docker host for Cloudflare connectors.', true);
  });
});

document.getElementById('cf-tunnel-token')?.addEventListener('input', () => {
  updateClientTokenPreview();
});

document.getElementById('cf-origin-target')?.addEventListener('input', (e) => {
  cfOriginUserEdited = true;
  syncOriginPresetFromValue(e.currentTarget?.value ?? e.target?.value ?? '');
  updateCloudflareOriginWarning(cachedCloudflareStatus);
});

document.getElementById('cf-origin-preset')?.addEventListener('change', (e) => {
  const selected = e.currentTarget?.value ?? e.target?.value ?? '';
  const originInput = document.getElementById('cf-origin-target');
  if (!originInput) return;
  if (selected === '') {
    cfOriginUserEdited = false;
    originInput.value = cachedCloudflareStatus?.recommended_origin || 'http://host.docker.internal:3001';
  } else if (selected !== 'custom') {
    cfOriginUserEdited = true;
    originInput.value = selected;
  } else if (typeof originInput.focus === 'function') {
    originInput.focus();
  }
  updateCloudflareOriginWarning(cachedCloudflareStatus);
});

document.getElementById('btn-save-cf-token')?.addEventListener('click', async (e) => {
  const btn = e?.currentTarget || document.getElementById('btn-save-cf-token');
  const input = document.getElementById('cf-tunnel-token');
  let token = input ? input.value.trim() : '';
  if (!token) {
    const savedEnv = typeof cachedEnv !== 'undefined' ? cachedEnv : null;
    if (cachedCloudflareStatus?.token_configured || input?.placeholder?.includes('Saved') || savedEnv?.CLOUDFLARE_TUNNEL_TOKEN_SAVED) {
      notify('✓ Cloudflare Tunnel Token is already saved in configuration! (To replace, type a new token here.)');
    } else {
      notify('Enter a Cloudflare Tunnel Token in the input box above to save.', true);
    }
    return;
  }
  const tokenMatch = token.match(/(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["']?)([A-Za-z0-9_.\-+/=]+)\1/i);
  if (tokenMatch) {
    token = tokenMatch[2];
  } else {
    token = token.replace(/^["']|["']$/g, '').trim();
    const words = token.split(/\s+/);
    if (words.length > 1) {
      const longest = words.reduce((a, b) => b.length > a.length ? b : a, '');
      if (longest.length >= 20) token = longest;
    }
  }

  const parsed = parseClientTunnelToken(token);
  if (parsed && parsed.is_run_token === false) {
    notify('⚠️ Notice: You entered a Tunnel UUID. Cloudflared needs the full base64 token starting with eyJh... to authenticate the container.', true);
  }

  await withBusy(btn, 'Saving…', async () => {
    try {
      await api('/api/save-env', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ CLOUDFLARE_TUNNEL_TOKEN: token })
      });
      notify('✓ Cloudflare Tunnel Token saved to configuration! 💾');
      input.value = '';
      input.placeholder = 'Saved · enter to replace';
      if (input.dataset) input.dataset.saved = 'true';
      const cfTokenSavedEl = document.getElementById('cf-tunnel-token-saved');
      if (cfTokenSavedEl) {
        cfTokenSavedEl.textContent = 'SAVED';
        cfTokenSavedEl.hidden = false;
      }
      if (typeof cachedEnv !== 'undefined' && cachedEnv) {
        cachedEnv.CLOUDFLARE_TUNNEL_TOKEN_SAVED = true;
      }
      // Automatically trigger local tunnel start if it is a run token
      if (!parsed || parsed.is_run_token !== false) {
        try {
          await api('/api/cloudflare/tunnel', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'start' })
          });
        } catch (_) {}
      }
      await refreshCloudflareStatus();
    } catch (err) {
      notify(`Failed to save tunnel token: ${err.message}`, true);
    }
  });
});

document.getElementById('btn-start-cf-tunnel')?.addEventListener('click', async (e) => {
  const btn = e.currentTarget;
  const tokenInput = document.getElementById('cf-tunnel-token');
  let tokenVal = tokenInput ? tokenInput.value.trim() : '';

  const savedEnvStart = typeof cachedEnv !== 'undefined' ? cachedEnv : null;
  if (!tokenVal && !cachedCloudflareStatus?.token_configured && !tokenInput?.placeholder?.includes('Saved') && !savedEnvStart?.CLOUDFLARE_TUNNEL_TOKEN_SAVED) {
    notify('Please enter your Cloudflare Tunnel Token in the input box above before starting the tunnel.', true);
    if (tokenInput && typeof tokenInput.focus === 'function') tokenInput.focus();
    return;
  }

  await withBusy(btn, 'Starting…', async () => {
    try {
      if (tokenVal) {
        const tokenMatch = tokenVal.match(/(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["']?)([A-Za-z0-9_.\-+/=]+)\1/i);
        if (tokenMatch) {
          tokenVal = tokenMatch[2];
        } else {
          tokenVal = tokenVal.replace(/^["']|["']$/g, '').trim();
          const words = tokenVal.split(/\s+/);
          if (words.length > 1) {
            const longest = words.reduce((a, b) => b.length > a.length ? b : a, '');
            if (longest.length >= 20) tokenVal = longest;
          }
        }
        try {
          await api('/api/save-env', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ CLOUDFLARE_TUNNEL_TOKEN: tokenVal })
          });
          tokenInput.value = '';
          tokenInput.placeholder = 'Saved · enter to replace';
          if (typeof cachedEnv !== 'undefined' && cachedEnv) {
            cachedEnv.CLOUDFLARE_TUNNEL_TOKEN_SAVED = true;
          }
        } catch (_) {}
      }

      const startPayload = { action: 'start' };
      if (tokenVal) startPayload.token = tokenVal;
      const res = await api('/api/cloudflare/tunnel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(startPayload)
      });
      notify(res?.success ? '✓ Local Cloudflare tunnel container (aio-tunnel) is active and running!' : `Tunnel start failed: ${res?.error || 'Unknown error'}`, !res?.success);
      await refreshCloudflareStatus();
    } catch (err) {
      notify(`Could not start tunnel: ${err.message}`, true);
    }
  });
});

async function runCloudflareTunnelAction(action, btn, pendingLabel, successMsg) {
  if (!btn) return;
  return withBusy(btn, pendingLabel, async () => {
    try {
      const res = await api('/api/cloudflare/tunnel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action })
      });
      notify(res?.success ? successMsg : `Tunnel ${action} failed: ${res?.error || 'Unknown error'}`, !res?.success);
      await refreshCloudflareStatus();
    } catch (err) {
      notify(`Could not ${action} tunnel: ${err.message}`, true);
    }
  });
}

document.getElementById('btn-stop-cf-tunnel')?.addEventListener('click', e => {
  return runCloudflareTunnelAction('stop', e.currentTarget, 'Stopping…', '✓ Local Cloudflare tunnel stopped.');
});

document.getElementById('btn-restart-cf-tunnel')?.addEventListener('click', e => {
  return runCloudflareTunnelAction('restart', e.currentTarget, 'Restarting…', '✓ Local Cloudflare tunnel restarted.');
});

document.getElementById('btn-copy-cf-cname')?.addEventListener('click', (e) => {
  const targetEl = document.getElementById('cf-cname-target');
  const target = targetEl ? targetEl.textContent.trim() : '';
  if (target && !target.includes('<tunnel_id>')) {
    copyToClipboard(target, `Copied CNAME target: ${target}`, e.currentTarget);
  } else {
    notify('Enter your Cloudflare Tunnel Token in the box above to resolve your unique CNAME target.', true);
  }
});

document.getElementById('btn-push-cf-dns')?.addEventListener('click', async (e) => {
  const btn = e.currentTarget;
  const apiTokenInput = document.getElementById('cf-api-token');
  const zoneIdInput = document.getElementById('cf-zone-id');
  const tunnelTokenInput = document.getElementById('cf-tunnel-token');
  const proxyUrlInput = document.getElementById('proxy-url');
  const baseUrlInput = document.getElementById('base-url');
  const resultBox = document.getElementById('cf-dns-result');

  let rawHostname = (baseUrlInput?.value?.trim()) || (proxyUrlInput?.value?.trim()) || '';
  let hostname = rawHostname;
  if (hostname) {
    try {
      const parsed = new URL(hostname.startsWith('http') ? hostname : `https://${hostname}`);
      hostname = parsed.hostname;
    } catch (_) {}
  }
  if (!hostname) {
    notify('Enter your Web Player public address or external domain above before pushing DNS.', true);
    (proxyUrlInput || baseUrlInput)?.focus?.();
    return;
  }

  const isLocalHost = !hostname ||
    hostname === 'localhost' ||
    hostname === '127.0.0.1' ||
    hostname === '::1' ||
    hostname === '0.0.0.0' ||
    hostname.startsWith('192.168.') ||
    hostname.startsWith('10.') ||
    hostname.endsWith('.local') ||
    hostname.endsWith('.internal') ||
    hostname.endsWith('.lan') ||
    hostname.endsWith('.home.arpa') ||
    /^172\.(1[6-9]|2[0-9]|3[0-1])\./.test(hostname) ||
    /^169\.254\./.test(hostname);

  if (isLocalHost) {
    notify('Cloudflare DNS requires a public domain name (e.g. https://watch.yourdomain.com), not a local IP address.', true);
    (proxyUrlInput || baseUrlInput)?.focus?.();
    return;
  }

  const savedEnvPush = typeof cachedEnv !== 'undefined' ? cachedEnv : null;
  const apiToken = apiTokenInput ? apiTokenInput.value.trim() : '';
  const isApiTokenSaved = !!(savedEnvPush?.CLOUDFLARE_API_TOKEN_SAVED || apiTokenInput?.placeholder?.includes('Saved'));
  if (!apiToken && !isApiTokenSaved) {
    notify('Enter a Cloudflare API Token (Zone:DNS:Edit permission) in the field below.', true);
    if (apiTokenInput && typeof apiTokenInput.focus === 'function') apiTokenInput.focus();
    return;
  }

  let tunnelToken = tunnelTokenInput?.value?.trim() || '';
  if (tunnelToken) {
    const tokenMatch = tunnelToken.match(/(?:--token(?:\s+|=)|(?:^|\s)[A-Za-z_]*TOKEN=)(["']?)([A-Za-z0-9_.\-+/=]+)\1/i);
    if (tokenMatch) {
      tunnelToken = tokenMatch[2];
    } else {
      tunnelToken = tunnelToken.replace(/^["']|["']$/g, '').trim();
    }
  }

  let cnameTarget = '';
  if (tunnelToken) {
    const parsed = parseClientTunnelToken(tunnelToken);
    if (parsed && parsed.cname_target) {
      cnameTarget = parsed.cname_target;
    }
  }
  if (!cnameTarget) {
    const meta = (cachedCloudflareStatus && cachedCloudflareStatus.tunnel_metadata?.valid ? cachedCloudflareStatus.tunnel_metadata : null)
      || (typeof cachedEnv !== 'undefined' && cachedEnv?.CLOUDFLARE_TUNNEL_METADATA?.valid ? cachedEnv.CLOUDFLARE_TUNNEL_METADATA : null);
    if (meta && (meta.cname_target || meta.tunnel_id)) {
      cnameTarget = meta.cname_target || `${meta.tunnel_id}.cfargotunnel.com`;
    }
  }
  if (!cnameTarget) {
    const cnameEl = document.getElementById('cf-cname-target');
    const text = cnameEl?.textContent ? cnameEl.textContent.trim() : '';
    if (text && !text.includes('<tunnel_id>') && text.includes('.cfargotunnel.com')) {
      cnameTarget = text;
    }
  }

  const zoneId = (zoneIdInput?.value ? zoneIdInput.value.trim() : '') || (savedEnvPush?.CLOUDFLARE_ZONE_ID || '');
  const originInput = document.getElementById('cf-origin-target');
  const serviceUrl = (originInput && originInput.value ? originInput.value.trim() : '') || (cachedCloudflareStatus?.recommended_origin || '');

  await withBusy(btn, 'Pushing DNS…', async () => {
    if (resultBox) {
      resultBox.style.display = 'block';
      resultBox.innerHTML = '<em>Connecting to Cloudflare API…</em>';
    }

  try {
    const payload = {
      api_token: apiToken,
      hostname: hostname,
      tunnel_token: tunnelToken,
      zone_id: zoneId
    };
    if (cnameTarget) {
      payload.cname_target = cnameTarget;
    }
    if (serviceUrl) {
      payload.service_url = serviceUrl;
    }

    const res = await api('/api/cloudflare/push-dns', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    if (res.success) {
      if (res.tunnel_started) {
        notify('✓ Cloudflare DNS CNAME pushed & local tunnel started. Remote connectivity is not verified.');
      } else if (res.external_connector_active) {
        notify('✓ Cloudflare DNS & origin rule pushed for your external connector.');
      } else {
        notify('✓ Cloudflare DNS CNAME pushed successfully! 🚀');
      }
      await refreshCloudflareStatus();
      const syncedBase = res.recommended_base_url || res.BASE_URL || '';
      if (res.base_url_synced && syncedBase) {
        if (baseUrlInput) baseUrlInput.value = syncedBase;
        if (proxyUrlInput) proxyUrlInput.value = syncedBase;
        if (typeof cachedEnv !== 'undefined' && cachedEnv) cachedEnv.BASE_URL = syncedBase;
        if (typeof updateGuidePlayerPreview === 'function') updateGuidePlayerPreview();
      }
      if (resultBox) {
        resultBox.style.display = 'block';
        const appliedOrigin = res.service_url || serviceUrl;
        let statusHtml = `<span style="color:var(--green);font-weight:700;">✓ ${escapeHtml(res.message)}</span>
          <div style="margin-top:4px;color:var(--text-muted);font-size:11.5px;">
            Hostname: <code>${escapeHtml(res.hostname)}</code> &rarr; Target: <code>${escapeHtml(res.cname_target)}</code> (Zone: <code>${escapeHtml(res.zone_name)}</code>, Proxied: ON)${appliedOrigin ? ` · Origin: <code>${escapeHtml(appliedOrigin)}</code>` : ''}
          </div>`;
        if (res.repaired || res.ingress_action === 'repaired') {
          statusHtml += `<div style="margin-top:6px;padding:6px 10px;background:var(--green-bg);border:1px solid color-mix(in srgb, var(--green) 30%, transparent);border-radius:6px;font-size:11.5px;color:var(--green);">
            ✓ Repaired stale Cloudflare ingress rule${res.previous_service_url ? ` from <code>${escapeHtml(res.previous_service_url)}</code>` : ''} to <code>${escapeHtml(appliedOrigin)}</code>.
          </div>`;
        }
        if (res.ingress_error) {
          statusHtml += `<div style="margin-top:6px;padding:6px 10px;background:var(--red-bg);border:1px solid color-mix(in srgb, var(--red) 35%, transparent);border-radius:6px;font-size:11.5px;color:var(--red);">
            ⚠️ Ingress update note: ${escapeHtml(res.ingress_error)}
          </div>`;
        }
        if (res.base_url_synced && syncedBase) {
          statusHtml += `<div id="cf-base-url-mismatch-box" class="cf-base-url-sync-ok" role="status">
            ✓ Synced <code>BASE_URL</code> to <code>${escapeHtml(syncedBase)}</code> for Usenet &amp; Jellyfin stream URLs.
          </div>`;
        } else if (res.base_url_mismatch && res.recommended_base_url) {
          const currentBase = res.current_base_url || 'http://localhost:3001';
          const recommendedBase = res.recommended_base_url;
          statusHtml += `<div id="cf-base-url-mismatch-box" class="cf-origin-warning" style="margin-top:8px;" role="status" aria-live="polite">
            <div><strong>⚠️ BASE_URL Mismatch Detected:</strong> Saved <code>BASE_URL</code> is <code>${escapeHtml(currentBase)}</code>, so Usenet &amp; Jellyfin stream URLs will stay local instead of <code>${escapeHtml(recommendedBase)}</code>.</div>
            <div style="margin-top:6px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              <button type="button" id="btn-sync-cf-base-url" class="mini-action-btn" data-recommended-base-url="${escapeHtml(recommendedBase)}" aria-label="Sync BASE_URL to ${escapeHtml(recommendedBase)}">Sync BASE_URL to ${escapeHtml(recommendedBase)}</button>
              <span id="cf-base-url-mismatch-status" style="font-size:11.5px;"></span>
            </div>
          </div>`;
        }
        if (!res.tunnel_started && !res.external_connector_active) {
          statusHtml += `<div style="margin-top:8px;padding:8px 10px;background:var(--amber-bg);border:1px solid color-mix(in srgb, var(--amber) 30%, transparent);border-radius:6px;font-size:12px;color:var(--amber);">
            <strong>⚠️ 502 Bad Gateway Prevention:</strong> DNS is pointing to Cloudflare, but local connector startup was not confirmed. Check its status and logs, then use <strong>Start</strong> if needed. A running connector alone does not verify the origin service.
          </div>`;
        } else if (res.external_connector_active) {
          statusHtml += `<div style="margin-top:8px;padding:8px 10px;background:var(--green-bg);border:1px solid color-mix(in srgb, var(--green) 30%, transparent);border-radius:6px;font-size:12px;color:var(--green);">
            ✓ DNS &amp; origin rule pushed for your active external connector without starting a duplicate <code>aio-tunnel</code>.
          </div>`;
        }
        resultBox.innerHTML = statusHtml;
        const syncBaseBtn = resultBox.querySelector?.('#btn-sync-cf-base-url');
        if (syncBaseBtn && typeof syncBaseBtn.addEventListener === 'function') {
          syncBaseBtn.addEventListener('click', async (syncEvt) => {
            const targetBtn = syncEvt?.currentTarget || syncBaseBtn;
            const targetBaseUrl = targetBtn.dataset?.recommendedBaseUrl
              || targetBtn.getAttribute?.('data-recommended-base-url')
              || res.recommended_base_url;
            const mismatchBox = resultBox.querySelector?.('#cf-base-url-mismatch-box');
            const mismatchStatus = resultBox.querySelector?.('#cf-base-url-mismatch-status');
            if (!targetBaseUrl) return;
            await withBusy(targetBtn, 'Syncing BASE_URL…', async () => {
              if (mismatchStatus) mismatchStatus.textContent = 'Saving BASE_URL…';
              try {
                const saveRes = await api('/api/save-env', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ BASE_URL: targetBaseUrl })
                });
                if (saveRes && saveRes.success === false) {
                  throw new Error(saveRes.error || 'Failed to save BASE_URL');
                }
                if (baseUrlInput) baseUrlInput.value = targetBaseUrl;
                if (proxyUrlInput) proxyUrlInput.value = targetBaseUrl;
                if (typeof cachedEnv !== 'undefined' && cachedEnv) cachedEnv.BASE_URL = targetBaseUrl;
                if (typeof updateGuidePlayerPreview === 'function') updateGuidePlayerPreview();
                if (mismatchBox) {
                  mismatchBox.className = 'cf-base-url-sync-ok';
                  mismatchBox.innerHTML = `✓ Saved <code>BASE_URL</code> as <code>${escapeHtml(targetBaseUrl)}</code>. Click <strong>Connect my stack</strong> if containers need to reload the updated environment.`;
                }
                notify(`✓ Synced BASE_URL to ${targetBaseUrl}`);
              } catch (syncErr) {
                if (mismatchStatus) {
                  mismatchStatus.innerHTML = `<span style="color:var(--red);">✗ ${escapeHtml(syncErr.message)}</span>`;
                }
                notify(`Failed to sync BASE_URL: ${syncErr.message}`, true);
              }
            });
          });
        }
      }
    } else {
      throw new Error(res.error || 'Failed to push DNS record');
    }
  } catch (err) {
    notify(`Cloudflare DNS push failed: ${err.message}`, true);
    if (resultBox) {
      resultBox.style.display = 'block';
      resultBox.innerHTML = `<span style="color:var(--red);font-weight:700;">✗ ${escapeHtml(err.message)}</span>`;
    }
  }
  });
});

function renderReachabilityResults(res, resultsEl, summaryEl, statusDotEl) {
  const checks = Array.isArray(res?.checks) ? res.checks : [];
  const statusOf = check => {
    const status = String(check?.status || (check?.ok === true ? 'ok' : (check?.ok === false ? 'fail' : 'warn'))).toLowerCase();
    return ['ok', 'fail', 'warn', 'skipped'].includes(status) ? status : (check?.ok === false ? 'fail' : 'warn');
  };
  const count = status => checks.filter(check => statusOf(check) === status).length;
  const failed = count('fail'), warnings = count('warn'), passed = count('ok'), skipped = count('skipped');
  const headline = !checks.length ? 'No checks returned'
    : failed ? `${failed} unreachable target${failed === 1 ? '' : 's'}`
    : res?.ok === false ? 'Connection checks need attention'
    : warnings ? 'Connections need review'
    : passed ? 'Checked connections are healthy' : 'Connections have not been verified';
  const state = failed || res?.ok === false ? 'fail' : (!checks.length || !passed || warnings ? 'warn' : 'ok');
  const counts = [`${passed} passed`, ...(warnings ? [`${warnings} to review`] : []), ...(skipped ? [`${skipped} not tested`] : [])];
  const connectionDetails = [
    res?.recommended_origin ? `Recommended origin: <code>${escapeHtml(String(res.recommended_origin))}</code>` : '',
    res?.connector_mode ? `Connector: <code>${escapeHtml(String(res.connector_mode))}</code>` : ''
  ].filter(Boolean);
  const summaryHtml = `<strong class="reachability-headline-${state}">${escapeHtml(headline)}</strong><span class="reachability-summary-counts">${counts.join(' · ')}</span>${connectionDetails.length ? `<details class="reachability-connection-details"><summary>Connection details</summary>${connectionDetails.join('<br>')}</details>` : ''}`;
  if (summaryEl) summaryEl.innerHTML = summaryHtml;
  if (statusDotEl?.classList) {
    statusDotEl.classList.remove('ok', 'error', 'warn');
    statusDotEl.classList.add(state === 'fail' ? 'error' : state);
  }
  if (resultsEl?.id === 'reachability-results') {
    const pill = document.getElementById('reachability-state-pill');
    const card = document.getElementById('card-reachability');
    const opState = state === 'fail' ? 'error' : state;
    const opLabel = state === 'fail' ? 'Attention' : (state === 'warn' ? 'Review' : 'Healthy');
    if (pill) {
      pill.textContent = opLabel;
      if (pill.dataset) pill.dataset.state = opState;
    }
    if (card?.dataset) card.dataset.opState = opState;
  }
  if (!resultsEl) return summaryHtml;
  if (resultsEl.style) resultsEl.style.display = 'block';
  if (!checks.length) {
    resultsEl.innerHTML = '<p class="reachability-empty">No reachability checks returned. Run the check again.</p>';
    return summaryHtml;
  }
  const categoryLabels = {streaming: 'Streaming & Proxy', cloudflare: 'Cloudflare Origin', remote: 'Public URL', host_port: 'Host Port', portal: 'Portal Route', internal: 'Internal'};
  const categoryOrder = ['streaming', 'cloudflare', 'remote', 'host_port', 'portal', 'internal'];
  const labels = {ok: '✓ Reachable', fail: '✗ Unreachable', warn: '⚠ Review', skipped: '– Not tested'};
  const renderRow = check => {
    const status = statusOf(check);
    const category = String(check?.category || 'other').toLowerCase();
    const action = ['fail', 'warn'].includes(status) && check?.remediation
      ? `<div class="reachability-remediation"><strong>Next step:</strong> ${escapeHtml(String(check.remediation))}</div>` : '';
    const detail = check?.detail ? `<p class="reachability-detail">${escapeHtml(String(check.detail))}</p>` : '';
    const target = check?.target ? `<code>${escapeHtml(String(check.target))}</code>` : '';
    const latency = typeof check?.latency_ms === 'number' && Number.isFinite(check.latency_ms) ? `<span>${check.latency_ms.toFixed(1)} ms</span>` : '';
    return `<div class="reachability-item reachability-${status}" data-reachability-status="${status}" data-reachability-category="${escapeHtml(category)}">
      <div class="reachability-item-head"><span class="reachability-name">${escapeHtml(String(check?.name || check?.id || 'Check'))}</span><span class="reachability-badge reachability-badge-${status}">${labels[status]}</span></div>
      ${action}<details class="reachability-check-details"><summary>Details</summary>${detail}<div class="reachability-meta">${target}${latency}</div></details>
    </div>`;
  };
  const renderGroups = items => {
    const grouped = new Map(categoryOrder.map(category => [category, []]));
    for (const check of items) {
      const category = String(check?.category || 'other').toLowerCase();
      if (!grouped.has(category)) grouped.set(category, []);
      grouped.get(category).push(check);
    }
    return [...grouped].filter(([, group]) => group.length).map(([category, group]) => `<div class="reachability-group-header${category === 'streaming' ? ' reachability-group-streaming' : ''}" data-reachability-group="${escapeHtml(category)}">${escapeHtml(categoryLabels[category] || category)}</div>${group.map(renderRow).join('')}`).join('');
  };
  const attention = checks.filter(check => ['fail', 'warn'].includes(statusOf(check))).sort((a, b) => (statusOf(a) === 'fail' ? 0 : 1) - (statusOf(b) === 'fail' ? 0 : 1));
  const html = [];
  if (attention.length) html.push(`<section class="reachability-attention" aria-label="Checks needing attention"><h4>Needs attention (${attention.length})</h4>${renderGroups(attention)}</section>`);
  if (passed) html.push(`<details class="reachability-section" data-reachability-section="passed"><summary>Passed checks <span>${passed}</span></summary>${renderGroups(checks.filter(check => statusOf(check) === 'ok'))}</details>`);
  if (skipped) html.push(`<details class="reachability-section" data-reachability-section="skipped"><summary>Not tested <span>${skipped}</span></summary><p class="reachability-detail">These checks cannot be verified from this container. They are not reported as failures.</p>${renderGroups(checks.filter(check => statusOf(check) === 'skipped'))}</details>`);
  resultsEl.innerHTML = html.join('');
  return summaryHtml;
}

async function runReachabilityCheck(options = {}) {
  const btn = options.button || null;
  const resultsEl = document.getElementById(options.resultsId || 'reachability-results');
  const summaryEl = options.summaryId ? document.getElementById(options.summaryId) : null;
  const statusDotEl = options.statusDotId ? document.getElementById(options.statusDotId) : null;
  const originInput = document.getElementById('cf-origin-target');
  const originUrl = (originInput && originInput.value ? originInput.value.trim() : '')
    || (typeof cachedCloudflareStatus !== 'undefined' && cachedCloudflareStatus?.recommended_origin ? cachedCloudflareStatus.recommended_origin : '');

  const origText = btn ? btn.textContent : '';
  const isTroubleshootingReachability = !options.resultsId || options.resultsId === 'reachability-results';
  if (isTroubleshootingReachability) {
    const pill = document.getElementById('reachability-state-pill');
    const card = document.getElementById('card-reachability');
    if (pill) {
      pill.textContent = 'Running…';
      if (pill.dataset) pill.dataset.state = 'running';
    }
    if (card?.dataset) card.dataset.opState = 'running';
  }
  if (btn) {
    btn.disabled = true;
    btn.setAttribute?.('aria-busy', 'true');
    btn.textContent = 'Testing Reachability…';
  }
  if (summaryEl) {
    summaryEl.textContent = 'Checking internal services, host ports (:3001, :4005, :8088), Cloudflare origin, streaming health, and public URLs…';
  }
  if (resultsEl) {
    if (resultsEl.style) resultsEl.style.display = 'block';
    resultsEl.innerHTML = '<em>Running reachability probes…</em>';
  }

  try {
    const payload = { include_remote: true };
    if (originUrl) payload.origin_url = originUrl;
    const res = await api('/api/reachability', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const summaryHtml = renderReachabilityResults(res, resultsEl, summaryEl, statusDotEl);
    if (!summaryEl && resultsEl) {
      resultsEl.innerHTML = `<div class="reachability-summary">${summaryHtml}</div>` + resultsEl.innerHTML;
    }
    return res;
  } catch (err) {
    if (isTroubleshootingReachability) {
      const pill = document.getElementById('reachability-state-pill');
      const card = document.getElementById('card-reachability');
      if (pill) {
        pill.textContent = 'Failed';
        if (pill.dataset) pill.dataset.state = 'error';
      }
      if (card?.dataset) card.dataset.opState = 'error';
    }
    if (summaryEl) summaryEl.innerHTML = `<span style="color:var(--red);">✗ Reachability check failed: ${escapeHtml(err.message)}</span>`;
    if (resultsEl) resultsEl.innerHTML = `<div class="reachability-item reachability-fail"><strong>✗ Reachability check failed:</strong> ${escapeHtml(err.message)}</div>`;
    if (typeof notify === 'function') notify(`Reachability check failed: ${err.message}`, true);
    return null;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.removeAttribute?.('aria-busy');
      btn.textContent = origText;
    }
  }
}

document.getElementById('btn-test-cf-reachability')?.addEventListener('click', (e) => {
  return runReachabilityCheck({
    button: e.currentTarget,
    resultsId: 'cf-reachability-results'
  });
});

document.querySelectorAll('.streaming-mode-section .mode-pill').forEach(btn => {
  btn.addEventListener('click', () => {
    const mode = btn.getAttribute('data-mode');
    setStreamingMode(mode);
    // Follow explicit mode switches without navigating on settings load.
    // Hybrid supports either form, so keep the current tab in that case.
    if (mode === 'debrid' || mode === 'usenet') {
      const hash = '#portal-task-' + mode;
      if (window.portalNavigation?.showTarget(hash)) {
        window.history.replaceState(window.history.state, '', hash);
      }
    }
    if (typeof setFormDirty === 'function') setFormDirty(true);
  });
});

document.querySelectorAll('.access-scope-section .mode-pill').forEach(btn => {
  btn.addEventListener('click', () => {
    const scope = btn.getAttribute('data-scope');
    setAccessScope(scope);
    if (typeof setFormDirty === 'function') setFormDirty(true);
  });
});

let playbackReadiness = null;
let playbackBusy = false;
let setupFormDirty = false;
let readinessTimer;
let readinessRequest;


function renderPlaybackReadiness() {
  const failed = lastJobStatus === 'failed' || playbackReadiness?.state === 'failed';
  const running = lastJobStatus === 'running' || playbackReadiness?.state === 'starting';
  const needsSetup = manifestLoaded && !currentManifest && !running && !failed;
  const ready = playbackReadiness?.ready === true && !setupFormDirty && !failed && !running;
  const state = failed ? 'failed' : ready ? 'ready' : (setupFormDirty || needsSetup) && !running ? 'setup' : 'waiting';
  let title = 'Checking your stack';
  let message = playbackReadiness?.message || 'Checking services and setup progress.';
  if (failed) {
    title = 'Setup needs attention';
    message = 'Check the setup output below, then retry with Connect my stack on Home.';
  } else if (running) {
    title = 'Starting services';
    message = 'Setup is in progress. Playback controls appear when checks pass.';
  } else if (setupFormDirty) {
    title = 'Apply your changes';
    message = 'Choose Connect my stack to apply your edits and recheck playback readiness.';
  } else if (ready) {
    title = 'Ready to play';
    message = 'Use the manifest in your player or run a playback test here.';
  } else if (needsSetup) {
    title = 'Finish setup';
    message = 'Add your keys in Streaming, then choose Connect my stack.';
  }

  const banner = document.getElementById('startup-readiness');
  if (banner) {
    if (banner.classList && typeof banner.classList.remove === 'function') {
      banner.classList.remove('waiting','setup','ready','failed');
      banner.classList.add('startup-readiness','status-bar', state);
    } else {
      banner.className = `startup-readiness status-bar ${state}`;
    }
  }
  const statusPill = document.getElementById('startup-status-pill');
  const statusLabel = document.getElementById('startup-status-label');
  const pillLabels = {
    failed: 'Attention',
    ready: 'Ready',
    setup: setupFormDirty ? 'Unsaved edits' : 'Needs setup',
    waiting: running ? 'Starting' : 'Checking'
  };
  if (statusPill?.dataset) statusPill.dataset.state = state;
  if (statusLabel && statusLabel.textContent !== pillLabels[state]) statusLabel.textContent = pillLabels[state];
  const titleEl = document.getElementById('startup-title');
  const messageEl = document.getElementById('startup-message');
  if (titleEl && titleEl.textContent !== title) titleEl.textContent = title;
  if (messageEl && messageEl.textContent !== message) messageEl.textContent = message;
  const actions = document.getElementById('ready-actions');
  if (actions) actions.hidden = !ready;
  const test = document.getElementById('btn-test-playback');
  if (test) test.disabled = !ready || playbackBusy;
  const copy = document.getElementById('copy-manifest');
  if (copy) copy.disabled = !ready || !currentManifest;
  const list = document.getElementById('startup-checks');
  const labels = { ready: '✓ Ready', off: '– Disabled', optional: '– Optional, unavailable', waiting: '… Waiting / unavailable' };
  const checks = playbackReadiness?.checks || [];
  if (list) list.textContent = checks.map(check => `${check.name}: ${labels[check.status] || labels.waiting}`).join('\n') || 'No service results yet.';
  const checksBadge = document.getElementById('startup-checks-badge');
  if (checksBadge) {
    if (!checks.length) {
      checksBadge.textContent = 'Checking…';
      if (checksBadge.dataset) checksBadge.dataset.state = 'waiting';
    } else {
      const readyCount = checks.filter(c => c.status === 'ready').length;
      const pendingCount = checks.filter(c => c.status === 'waiting').length;
      checksBadge.textContent = pendingCount ? `${readyCount}/${checks.length} ready · ${pendingCount} pending` : `${readyCount}/${checks.length} ready`;
      if (checksBadge.dataset) checksBadge.dataset.state = pendingCount ? 'waiting' : 'ready';
    }
  }

  // Home guide rail: the same readiness state as the banner above,
  // restated as the next step to take. Guarded throughout so extracted
  // test contexts without the guide nodes simply skip it.
  const guide = document.getElementById('home-guide');
  if (guide) {
    const keyLabels = {REALDEBRID_API_KEY: 'Real-Debrid', PREMIUMIZE_API_KEY: 'Premiumize', TORBOX_API_KEY: 'TorBox', ALLDEBRID_API_KEY: 'AllDebrid', DEBRIDLINK_API_KEY: 'DebridLink', EASYDEBRID_API_KEY: 'EasyDebrid', OFFCLOUD_API_KEY: 'Offcloud', SEEDR_API_KEY: 'Seedr', USENET_PASSWORD: 'Usenet', EASYNEWS_PASSWORD: 'Easynews'};
    const saved = (typeof savedKeys !== 'undefined' && savedKeys) ? savedKeys : null;
    const savedNames = Object.keys(keyLabels).filter(name =>
      (saved && saved.has(name)) ||
      (name === 'USENET_PASSWORD' && typeof usenetPasswordSaved !== 'undefined' && usenetPasswordSaved) ||
      (name === 'EASYNEWS_PASSWORD' && typeof easynewsPasswordSaved !== 'undefined' && easynewsPasswordSaved)
    ).map(name => keyLabels[name]);
    const hasKeys = savedNames.length > 0;
    const applied = !!(currentManifest && !setupFormDirty && !failed && !running);
    const testStepEl = document.getElementById('step-playback');
    const testPassed = !!(testStepEl && testStepEl.dataset && testStepEl.dataset.stepState === 'pass');
    const setStep = (id, state) => {
      const el = document.getElementById(id);
      if (!el || !el.dataset) return;
      el.dataset.state = state;
      const node = (typeof el.querySelector === 'function') ? el.querySelector('.home-guide-node') : null;
      if (node) node.textContent = state === 'done' ? '✓' : (el.dataset.guideIndex || node.textContent);
    };
    setStep('home-guide-step-keys', hasKeys ? 'done' : 'current');
    setStep('home-guide-step-connect', applied ? 'done' : (hasKeys ? 'current' : 'upcoming'));
    setStep('home-guide-step-player', currentManifest ? 'done' : (applied ? 'current' : 'upcoming'));
    setStep('home-guide-step-test', testPassed ? 'done' : (ready ? 'current' : 'upcoming'));
    const setGuideText = (id, text) => { const el = document.getElementById(id); if (el && el.textContent !== text) el.textContent = text; };
    setGuideText('home-guide-keys-state', hasKeys
      ? 'Saved: ' + savedNames.join(', ') + '.' + (setupFormDirty ? ' Unsaved edits are waiting to connect.' : '')
      : (setupFormDirty ? 'No keys saved yet. Keys you typed will save when you connect.' : 'No access keys saved yet.'));
    setGuideText('home-guide-connect-state', failed
      ? 'The last connect hit a problem. Check the setup output, then try again.'
      : running ? 'Connecting your stack. This can take a couple of minutes.'
      : applied ? 'Connected. Your settings are live.'
      : setupFormDirty ? 'You have changes waiting. Connect to apply and save them.'
      : hasKeys ? 'Not applied yet. Connecting builds your profile and starts services.'
      : 'Available once your keys are saved.');
    setGuideText('home-guide-player-state', currentManifest
      ? 'Your link is ready. Copy it into your player to finish.'
      : applied ? 'Your link appears in the Addon hub below once the profile exists.'
      : 'Your player link appears after you connect.');
    setGuideText('home-guide-test-state', testPassed
      ? 'Passed. Streams play through your own stack.'
      : ready ? 'Ready when you are. It takes about a minute.'
      : failed ? 'Available again once setup is healthy.'
      : 'Available once your stack is ready.');
    setGuideText('home-guide-summary', failed
      ? 'One step needs attention. Home keeps showing the next thing to do.'
      : running ? 'Hang tight while your stack connects.'
      : testPassed ? 'All set. Everything below stays available for tweaks and exports.'
      : ready ? 'Connected. One last check, then put your link in your player.'
      : needsSetup ? 'Start at step 1, then follow the rail.'
      : 'Four short steps, in order. Home always shows which step you are on.');
    const allDone = !!(hasKeys && applied && currentManifest && testPassed);
    const prevAllDone = guide.dataset?.allDone === 'true';
    if (guide.dataset) guide.dataset.allDone = allDone ? 'true' : 'false';
    if (allDone && !prevAllDone) {
      if (guide.dataset) delete guide.dataset.userToggled;
      setHomeGuideCollapsed(true);
    } else if (!allDone && prevAllDone) {
      if (guide.dataset) delete guide.dataset.userToggled;
      setHomeGuideCollapsed(false);
    } else if (guide.dataset?.userToggled === 'expanded') {
      setHomeGuideCollapsed(false);
    } else if (guide.dataset?.userToggled === 'collapsed') {
      setHomeGuideCollapsed(true);
    } else {
      setHomeGuideCollapsed(allDone);
    }
  }
}

function setHomeGuideCollapsed(collapsed) {
  const guide = document.getElementById('home-guide');
  if (!guide) return;
  if (guide.dataset) guide.dataset.collapsed = collapsed ? 'true' : 'false';
  const stepsEl = document.getElementById('home-guide-steps');
  if (stepsEl) stepsEl.hidden = !!collapsed;
  const toggleBtn = document.getElementById('home-guide-toggle');
  if (toggleBtn) {
    if (typeof toggleBtn.setAttribute === 'function') {
      toggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    }
    toggleBtn.textContent = collapsed ? 'Show steps' : 'Hide steps';
  }
}

document.getElementById('home-guide-toggle')?.addEventListener('click', () => {
  const guide = document.getElementById('home-guide');
  if (!guide) return;
  const nextCollapsed = guide.dataset?.collapsed !== 'true';
  if (guide.dataset) guide.dataset.userToggled = nextCollapsed ? 'collapsed' : 'expanded';
  setHomeGuideCollapsed(nextCollapsed);
});

document.getElementById('open-stack-password')?.addEventListener('click', event => {
  const settings = document.getElementById('setup');
  const password = document.getElementById('stack-admin-password');
  if (!settings || !password) return;
  event.preventDefault();
  window.portalNavigation?.showTarget(password);
  password.scrollIntoView({block: 'center'});
  password.focus({preventScroll: true});
});

async function refreshPlaybackReadiness() {
  if (readinessRequest) return readinessRequest;
  readinessRequest = (async () => {
    try { playbackReadiness = await api('/api/playback-readiness'); }
    catch (_) { playbackReadiness = {ready: false, message: 'Connection lost. Testing is locked while the portal reconnects.', checks: []}; }
    renderPlaybackReadiness();
    return playbackReadiness;
  })();
  try { return await readinessRequest; } finally { readinessRequest = null; }
}

let isPollReadinessInFlight = false;
async function pollPlaybackReadiness() {
  clearTimeout(readinessTimer);
  if (isPollReadinessInFlight) return;
  isPollReadinessInFlight = true;
  try {
    if (!document.hidden) await refreshPlaybackReadiness();
  } finally {
    isPollReadinessInFlight = false;
    const interval = (playbackReadiness && playbackReadiness.ready) ? 30000 : 5000;
    readinessTimer = setTimeout(pollPlaybackReadiness, interval);
  }
}

async function runPlaybackTest() {
  if (playbackBusy) return;
  playbackBusy = true;
  renderPlaybackReadiness();
  const readiness = await refreshPlaybackReadiness();
  if (!readiness?.ready || setupFormDirty || ['running', 'failed'].includes(lastJobStatus)) {
    playbackBusy = false;
    renderPlaybackReadiness();
    return;
  }
  const card = document.getElementById('playback-test-card');
  const statusEl = document.getElementById('playback-test-status');
  const stepAuth = document.getElementById('step-auth');
  const iconAuth = document.getElementById('icon-step-auth');
  const descAuth = document.getElementById('desc-step-auth');
  const stepRes = document.getElementById('step-resolution');
  const iconRes = document.getElementById('icon-step-resolution');
  const descRes = document.getElementById('desc-step-resolution');
  const stepMedia = document.getElementById('step-media');
  const iconMedia = document.getElementById('icon-step-media');
  const descMedia = document.getElementById('desc-step-media');
  const stepPlayback = document.getElementById('step-playback');
  const iconPlayback = document.getElementById('icon-step-playback');
  const descPlayback = document.getElementById('desc-step-playback');
  const troubleshootEl = document.getElementById('playback-troubleshoot');
  const testBtns = [document.getElementById('btn-test-playback')].filter(Boolean);
  const videoContainer = document.getElementById('playback-video-container');
  const videoPreview = document.getElementById('playback-video-preview');
  const previewEmpty = document.getElementById('playback-preview-empty');
  const streamLink = document.getElementById('playback-direct-stream-link');

  if (card && card.style) card.style.display = 'block';
  if (videoContainer && videoContainer.style) videoContainer.style.display = 'none';
  if (previewEmpty) previewEmpty.hidden = true;
  if (videoPreview) {
    try { videoPreview.pause(); videoPreview.removeAttribute('src'); videoPreview.load(); } catch (_) {}
  }
  if (statusEl) {
    statusEl.textContent = 'Testing media flow…';
    if (statusEl.dataset) statusEl.dataset.state = 'running';
    if (statusEl.style) statusEl.style.color = 'var(--accent-cyan)';
  }
  if (troubleshootEl && troubleshootEl.style) troubleshootEl.style.display = 'none';

  setTestStep(stepAuth, iconAuth, descAuth, 'running', '⏳', 'var(--accent-cyan)', 'Checking provider / server credentials…');
  setTestStep(stepRes, iconRes, descRes, 'pending', '○', 'var(--text-muted)', 'Waiting…');
  setTestStep(stepMedia, iconMedia, descMedia, 'pending', '○', 'var(--text-muted)', 'Waiting…');
  setTestStep(stepPlayback, iconPlayback, descPlayback, 'pending', '○', 'var(--text-muted)', 'Waiting…');

  testBtns.forEach(btn => { if (btn) btn.disabled = true; });
  const mode = document.getElementById('streaming-mode')?.value || 'debrid';
  const kind = document.getElementById('playback-test-kind')?.value || 'movie';
  const contentId = document.getElementById('playback-test-id')?.value?.trim() || '';
  const playbackPayload = { mode, kind };
  if (contentId) playbackPayload.content_id = contentId;

  try {
    const res = await api('/api/test-playback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(playbackPayload)
    });

    let authStep = null, streamStep = null, mediaStep = null;
    if (res.steps_dict) {
      authStep = res.steps_dict.auth;
      streamStep = res.steps_dict.stream_resolution;
      mediaStep = res.steps_dict.media_read;
    } else if (Array.isArray(res.steps)) {
      authStep = res.steps[0];
      streamStep = res.steps[1];
      mediaStep = res.steps[2];
    } else if (res.steps && typeof res.steps === 'object') {
      authStep = res.steps.auth;
      streamStep = res.steps.stream_resolution;
      mediaStep = res.steps.media_read;
    }

    setTestStepResult(stepAuth, iconAuth, descAuth, authStep);
    setTestStepResult(stepRes, iconRes, descRes, streamStep);
    setTestStepResult(stepMedia, iconMedia, descMedia, mediaStep);

    const testPassed = res.status === 'ok' || res.success === true || res.overall_success === true;
    if (testPassed) {
      if (statusEl) {
        statusEl.textContent = '✓ Media read verified';
        if (statusEl.dataset) statusEl.dataset.state = 'pass';
        if (statusEl.style) statusEl.style.color = 'var(--green)';
      }
      if (stepPlayback?.dataset) stepPlayback.dataset.stepState = 'running';
      if (iconPlayback) {
        iconPlayback.textContent = '▶';
        if (iconPlayback.style) iconPlayback.style.color = 'var(--accent-cyan)';
      }
      if (descPlayback) descPlayback.textContent = 'Press Play in the preview to verify browser playback.';

      let safeStreamUrl = null;
      if (typeof res.stream_url === 'string' && /^https?:\/\//i.test(res.stream_url.trim())) {
        try {
          const parsedStream = new URL(res.stream_url.trim());
          if (parsedStream.protocol === 'http:' || parsedStream.protocol === 'https:') safeStreamUrl = parsedStream.href;
        } catch (_) {}
      }
      if (safeStreamUrl && videoContainer && videoContainer.style) {
        if (previewEmpty) previewEmpty.hidden = true;
        videoContainer.style.display = 'block';
        if (videoPreview) {
          videoPreview.src = safeStreamUrl;
          videoPreview.onplaying = () => {
            if (statusEl) {
              statusEl.textContent = '✓ Browser playback started';
              if (statusEl.dataset) statusEl.dataset.state = 'pass';
            }
            if (stepPlayback?.dataset) stepPlayback.dataset.stepState = 'pass';
            if (iconPlayback) { iconPlayback.textContent = '✓'; if (iconPlayback.style) iconPlayback.style.color = 'var(--green)'; }
            if (descPlayback) descPlayback.textContent = 'Confirmed browser video playback.';
          };
          videoPreview.onerror = () => {
            if (stepPlayback?.dataset) stepPlayback.dataset.stepState = 'warn';
            if (iconPlayback) { iconPlayback.textContent = '⚠'; if (iconPlayback.style) iconPlayback.style.color = 'var(--amber)'; }
            if (descPlayback) descPlayback.textContent = 'The browser could not play the preview. Try the direct link in your player.';
          };
        }
        if (streamLink) {
          streamLink.href = safeStreamUrl;
          streamLink.rel = 'noopener noreferrer';
        }
      } else {
        if (previewEmpty) previewEmpty.hidden = false;
        if (stepPlayback?.dataset) stepPlayback.dataset.stepState = 'pass';
        if (iconPlayback) { iconPlayback.textContent = '✓'; if (iconPlayback.style) iconPlayback.style.color = 'var(--green)'; }
        if (descPlayback) descPlayback.textContent = 'Stream verified; test playback in your external player.';
      }
      notify('Streams found and media read verified. Start the preview to check browser playback.');
    } else {
      if (videoContainer && videoContainer.style) videoContainer.style.display = 'none';
      if (previewEmpty) previewEmpty.hidden = true;
      if (statusEl) {
        statusEl.textContent = res.status === 'warning' ? '⚠ Playback Warning' : '✗ Setup check failed';
        if (statusEl.dataset) statusEl.dataset.state = res.status === 'warning' ? 'warn' : 'fail';
        if (statusEl.style) statusEl.style.color = res.status === 'warning' ? 'var(--amber)' : 'var(--red)';
      }
      if (stepPlayback?.dataset) stepPlayback.dataset.stepState = 'skipped';
      if (iconPlayback) {
        iconPlayback.textContent = '✗';
        if (iconPlayback.style) iconPlayback.style.color = 'var(--text-muted)';
      }
      if (descPlayback) descPlayback.textContent = 'Skipped because an earlier check failed.';
      notify(`Playback check: ${res.message || 'Verification issue detected'}`, true);
    }

    if (res.troubleshoot && troubleshootEl) {
      troubleshootEl.textContent = `💡 Action: ${res.troubleshoot}`;
      if (troubleshootEl.style) troubleshootEl.style.display = 'block';
    }

  } catch (err) {
    if (previewEmpty) previewEmpty.hidden = true;
    if (statusEl) {
      statusEl.textContent = '✗ Check Interrupted';
      if (statusEl.dataset) statusEl.dataset.state = 'fail';
      if (statusEl.style) statusEl.style.color = 'var(--red)';
    }
    if (stepAuth?.dataset) stepAuth.dataset.stepState = 'fail';
    if (descAuth) descAuth.textContent = `Error: ${err.message}`;
    if (troubleshootEl) {
      troubleshootEl.textContent = `💡 Check if portal server and AIOStreams are reachable: ${err.message}`;
      if (troubleshootEl.style) troubleshootEl.style.display = 'block';
    }
    notify(`Playback test failed: ${err.message}`, true);
  } finally {
    playbackBusy = false;
    await refreshPlaybackReadiness();
  }
}

function renderBackupArchives(telemetry) {
  const listEl = document.getElementById('backup-archives-list');
  const countPill = document.getElementById('backup-archives-count');
  if (!listEl) return;
  const schedule = telemetry?.schedule;
  const status = document.getElementById('backup-schedule-state');
  if (schedule && status) {
    const selector = document.getElementById('backup-schedule-select');
    if (selector && !selector.disabled) selector.value = schedule.frequency;
    status.textContent = [
      schedule.frequency === 'off' ? 'Automatic backups off' : schedule.frequency + ' · ' + schedule.status,
      schedule.last ? 'Last attempt ' + new Date(schedule.last * 1000).toLocaleString() : '',
      schedule.next ? 'Next ' + new Date(schedule.next * 1000).toLocaleString() : ''
    ].filter(Boolean).join(' · ');
  }
  const archives = Array.isArray(telemetry?.archives) ? telemetry.archives : [];
  if (countPill) {
    if (!archives.length) {
      countPill.textContent = '0 archives';
      if (countPill.dataset) countPill.dataset.state = 'warn';
    } else {
      const totalMb = Number.isFinite(Number(telemetry?.total_size_mb))
        ? Number(telemetry.total_size_mb)
        : archives.reduce((sum, arch) => sum + (Number(arch?.size_mb) || 0), 0);
      countPill.textContent = `${archives.length} archive${archives.length === 1 ? '' : 's'} · ${totalMb.toFixed(2)} MB`;
      if (countPill.dataset) countPill.dataset.state = 'ok';
    }
  }
  if (!archives.length) {
    listEl.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);padding:6px 2px;">No backup archives found in backups/.</div>';
    return;
  }
  listEl.innerHTML = archives.map(arch => {
    const safeName = escapeHtml(arch.name || '');
    const parsedDate = arch.mtime ? new Date(arch.mtime) : null;
    const dateStr = parsedDate && !Number.isNaN(parsedDate.getTime()) ? escapeHtml(parsedDate.toLocaleString()) : 'Unknown date';
    const sizeNum = Number(arch.size_mb ?? 0);
    const sizeLabel = `${Number.isFinite(sizeNum) ? sizeNum.toFixed(2) : '0.00'} MB`;
    const settingsOnly = arch.configurationOnly === true || arch.status === 'configuration';
    const pgBadge = settingsOnly ? '<span class="op-badge">Settings only</span>' : arch.postgresIncluded === true
      ? '<span class="op-badge badge-pg-included">Postgres Included</span>'
      : (arch.postgresIncluded === false
        ? '<span class="op-badge badge-pg-missing">No Postgres</span>'
        : '<span class="op-badge badge-pg-unknown">Postgres Unverified</span>');
    return `<div class="backup-archive-row">
      <div class="backup-archive-meta">
        <span class="backup-archive-name">${safeName}</span>
        <span class="backup-archive-sub"><span>${dateStr}</span><span>•</span><span>${escapeHtml(sizeLabel)}</span>${pgBadge}</span>
      </div>
      <div class="backup-archive-actions">
        <button type="button" class="mini-action-btn btn-danger-outline btn-restore-backup" data-archive="${safeName}" data-settings-only="${settingsOnly}" aria-label="Restore backup ${safeName}">Restore ↺</button>
      </div>
    </div>`;
  }).join('');
  if (typeof listEl.querySelectorAll === 'function') {
    listEl.querySelectorAll('.btn-restore-backup').forEach(btn => {
      btn.addEventListener('click', event => {
        const targetBtn = event.currentTarget || btn;
        const filename = targetBtn.dataset?.archive || targetBtn.getAttribute?.('data-archive') || '';
        restoreBackupArchive(filename, targetBtn);
      });
    });
  }
}

async function refreshBackupsList() {
  const telemetry = await api('/api/backups');
  renderBackupArchives(telemetry);
  refreshActivityJournal().catch(() => {});
  return telemetry;
}

function renderActivityJournal(entries) {
  const listEl = document.getElementById('activity-journal-list');
  if (!listEl) return;
  const items = Array.isArray(entries) ? entries : [];
  if (!items.length) {
    listEl.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);padding:6px 2px;">No activity recorded yet. Backup and restore actions will appear here.</div>';
    return;
  }
  listEl.innerHTML = items.map(entry => {
    const parsedDate = entry.ts ? new Date(entry.ts) : null;
    const dateStr = parsedDate && !Number.isNaN(parsedDate.getTime()) ? escapeHtml(parsedDate.toLocaleString()) : 'Unknown time';
    const detail = entry.detail ? `<span>•</span><span>${escapeHtml(entry.detail)}</span>` : '';
    return `<div class="backup-archive-row">
      <div class="backup-archive-meta">
        <span class="backup-archive-name">${escapeHtml(entry.event || 'event')}</span>
        <span class="backup-archive-sub"><span>${dateStr}</span>${detail}</span>
      </div>
    </div>`;
  }).join('');
}

async function refreshActivityJournal() {
  const listEl = document.getElementById('activity-journal-list');
  if (!listEl) return;
  const data = await api('/api/activity?limit=50');
  renderActivityJournal(data?.entries);
}

async function restoreBackupArchive(filename, button) {
  if (!filename) return false;
  if (setupSaveInFlight) {
    notify('Wait for the current save or restore to finish.', true);
    return false;
  }
  const scope = button?.dataset?.settingsOnly === 'true' ? 'settings and player preferences only' : 'stack configuration and databases';
  if (!confirm(`Restore backup "${filename}"? This will overwrite current ${scope} and discard unsaved edits.`)) return false;
  const form = document.getElementById('setup-form');
  let reloading = false;
  setupSaveInFlight = true;
  if (form) form.inert = true;
  renderQuickSettingsState();
  const restoreBtns = Array.from(document.querySelectorAll?.('.btn-restore-backup') || []);
  const targets = restoreBtns.length ? restoreBtns : (button ? [button] : []);
  const origText = button ? button.textContent : '';
  const actionPill = document.getElementById('backup-action-status');
  targets.forEach(btn => { if (btn) btn.disabled = true; });
  if (button) {
    button.setAttribute?.('aria-busy', 'true');
    button.textContent = 'Restoring…';
  }
  if (actionPill) {
    actionPill.textContent = 'Restoring…';
    if (actionPill.dataset) actionPill.dataset.state = 'busy';
  }
  try {
    const res = await api('/api/backups/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename })
    });
    if (res && res.success === false) {
      throw new Error(res.error || 'Restore failed');
    }
    const out = document.getElementById('maintenance-output');
    if (out) out.textContent = res?.message || `Restored ${filename}.`;
    if (actionPill) {
      actionPill.textContent = 'Restored';
      if (actionPill.dataset) actionPill.dataset.state = 'ok';
    }
    // A subsequent Connect posts the entire form. Never leave pre-restore values in it.
    const loaded = await loadSettings().catch(() => false);
    if (!loaded) {
      notify('Backup restored. Reloading the portal to fetch the restored settings.');
      reloading = true;
      location.reload();
      return true;
    }
    const refreshed = await Promise.allSettled([loadManifest(), refreshBackupsList()]);
    if (refreshed.some(result => result.status === 'rejected')) {
      notify('Backup restored. Reload the portal to refresh manifests and backups.', true);
      return true;
    }
    notify(res?.message || `Backup ${filename} restored.`);
    return true;
  } catch (error) {
    const out = document.getElementById('maintenance-output');
    if (out) out.textContent = `Restore failed: ${error.message}`;
    if (actionPill) {
      actionPill.textContent = 'Restore failed';
      if (actionPill.dataset) actionPill.dataset.state = 'error';
    }
    notify(`Restore failed: ${error.message}`, true);
    return false;
  } finally {
    if (!reloading) {
      setupSaveInFlight = false;
      if (form) form.inert = false;
      renderQuickSettingsState();
    }
    targets.forEach(btn => { if (btn) btn.disabled = false; });
    if (button) {
      button.removeAttribute?.('aria-busy');
      button.textContent = origText;
    }
  }
}

async function pruneBackups(keepLast, button) {
  const parsed = Number.parseInt(keepLast, 10);
  const keep = Number.isFinite(parsed) ? Math.min(100, Math.max(1, parsed)) : 5;
  const origText = button ? button.textContent : '';
  const actionPill = document.getElementById('backup-action-status');
  if (button) {
    button.disabled = true;
    button.setAttribute?.('aria-busy', 'true');
    button.textContent = 'Pruning…';
  }
  if (actionPill) {
    actionPill.textContent = 'Pruning…';
    if (actionPill.dataset) actionPill.dataset.state = 'busy';
  }
  try {
    const res = await api('/api/backups/prune', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keep_last: keep })
    });
    if (res && res.success === false) {
      throw new Error(res.error || 'Prune failed');
    }
    const prunedCount = res?.pruned ? res.pruned.length : 0;
    const retainedCount = res?.retained ? res.retained.length : 0;
    if (actionPill) {
      actionPill.textContent = `Kept ${retainedCount} · pruned ${prunedCount}`;
      if (actionPill.dataset) actionPill.dataset.state = 'ok';
    }
    notify(`Backup retention: kept ${retainedCount} (limit ${keep}), deleted ${prunedCount} old archive(s).`);
    await refreshBackupsList();
    if (typeof refreshHealthTelemetry === 'function') {
      refreshHealthTelemetry().catch(() => {});
    }
    return res;
  } catch (e) {
    const out = document.getElementById('maintenance-output');
    if (out) out.textContent = `Prune failed: ${e.message}`;
    if (actionPill) {
      actionPill.textContent = 'Prune failed';
      if (actionPill.dataset) actionPill.dataset.state = 'error';
    }
    notify(`Prune failed: ${e.message}`, true);
    return null;
  } finally {
    if (button) {
      button.disabled = false;
      button.removeAttribute?.('aria-busy');
      button.textContent = origText;
    }
  }
}

async function refreshMaintenance() {
  const refreshBtn = document.getElementById('refresh-maintenance');
  const maintPill = document.getElementById('maintenance-status-pill');
  const readinessPill = document.getElementById('readiness-status-pill');
  const releasePill = document.getElementById('maintenance-release-pill');
  const releaseSummary = document.getElementById('maintenance-release-summary');
  const origText = refreshBtn ? refreshBtn.textContent : '';
  if (refreshBtn) {
    refreshBtn.disabled = true;
    refreshBtn.setAttribute?.('aria-busy', 'true');
    refreshBtn.textContent = 'Refreshing…';
  }
  if (maintPill) {
    maintPill.textContent = 'Refreshing…';
    if (maintPill.dataset) maintPill.dataset.state = 'busy';
  }
  try {
    const state = await api('/api/maintenance');
    const readinessOut = document.getElementById('readiness-output');
    if (readinessOut) {
      readinessOut.textContent = [
        `Provider keys: ${state.readiness.providerConfigured ? 'configured' : 'missing'}`,
        `Metadata key: ${state.readiness.metadataConfigured ? 'configured' : 'missing'}`,
        'Authorization: run a provider check to test access',
        'Playback: not verified by configuration alone',
        state.security.defaultPassword ? 'Portal password: replace the default before remote access' : 'Portal password: configured'
      ].join('\n');
    }
    const readinessReady = Boolean(state.readiness?.providerConfigured && state.readiness?.metadataConfigured && !state.security?.defaultPassword);
    if (readinessPill) {
      readinessPill.textContent = readinessReady ? 'Ready' : 'Needs attention';
      if (readinessPill.dataset) readinessPill.dataset.state = readinessReady ? 'ok' : 'warn';
    }
    const backup = state.backup || {};
    const maintOut = document.getElementById('maintenance-output');
    if (maintOut) {
      maintOut.textContent = [
        `Release: ${state.release.release || 'not pinned'} (${state.release.status})`,
        `Backup: ${backup.status}`,
        backup.createdAt ? `Created: ${new Date(backup.createdAt).toLocaleString()}` : 'Make a backup before an upgrade.',
        `PostgreSQL included: ${backup.postgresIncluded ? 'yes' : 'not confirmed'}`
      ].join('\n');
    }
    if (releasePill) {
      releasePill.textContent = state.release?.pinned ? 'Pinned' : 'Unpinned';
      if (releasePill.dataset) releasePill.dataset.state = state.release?.pinned ? 'ok' : 'warn';
    }
    if (releaseSummary) {
      const countText = Number.isFinite(Number(state.release?.imageCount)) ? ` · ${state.release.imageCount} images` : '';
      releaseSummary.textContent = `Release: ${state.release?.release || 'not pinned'} (${state.release?.status || 'Unknown'})${countText}`;
    }
    if (maintPill) {
      maintPill.textContent = readinessReady ? 'Ready' : 'Attention needed';
      if (maintPill.dataset) maintPill.dataset.state = readinessReady ? 'ok' : 'warn';
    }
    if (typeof refreshBackupsList === 'function') {
      try { await refreshBackupsList(); } catch (_) {}
    }
  } catch (err) {
    if (maintPill) {
      maintPill.textContent = 'Refresh failed';
      if (maintPill.dataset) maintPill.dataset.state = 'error';
    }
    if (readinessPill) {
      readinessPill.textContent = 'Check failed';
      if (readinessPill.dataset) readinessPill.dataset.state = 'error';
    }
    throw err;
  } finally {
    if (refreshBtn) {
      refreshBtn.disabled = false;
      refreshBtn.removeAttribute?.('aria-busy');
      refreshBtn.textContent = origText;
    }
  }
}

async function runOperations() {
  // setPill / setBusy are the shared helpers defined near the top of
  // this file; runOperations used to keep its own local copies.
  const output = id => document.getElementById(id);

  // Local helpers shared by the operation handlers below.
  const runCacheAction = async (button, dryRun) => {
    if (!dryRun && !confirm('Clear temporary cache? Stored profiles and databases will be kept.')) return;
    setBusy(button, true, dryRun ? 'Previewing…' : 'Clearing…');
    setPill('cache-status-pill', dryRun ? 'Previewing…' : 'Clearing…', 'busy');
    try {
      const includePosterCache = Boolean(document.getElementById('clean-cache-posters')?.checked);
      const result = await api('/api/clean-cache', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dry_run: dryRun, include_poster_cache: includePosterCache })
      });
      const detailLines = Array.isArray(result.details) && result.details.length
        ? '\n' + result.details.map(d => {
          const mb = ((d.size_bytes || 0) / (1024 * 1024)).toFixed(2);
          return `• ${d.target}: ${mb} MB (${d.file_count || 0} files) [${d.status}]`;
        }).join('\n')
        : '';
      const freedMb = result.freed_mb ?? 0;
      const summary = dryRun
        ? `Preview: ${freedMb} MB recoverable (${result.total_files || 0} files).`
        : `Cleared ${freedMb} MB (${result.total_files || 0} files).`;
      document.getElementById('cache-output').textContent = result.success
        ? `${summary}${detailLines}`
        : `${dryRun ? 'Preview incomplete' : 'Cleanup incomplete'}. ${summary}${detailLines}\nSkipped or failed:\n${(result.errors || []).join('\n') || result.error || 'Unknown error'}`;
      setPill(
        'cache-status-pill',
        result.success ? (dryRun ? `Preview: ${freedMb} MB` : `Cleared ${freedMb} MB`) : 'Incomplete',
        result.success ? 'ok' : 'warn'
      );
    } catch (error) {
      document.getElementById('cache-output').textContent = error.message;
      setPill('cache-status-pill', 'Error', 'error');
    } finally {
      setBusy(button, false);
    }
  };
  const setOpPill = (pillId, state, label) => {
    const pill = document.getElementById(pillId);
    if (!pill) return;
    pill.textContent = label;
    if (pill.dataset) pill.dataset.state = state;
    const card = pill.closest?.('.op-card');
    if (card?.dataset) card.dataset.opState = state;
  };
  const runOpAction = async (button, pillId, busyLabel, fn) => {
    const origText = button ? button.textContent : '';
    if (button) {
      button.disabled = true;
      button.setAttribute?.('aria-busy', 'true');
      button.textContent = busyLabel;
    }
    setOpPill(pillId, 'running', 'Running…');
    try {
      return await fn();
    } finally {
      if (button) {
        button.disabled = false;
        button.removeAttribute?.('aria-busy');
        button.textContent = origText;
      }
    }
  };
  const handleExportConfig = async event => {
    const btn = event?.currentTarget || document.getElementById('export-config');
    setBusy(btn, true, 'Exporting…');
    setPill('config-output', 'Exporting stack config…', 'busy');
    try {
      const response = await api('/api/config-export');
      const blob = new Blob([JSON.stringify(response, null, 2)], {type:'application/json'});
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'aio-local-config-redacted.json'; link.click(); URL.revokeObjectURL(link.href);
      setPill('config-output', '✓ Exported redacted stack config (aio-local-config-redacted.json).', 'ok');
      notify('Configuration exported successfully.');
    } catch (error) {
      setPill('config-output', `Export failed: ${error.message}`, 'error');
      notify('Export failed: ' + error.message, true);
    } finally {
      setBusy(btn, false);
    }
  };
  const handleImportConfig = async (event) => {
    const file = event.target.files?.[0]; if (!file) return;
    if (!confirm('Importing this configuration will overwrite existing settings. Do you want to proceed?')) {
      event.target.value = '';
      return;
    }
    const importLabel = document.getElementById('import-config-label');
    if (importLabel) importLabel.setAttribute?.('aria-busy', 'true');
    setPill('config-output', `Importing ${file.name}…`, 'busy');
    try {
      const data = JSON.parse(await file.text());
      const values = data.values && typeof data.values === 'object' ? data.values : data;
      // Derived from `fields` (top of this file) so a provider added to the
      // setup form is importable automatically. The old hardcoded list
      // silently dropped OFFCLOUD_API_KEY and SEEDR_API_KEY even though
      // exports can contain them. NZB_INDEXER_URL is not a setup field
      // (it is a hidden input), so it stays as an explicit extra.
      const importKeys = [
        'BASE_URL', 'AIOMETADATA_HOST', 'AIOMETADATA_TEMPLATE',
        'AIO_ANIME_REPLICAS', 'AIO_TUNNEL_REPLICAS', 'ENABLE_ANIME_SOURCES',
        ...fields.map(([key]) => key),
        'NZB_INDEXER_URL',
      ];
      for (const key of importKeys) {
        if (typeof data[key] === 'string') values[key] = data[key];
      }
      const legacyProfileKey = 'COMPOSE_' + 'PROFILES';
      const legacyProfileVal = typeof values[legacyProfileKey] === 'string'
        ? values[legacyProfileKey]
        : (typeof data[legacyProfileKey] === 'string'
          ? data[legacyProfileKey]
          : (typeof data.profile === 'string' ? data.profile : ''));
      if (legacyProfileVal) {
        const migrated = migrateLegacyComposeProfilesValue(legacyProfileVal);
        if (values.AIO_ANIME_REPLICAS === undefined && migrated.AIO_ANIME_REPLICAS !== undefined) {
          values.AIO_ANIME_REPLICAS = migrated.AIO_ANIME_REPLICAS;
        }
        if (values.AIO_TUNNEL_REPLICAS === undefined && migrated.AIO_TUNNEL_REPLICAS !== undefined) {
          values.AIO_TUNNEL_REPLICAS = migrated.AIO_TUNNEL_REPLICAS;
        }
        if (values.ENABLE_ANIME_SOURCES === undefined && migrated.AIO_ANIME_REPLICAS === '1') {
          values.ENABLE_ANIME_SOURCES = 'true';
        }
      }
      delete values[legacyProfileKey];
      const result = await api('/api/config-import', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({format:'aio-local-config-v1', values})});
      const updatedCount = result.updated ? result.updated.length : 0;
      setPill('config-output', `✓ Imported ${updatedCount} supported settings.`, 'ok');
      notify(`Configuration imported successfully (${updatedCount} settings updated).`);
      if (typeof loadSettings === 'function') await loadSettings();
    } catch (error) {
      setPill('config-output', `Import failed: ${error.message}`, 'error');
      notify('Import failed: ' + error.message, true);
    } finally {
      if (importLabel) importLabel.removeAttribute?.('aria-busy');
      event.target.value = '';
    }
  };
  const providerCheckSelect = document.getElementById('provider-check');
  const providerKeyInput = document.getElementById('provider-key');
  const syncProviderKeyPlaceholder = () => {
    if (!providerCheckSelect || !providerKeyInput) return;
    if (providerCheckSelect.value === 'usenet') {
      providerKeyInput.placeholder = 'Tests saved Usenet NNTP server (no key needed)';
    } else if (providerCheckSelect.value === 'nzb') {
      providerKeyInput.placeholder = 'Paste NZB key or leave blank for saved';
    } else {
      providerKeyInput.placeholder = 'Paste key to test';
    }
  };
  function revealAndScroll(hash) {
    if (!hash || hash === '#' || !hash.startsWith('#')) return;
    try {
      if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
      const target = document.querySelector(hash);
      if (target) {
        let parent = target.parentElement;
        while (parent) {
          if (parent.tagName === 'DETAILS' && !parent.open) {
            parent.open = true;
          }
          parent = parent.parentElement;
        }
        if (typeof target.scrollIntoView === 'function') {
          window.portalNavigation?.showTarget(target);
          target.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      }
    } catch (_) {}
  }

  // Backdrop-click / Escape handling shared by the three <dialog> modals.
  // A click only dismisses a dialog when the pointer went down outside
  // it, so dragging inside the dialog cannot close it by accident.
  const wireDialogBackdrop = (dialog, closeFn, withFormSubmit) => {
    if (!dialog) return;
    let pointerDownBackdrop = false;
    dialog.addEventListener('pointerdown', (e) => {
      const rect = dialog.getBoundingClientRect();
      pointerDownBackdrop = (
        e.clientX < rect.left ||
        e.clientX > rect.right ||
        e.clientY < rect.top ||
        e.clientY > rect.bottom
      );
    });
    dialog.addEventListener('click', (e) => {
      const rect = dialog.getBoundingClientRect();
      const isOutside = (
        e.clientX < rect.left ||
        e.clientX > rect.right ||
        e.clientY < rect.top ||
        e.clientY > rect.bottom
      );
      if (isOutside && pointerDownBackdrop) {
        closeFn();
      }
      pointerDownBackdrop = false;
    });
    dialog.addEventListener('cancel', (e) => {
      e.preventDefault();
      closeFn();
    });
    if (withFormSubmit) {
      dialog.querySelector?.('form[method="dialog"]')?.addEventListener('submit', (e) => {
        e.preventDefault();
        closeFn();
      });
    }
  };
  wireDialogBackdrop(document.getElementById('service-log-dialog'), () => closeLogDialog(), true);
  wireDialogBackdrop(document.getElementById('lumiere-stats-dialog'), () => closeLumiereStatsDialog(), true);
  wireDialogBackdrop(document.getElementById('service-frame-modal'), () => closeServiceViewer(), false);

  // Operation bindings, in the original binding order. Plain rows are
  // [element id, event, handler]. Op rows are [element id, 'op',
  // state-pill id, busy label, body] and are wrapped in runOpAction
  // (disables the button, drives the state pill) by the dispatcher.
  const operationBindings = [
  ['refresh-maintenance', 'click', () => refreshMaintenance().catch(error => notify(error.message, true))],
  ['btn-refresh-backups', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-refresh-backups');
    setBusy(btn, true, 'Refreshing…');
    setPill('backup-action-status', 'Refreshing…', 'busy');
    try {
      if (typeof refreshBackupsList === 'function') await refreshBackupsList();
      setPill('backup-action-status', 'Archives refreshed', 'ok');
    } catch (error) {
      const out = document.getElementById('maintenance-output');
      if (out) out.textContent = `Could not load backup archives: ${error.message}`;
      setPill('backup-action-status', 'Refresh failed', 'error');
      notify(`Could not load backup archives: ${error.message}`, true);
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-refresh-activity', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-refresh-activity');
    setBusy(btn, true, 'Refreshing…');
    try {
      await refreshActivityJournal();
    } catch (error) {
      notify(`Could not load activity journal: ${error.message}`, true);
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-maintenance-prune-backups', 'click', event => {
    const keepVal = document.getElementById('backup-keep-last')?.value || 7;
    if (typeof pruneBackups === 'function') pruneBackups(keepVal, event.currentTarget);
  }],
  ['btn-maint-check-updates', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-maint-check-updates');
    setBusy(btn, true, 'Checking…');
    setPill('maintenance-release-pill', 'Checking…', 'busy');
    try {
      const plan = await api('/api/update-plan');
      const cmds = Array.isArray(plan?.commands) && plan.commands.length ? plan.commands.join(' && ') : 'See Updates tab';
      const summaryText = `Plan: ${plan?.status || 'manual-review'} • Backup first: ${plan?.backupFirst ? 'recommended' : 'optional'} • Commands: ${cmds}`;
      const summaryEl = document.getElementById('maintenance-release-summary');
      if (summaryEl) summaryEl.textContent = summaryText;
      const maintOut = document.getElementById('maintenance-output');
      if (maintOut) maintOut.textContent = JSON.stringify(plan, null, 2);
      const updateOut = document.getElementById('update-output');
      if (updateOut) updateOut.textContent = JSON.stringify(plan, null, 2);
      setPill('maintenance-release-pill', 'Plan ready', 'ok');
    } catch (error) {
      const summaryEl = document.getElementById('maintenance-release-summary');
      if (summaryEl) summaryEl.textContent = `Update plan check failed: ${error.message}`;
      setPill('maintenance-release-pill', 'Check failed', 'error');
      notify(`Update plan check failed: ${error.message}`, true);
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-restart-stack', 'click', async event => {
    const button = event?.currentTarget || document.getElementById('btn-restart-stack');
    if (!confirm('Restart stack containers? Active streams will briefly pause.')) return;
    setBusy(button, true, 'Restarting…');
    setPill('maintenance-status-pill', 'Restarting…', 'busy');
    setPill('readiness-status-pill', 'Restarting…', 'busy');
    try {
      const result = await api('/api/restart', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      });
      if (result && result.success === false) {
        throw new Error(result.error || result.message || 'Stack restart failed');
      }
      const msg = result?.message || 'Stack restart initiated.';
      const readinessOut = document.getElementById('readiness-output');
      if (readinessOut) readinessOut.textContent = msg;
      setPill('maintenance-status-pill', 'Restart initiated', 'warn');
      setPill('readiness-status-pill', 'Restarting', 'warn');
      notify(msg, false);
    } catch (error) {
      const readinessOut = document.getElementById('readiness-output');
      if (readinessOut) readinessOut.textContent = `Stack restart failed: ${error.message}`;
      setPill('maintenance-status-pill', 'Restart failed', 'error');
      setPill('readiness-status-pill', 'Restart failed', 'error');
      notify(`Stack restart failed: ${error.message}`, true);
    } finally {
      setBusy(button, false);
    }
  }],
  ['refresh-resources', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('refresh-resources');
    setBusy(btn, true, 'Checking…');
    setPill('resources-status-pill', 'Checking…', 'busy');
    try {
      const result = await api('/api/resources');
      document.getElementById('resources-output').textContent = result.success ? `${result.container_count} containers\n${result.total_mem_gb} GB memory\n${result.total_cpu_percent}% CPU` : result.error;
      setPill('resources-status-pill', result.success ? `${result.container_count} active` : 'Unavailable', result.success ? 'ok' : 'warn');
    } catch (error) {
      document.getElementById('resources-output').textContent = error.message;
      setPill('resources-status-pill', 'Check failed', 'error');
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-maint-lumiere-stats', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-maint-lumiere-stats');
    setBusy(btn, true, 'Loading…');
    setPill('maint-lumiere-status', 'Checking…', 'busy');
    setPill('maint-db-pill', 'Checking…', 'busy');
    try {
      const res = await api('/api/lumiere/stats');
      const label = typeof lumiereStatusLabel === 'function' ? lumiereStatusLabel(res) : (res?.ready ? 'Ready' : 'Checked');
      const state = res?.online === false ? 'warn' : (res?.ready ? 'ok' : 'warn');
      setPill('maint-lumiere-status', label, state);
      setPill('maint-db-pill', 'Updated', 'ok');
      const out = document.getElementById('maint-db-output');
      if (out) {
        const lines = [`LumiereDB: ${label}`];
        if (res?.docs !== undefined && res?.docs !== null) lines.push(`Indexed titles: ${res.docs}`);
        if (res?.episodes !== undefined && res?.episodes !== null) lines.push(`Episodes mapped: ${res.episodes}`);
        if (res?.generationId) lines.push(`Generation: ${res.generationId}`);
        out.textContent = lines.join('\n');
      }
      if (typeof showLumiereStats === 'function') showLumiereStats();
    } catch (error) {
      setPill('maint-lumiere-status', 'Unavailable', 'error');
      setPill('maint-db-pill', 'Error', 'error');
      const out = document.getElementById('maint-db-output');
      if (out) out.textContent = `LumiereDB stats failed: ${error.message}`;
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-maint-lumiere-rebuild', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-maint-lumiere-rebuild');
    const badge = document.getElementById('maint-lumiere-status');
    setPill('maint-db-pill', 'Rebuilding…', 'busy');
    const out = document.getElementById('maint-db-output');
    if (out) out.textContent = 'Requesting LumiereDB index rebuild…';
    const ok = typeof startLumiereRebuild === 'function'
      ? await startLumiereRebuild(btn, badge)
      : false;
    setPill('maint-db-pill', ok ? 'Rebuild verified' : 'Check logs', ok ? 'ok' : 'warn');
    if (out && badge?.textContent) out.textContent = `LumiereDB: ${badge.textContent}`;
  }],
  ['btn-maint-zilean-check', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('btn-maint-zilean-check');
    setBusy(btn, true, 'Checking…');
    setPill('maint-zilean-status', 'Checking…', 'busy');
    setPill('maint-db-pill', 'Checking…', 'busy');
    try {
      const res = await api('/api/zilean-stats');
      const stats = res?.stats || res || {};
      const healthy = Boolean(stats.healthy);
      const latency = stats.latency_ms !== undefined && stats.latency_ms !== null ? ` (${stats.latency_ms}ms)` : '';
      const statusText = healthy ? `Online${latency}` : (stats.status || 'Offline');
      setPill('maint-zilean-status', statusText, healthy ? 'ok' : 'error');
      setPill('maint-db-pill', healthy ? 'Healthy' : 'Attention', healthy ? 'ok' : 'warn');
      const out = document.getElementById('maint-db-output');
      if (out) {
        const lines = [`Zilean DMM: ${statusText}`];
        if (stats.message) lines.push(`Detail: ${stats.message}`);
        if (stats.engine) lines.push(`Engine: ${stats.engine}`);
        if (stats.cached_hashes !== undefined && stats.cached_hashes !== null) lines.push(`Cached hashes: ${stats.cached_hashes}`);
        out.textContent = lines.join('\n');
      }
    } catch (error) {
      setPill('maint-zilean-status', 'Check failed', 'error');
      setPill('maint-db-pill', 'Error', 'error');
      const out = document.getElementById('maint-db-output');
      if (out) out.textContent = `Zilean check failed: ${error.message}`;
    } finally {
      setBusy(btn, false);
    }
  }],
  ['btn-maint-zilean-logs', 'click', () => {
    if (typeof showContainerLogs === 'function') showContainerLogs('zilean');
  }],
  ['preview-cache', 'click', event => runCacheAction(event.currentTarget, true)],
  ['clean-cache', 'click', event => runCacheAction(event.currentTarget, false)],
  ['btn-copy-diagnostics', 'click', event => {
    const summary = typeof buildDiagnosticsSummary === 'function' ? buildDiagnosticsSummary() : '';
    if (summary && typeof copyToClipboard === 'function') {
      copyToClipboard(summary, 'Diagnostics summary copied to clipboard.', event.currentTarget);
    }
  }],
  ['btn-test-reachability', 'click', event => {
    if (typeof runReachabilityCheck === 'function') {
      return runReachabilityCheck({
        button: event.currentTarget,
        resultsId: 'reachability-results',
        summaryId: 'reachability-summary',
        statusDotId: 'reachability-status-dot'
      });
    }
  }],
  ['run-diagnostics', 'op', 'diagnostics-state-pill', 'Running…', async () => {
    try {
      const result = await api('/api/diagnostics');
      const lines = [];
      lines.push('=== READINESS & COMPONENT HEALTH ===');
      for (const item of (result.checks || [])) {
        const mark = item.status === 'ready' ? '✓' : (item.status === 'attention' ? '⚠' : '✗');
        lines.push(`${mark} ${item.name.toUpperCase()}: ${item.detail}`);
      }
      lines.push('\n=== REACHABLE SERVICES ===');
      const reachable = (result.integrations || []).filter(i => i.reachable);
      const unreachable = (result.integrations || []).filter(i => !i.reachable && i.enabled !== false);
      lines.push(`• Online (${reachable.length}): ` + (reachable.map(i => i.name).join(', ') || 'none'));
      if (unreachable.length > 0) {
        lines.push(`• Offline (${unreachable.length}): ` + unreachable.map(i => i.name).join(', '));
      }
      lines.push('\n=== SAVED CREDENTIALS (REDACTED) ===');
      lines.push((result.configuredKeys || []).join(', ') || 'No provider keys configured.');
      if ((result.warnings || []).length > 0) {
        lines.push('\n=== SETUP WARNINGS ===');
        for (const warning of result.warnings) lines.push(`• ${warning}`);
      }
      output('diagnostics-output').textContent = lines.join('\n');
      const hasIssues = (result.checks || []).some(c => c.status !== 'ready') || unreachable.length > 0;
      setOpPill('diagnostics-state-pill', hasIssues ? 'warn' : 'ok', hasIssues ? 'Attention' : 'Healthy');
    } catch (error) {
      output('diagnostics-output').textContent = error.message;
      setOpPill('diagnostics-state-pill', 'error', 'Failed');
    }
  }],
  ['run-smoke-test', 'op', 'smoke-state-pill', 'Testing…', async () => {
    try {
      const result = await api('/api/smoke-test', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({kind:document.getElementById('smoke-kind').value, id:document.getElementById('smoke-id').value})});
      output('smoke-output').textContent = JSON.stringify(result, null, 2);
      const ok = result?.success !== false && result?.ok !== false;
      setOpPill('smoke-state-pill', ok ? 'ok' : 'warn', ok ? 'Passed' : 'Attention');
    } catch (error) {
      output('smoke-output').textContent = error.message;
      setOpPill('smoke-state-pill', 'error', 'Failed');
    }
  }],
  ['provider-check', 'change', syncProviderKeyPlaceholder],
  ['validate-provider', 'op', 'provider-state-pill', 'Validating…', async () => {
    try {
      const provider = document.getElementById('provider-check').value;
      const rawKey = document.getElementById('provider-key').value;
      const key = (provider === 'nzb' && !rawKey.trim()) ? 'saved' : rawKey;
      const result = await api('/api/validate-provider', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({provider, key})});
      const status = String(result.status || '').toLowerCase();
      output('provider-output').textContent = `${String(result.status || 'UNKNOWN').toUpperCase()}: ${result.detail}`;
      document.getElementById('provider-key').value = '';
      if (['ok', 'valid', 'ready', 'connected'].includes(status)) {
        setOpPill('provider-state-pill', 'ok', 'Valid');
      } else if (['warn', 'attention', 'unavailable'].includes(status)) {
        setOpPill('provider-state-pill', 'warn', 'Attention');
      } else {
        setOpPill('provider-state-pill', 'error', 'Invalid');
      }
    } catch (error) {
      output('provider-output').textContent = error.message;
      setOpPill('provider-state-pill', 'error', 'Failed');
    }
  }],
  ['recommend-profile', 'op', 'profile-state-pill', 'Checking…', async () => {
    try {
      output('profile-output').textContent = JSON.stringify(await api('/api/profile-recommendation'), null, 2);
      setOpPill('profile-state-pill', 'ok', 'Ready');
    } catch (error) {
      output('profile-output').textContent = error.message;
      setOpPill('profile-state-pill', 'error', 'Failed');
    }
  }],
  ['proxy-format', 'change', () => {
    generateProxySnippet();
  }],
  ['generate-proxy', 'click', async () => {
    await generateProxySnippet();
  }],
  ['copy-proxy-config', 'click', async (e) => {
    let text = document.getElementById('proxy-output')?.textContent;
    if (!text || text === 'Not generated yet.') {
      await generateProxySnippet();
      text = document.getElementById('proxy-output')?.textContent;
    }
    if (text && text !== 'Not generated yet.') {
      copyToClipboard(text, 'Proxy configuration copied to clipboard.', e.currentTarget);
    }
  }],
  ['show-update-plan', 'op', 'update-state-pill', 'Checking…', async () => {
    try {
      output('update-output').textContent = JSON.stringify(await api('/api/update-plan'), null, 2);
      setOpPill('update-state-pill', 'ok', 'Loaded');
    } catch (error) {
      output('update-output').textContent = error.message;
      setOpPill('update-state-pill', 'error', 'Failed');
    }
  }],
  ['export-config', 'click', handleExportConfig],
  ['quick-export-config', 'click', handleExportConfig],
  ['export-profile', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('export-profile');
    setBusy(btn, true, 'Downloading…');
    setPill('config-output', 'Preparing AIOStreams profile…', 'busy');
    try {
      const response = await fetch('/api/export-profile');
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      const blob = await response.blob();
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'aio-local-optimized-profile.json'; link.click(); URL.revokeObjectURL(link.href);
      setPill('config-output', '✓ Downloaded AIOStreams profile (aio-local-optimized-profile.json).', 'ok');
    } catch (error) {
      setPill('config-output', `Profile export failed: ${error.message}`, 'error');
    } finally {
      setBusy(btn, false);
    }
  }],
  ['export-aiometa-profile', 'click', async event => {
    const btn = event?.currentTarget || document.getElementById('export-aiometa-profile');
    setBusy(btn, true, 'Downloading…');
    setPill('config-output', 'Preparing AIOMetadata profile…', 'busy');
    try {
      const response = await fetch('/api/export-aiometadata');
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      const blob = await response.blob();
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'aio-local-aiometadata-profile.json'; link.click(); URL.revokeObjectURL(link.href);
      setPill('config-output', '✓ Downloaded AIOMetadata profile (aio-local-aiometadata-profile.json).', 'ok');
    } catch (error) {
      setPill('config-output', `AIOMetadata export failed: ${error.message}`, 'error');
    } finally {
      setBusy(btn, false);
    }
  }],
  ['import-config', 'change', handleImportConfig],
  ['quick-import-config', 'change', handleImportConfig],
  ['logs-container-select', 'change', (e) => {
    showContainerLogs(e.target.value);
  }],
  ['open-service-logs', 'click', () => showContainerLogs()],
  ['copy-service-logs', 'click', event => {
    copyToClipboard(document.getElementById('container-logs-output').textContent, 'Service logs copied.', event.currentTarget);
  }],
  ['btn-fetch-logs', 'click', () => {
    const container = document.getElementById('logs-container-select')?.value || 'aiostreams';
    showContainerLogs(container);
  }],
  ['btn-inspect-container-logs', 'click', () => {
    showContainerLogs();
  }],
  ['close-log-dialog', 'click', (e) => {
    e.preventDefault();
    closeLogDialog();
  }],
  ['close-lumiere-stats-dialog', 'click', (e) => {
    e.preventDefault();
    closeLumiereStatsDialog();
  }],
  ['btn-refresh-lumiere-stats', 'click', () => {
    showLumiereStats();
  }],
  ['btn-rebuild-lumiere-from-modal', 'click', async (e) => {
    e.preventDefault();
    await startLumiereRebuild(e.currentTarget);
  }],
  ['service-frame-back', 'click', (e) => {
    e.preventDefault();
    closeServiceViewer();
  }],
  ['service-frame-close', 'click', (e) => {
    e.preventDefault();
    closeServiceViewer();
  }],
  ['topbar-copy-manifest', 'click', (e) => {
    if (currentManifest) {
      copyToClipboard(currentManifest, 'AIOStreams manifest URL copied to clipboard.', e.currentTarget);
    } else {
      notify('Manifest URL not ready yet', true);
    }
  }],
  ['btn-save-apply', 'click', () => {
    const setupBtn = document.getElementById('setup-button');
    if (setupBtn && !setupBtn.disabled) {
      setupBtn.click();
    }
  }],
  ['btn-discard-changes', 'click', () => {
    if (setupSaveInFlight) {
      notify('Wait for the current save before discarding changes.', true);
      return;
    }
    loadSettings().then(applied => {
      if (applied) notify('Unsaved changes discarded');
    }).catch(error => notify(error.message, true));
  }],
  ['service-frame-reload', 'click', () => {
    const iframe = document.getElementById('service-frame-iframe');
    if (iframe && iframe.src && iframe.src !== 'about:blank') {
      try {
        iframe.contentWindow.location.reload();
        return;
      } catch (_) {}
      iframe.src = iframe.src;
    }
  }],
  ['btn-toggle-setup-logs', 'click', () => {
    const setupDetails = document.getElementById('setup-details');
    if (setupDetails) {
      setupDetails.open = !setupDetails.open;
            const toggleBtn = document.getElementById('btn-toggle-setup-logs');
      if (toggleBtn) {
        toggleBtn.textContent = setupDetails.open ? 'Hide details' : 'Show details';
      }
      if (setupDetails.open) {
        setupDetails.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
  }],
  ['btn-probe-flaresolverr', 'op', 'flaresolverr-state-pill', 'Checking…', async () => {
    const out = output('flaresolverr-output');
    if (out) out.textContent = 'Checking Bypassarr (FlareSolverr API) connection...';
    try {
      const res = await api('/api/flaresolverr');
      const status = String(res.status || '').toLowerCase();
      if (out) out.textContent = `${String(res.status || 'UNKNOWN').toUpperCase()}: ${res.message}`;
      if (['ok', 'online', 'healthy', 'ready'].includes(status)) {
        setOpPill('flaresolverr-state-pill', 'ok', 'Online');
      } else {
        setOpPill('flaresolverr-state-pill', 'warn', 'Attention');
      }
    } catch (err) {
      if (out) out.textContent = `Offline: ${err.message}`;
      setOpPill('flaresolverr-state-pill', 'error', 'Offline');
    }
  }],
  ['btn-run-benchmark', 'op', 'benchmark-state-pill', 'Running…', async () => {
    const out = output('benchmark-output');
    if (out) out.textContent = 'Measuring latency across stack components…';
    try {
      const res = await api('/api/benchmark');
      const lines = [];
      let unreachableCount = 0;
      if (res.internal_latencies) {
        for (const [name, info] of Object.entries(res.internal_latencies)) {
          if (info.status !== 'ok') unreachableCount += 1;
          lines.push(`• ${name}: ${info.status === 'ok' ? `${info.latency_ms} ms (OK)` : `Unreachable (${info.error})`}`);
        }
      }
      if (res.debrid_latencies && Object.keys(res.debrid_latencies).length > 0) {
        lines.push('\nUpstream Debrid APIs:');
        for (const [name, info] of Object.entries(res.debrid_latencies)) {
          lines.push(`• ${name}: ${info.latency_ms ? `${info.latency_ms} ms` : info.status}`);
        }
      }
      if (out) out.textContent = lines.join('\n') || JSON.stringify(res, null, 2);
      setOpPill('benchmark-state-pill', unreachableCount > 0 ? 'warn' : 'ok', unreachableCount > 0 ? 'Partial' : 'Complete');
    } catch (err) {
      if (out) out.textContent = `Benchmark failed: ${err.message}`;
      setOpPill('benchmark-state-pill', 'error', 'Failed');
    }
  }],
  ['btn-test-aniskip', 'click', async (e) => {
    const btn = e.currentTarget;
    const resBox = document.getElementById('aniskip-test-results');
    const id = document.getElementById('aniskip-test-id')?.value || 'tt9335498';
    const ep = document.getElementById('aniskip-test-ep')?.value || '1';
    if (resBox) {
      resBox.style.display = 'block';
      resBox.textContent = 'Querying AniSkip database…';
    }
    btn.disabled = true;
    try {
      const res = await api(`/api/aniskip?id=${encodeURIComponent(id)}&episode=${encodeURIComponent(ep)}`);
      if (res && res.found) {
        const fmt = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
        const parts = [];
        const labelMap = {
          'op': 'Opening (OP)',
          'mixed-op': 'Mixed OP',
          'ed': 'Ending (ED)',
          'mixed-ed': 'Mixed ED',
          'recap': 'Recap'
        };
        if (Array.isArray(res.results)) {
          for (const item of res.results) {
            const start = item?.interval?.startTime;
            const end = item?.interval?.endTime;
            if (typeof start === 'number' && typeof end === 'number') {
              const label = labelMap[item.skipType] || String(item.skipType || 'Skip').toUpperCase();
              parts.push(`${label}: ${fmt(start)} – ${fmt(end)}`);
            }
          }
        }
        if (parts.length === 0) {
          if (res.skip_times?.op) parts.push(`Opening (OP): ${fmt(res.skip_times.op[0])} – ${fmt(res.skip_times.op[1])}`);
          if (res.skip_times?.ed) parts.push(`Ending (ED): ${fmt(res.skip_times.ed[0])} – ${fmt(res.skip_times.ed[1])}`);
        }
        const malId = res.malId ?? res.mal_id ?? '?';
        if (resBox) resBox.textContent = `✓ AniSkip Found (MAL ID: ${malId}): ${parts.join(' · ') || 'Timestamps detected'}`;
      } else {
        if (resBox) resBox.textContent = `ℹ ${res.reason || 'No skip intervals indexed yet for this episode.'}`;
      }
    } catch (err) {
      if (resBox) resBox.textContent = `Error querying AniSkip: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  }],
  ['test-webhook-btn', 'click', async (e) => {
    const btn = e.currentTarget;
    const urlInput = document.getElementById('discord-webhook-url');
    const webhookUrl = urlInput ? urlInput.value.trim() : '';
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Testing…';
    try {
      const res = await api('/api/webhook-test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: webhookUrl })
      });
      if (res && res.success) {
        showToast('✓ Webhook test notification sent successfully!');
      } else {
        showToast('Webhook test failed: ' + (res?.error || res?.message || 'Unknown error'));
      }
    } catch (err) {
      showToast('Webhook test error: ' + err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  }],
  ];
  for (const entry of operationBindings) {
    if (entry[1] === 'op') {
      const [id, , pillId, busyLabel, fn] = entry;
      document.getElementById(id)?.addEventListener('click', event => runOpAction(event.currentTarget, pillId, busyLabel, fn));
    } else {
      const [id, event, handler] = entry;
      document.getElementById(id)?.addEventListener(event, handler);
    }
  }

  // One-off setup that is not a listener binding.
  syncProviderKeyPlaceholder();
  const proxyUrlInput = document.getElementById('proxy-url');
  if (proxyUrlInput && !proxyUrlInput.value) {
    proxyUrlInput.value = document.getElementById('base-url')?.value || (typeof window !== 'undefined' && window.location ? window.location.origin : '');
  }

  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('click', (e) => {
      const link = e.target?.closest?.('a[href^="#"]');
      if (!link) return;
      const hash = link.getAttribute?.('href');
      if (hash && hash !== '#') {
        revealAndScroll(hash);
      }
    });
  }

  if (typeof window !== 'undefined') {
    if (window.location && window.location.hash) {
      setTimeout(() => revealAndScroll(window.location.hash), 150);
    }
    if (typeof window.addEventListener === 'function') {
      window.addEventListener('hashchange', () => {
        revealAndScroll(window.location.hash);
      });
    }
  }
}

function resourceThresholdLevel(percent, kind = 'mem') {
  const val = Number(percent) || 0;
  if (kind === 'cpu') {
    if (val > 60) return { level: 'high', textClass: 'text-red' };
    if (val > 20) return { level: 'warn', textClass: 'text-amber' };
    return { level: 'ok', textClass: 'text-green' };
  }
  if (kind === 'stack_cpu') {
    if (val > 80) return { level: 'high', textClass: 'text-red' };
    if (val > 50) return { level: 'warn', textClass: 'text-amber' };
    return { level: 'ok', textClass: 'text-green' };
  }
  if (val >= 85) return { level: 'high', textClass: 'text-red' };
  if (val >= 70) return { level: 'warn', textClass: 'text-amber' };
  return { level: 'ok', textClass: 'text-green' };
}

function formatTelemetryTime(timestamp) {
  const dt = timestamp ? new Date(timestamp) : new Date();
  if (Number.isNaN(dt.getTime())) return String(timestamp || '--');
  try {
    return dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch (_) {
    return dt.toISOString().slice(11, 19);
  }
}

function updateHealthLastUpdated(timestamp, state = 'ok', prefix = 'Updated') {
  const badge = document.getElementById('health-last-updated');
  if (!badge) return;
  if (badge.dataset) badge.dataset.state = state;
  if (state === 'loading') {
    badge.textContent = 'Updating…';
    badge.title = 'Refreshing container and watchdog telemetry…';
    return;
  }
  if (state === 'error') {
    badge.textContent = 'Update failed';
    badge.title = timestamp ? `Last telemetry refresh failed (${timestamp})` : 'Telemetry refresh failed';
    return;
  }
  const dt = timestamp ? new Date(timestamp) : new Date();
  badge.textContent = `${prefix}: ${formatTelemetryTime(dt)}`;
  badge.title = Number.isNaN(dt.getTime()) ? String(timestamp || '') : dt.toISOString();
}

function syncZileanCacheCardIndicator(stats = {}) {
  const badge = document.getElementById('zilean-scraping-badge');
  const hint = document.getElementById('zilean-schedule-hint');
  const card = document.getElementById('zilean-cache-card');
  if (!badge && !hint && !card) return;

  const env = (typeof cachedEnv !== 'undefined' && cachedEnv) ? cachedEnv : {};
  const dmmToggle = document.getElementById('enable-dmm');
  const pauseToggle = document.getElementById('zilean-pause-scraping');
  const schedInput = document.getElementById('zilean-scrape-schedule');
  const tzInput = document.getElementById('stack-tz');

  const dmmEnabled = dmmToggle
    ? Boolean(dmmToggle.checked)
    : !['false', '0'].includes(String(env.ENABLE_DMM ?? 'true').toLowerCase());
  const envPaused = ['false', '0'].includes(
    String(env.ZILEAN_ENABLE_SCRAPING ?? env.ENABLE_DMM ?? 'true').toLowerCase()
  );
  const scrapingPaused = pauseToggle
    ? Boolean(pauseToggle.checked)
    : (typeof stats?.scraping_paused === 'boolean'
      ? stats.scraping_paused
      : (typeof stats?.scraping_enabled === 'boolean' ? !stats.scraping_enabled : envPaused));

  const schedule = (schedInput?.value?.trim?.() || '')
    || stats?.scrape_schedule
    || env.ZILEAN_SCRAPE_SCHEDULE
    || '0 6 * * *';
  const tz = (tzInput?.value?.trim?.() || '')
    || stats?.tz
    || env.TZ
    || 'UTC';

  let state = 'active';
  let label = 'Scraping active';
  let hintText = `Schedule: ${schedule} (${tz})`;

  if (!dmmEnabled) {
    state = 'off';
    label = 'Search off';
    hintText = 'DMM search disabled in Setup';
  } else if (scrapingPaused) {
    state = 'paused';
    label = 'Scraping paused';
    hintText = `Local search active · Schedule paused (${schedule} ${tz})`;
  }

  if (badge) {
    badge.textContent = label;
    if (badge.dataset) badge.dataset.state = state;
    badge.title = hintText;
  }
  if (hint) hint.textContent = hintText;
  if (card?.dataset) card.dataset.zileanState = state;
}

function renderTelemetryFleetRows(tbody, containers) {
  if (!tbody || !Array.isArray(containers)) return;
  if (typeof tbody.replaceChildren === 'function') tbody.replaceChildren();
  else tbody.innerHTML = '';
  if (containers.length === 0) {
    const emptyRow = document.createElement('tr');
    emptyRow.innerHTML = '<td colspan="6" class="telemetry-empty-cell">No active containers reported.</td>';
    tbody.appendChild(emptyRow);
    return;
  }
  containers.forEach(c => {
    const tr = document.createElement('tr');
    const cpuNum = parseFloat(c.cpu_percent) || 0;
    const cpuInfo = resourceThresholdLevel(cpuNum, 'cpu');
    const cpuWidth = Math.min(Math.max(cpuNum, 0), 100);
    const memPctNum = parseFloat(c.mem_percent) || 0;
    const memInfo = resourceThresholdLevel(memPctNum, 'mem');
    const memWidth = Math.min(Math.max(memPctNum, 0), 100);
    const rawStatus = String(c.status || 'running').toLowerCase();
    const isStopped = ['exited', 'dead', 'stopped', 'unhealthy', 'offline', 'error'].some(s => rawStatus.includes(s));
    const isWarn = !isStopped && ['paused', 'restarting', 'starting', 'degraded'].some(s => rawStatus.includes(s));
    const statusClass = isStopped ? 'badge-danger' : (isWarn ? 'badge-warn' : 'badge-healthy');
    const statusLabel = rawStatus ? rawStatus.toUpperCase() : 'RUNNING';
    tr.innerHTML = `
      <td><strong>${escapeHtml(c.name)}</strong></td>
      <td class="${cpuInfo.textClass}">
        <div class="telemetry-mini-cell">
          <strong>${escapeHtml(c.cpu_percent)}%</strong>
          <div class="telemetry-mini-bar"><div class="telemetry-mini-fill" data-level="${cpuInfo.level}" style="width: ${cpuWidth}%"></div></div>
        </div>
      </td>
      <td>${escapeHtml(c.mem_used_mb)} MB <span class="muted">/ ${escapeHtml(c.mem_limit_mb)} MB</span></td>
      <td class="${memInfo.textClass}">
        <div class="telemetry-mini-cell">
          <strong>${escapeHtml(c.mem_percent)}%</strong>
          <div class="telemetry-mini-bar"><div class="telemetry-mini-fill" data-level="${memInfo.level}" style="width: ${memWidth}%"></div></div>
        </div>
      </td>
      <td class="muted">${escapeHtml(c.net_io)}</td>
      <td><span class="${statusClass}">● ${escapeHtml(statusLabel)}</span></td>
    `;
    tbody.appendChild(tr);
  });
}

function formatCardCheckedAt(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(11, 19);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}Z`;
}

function updateServiceCardResources(containers, checkedAt) {
  if (Array.isArray(containers)) lastCardResources = containers;
  if (checkedAt) lastCardCheckedAt = checkedAt;
  document.querySelectorAll('[data-zilean-badge]').forEach((badge) => {
    const z = lastZileanStats;
    if (!z) return;
    const bits = [`Zilean · ${z.status || (z.healthy ? 'online' : 'offline')}`];
    if (z.latency_ms !== undefined && z.latency_ms !== null) bits.push(`${Math.round(Number(z.latency_ms) || 0)}ms`);
    if (z.engine) bits.push(String(z.engine));
    badge.textContent = bits.join(' · ');
  });
  if (!Array.isArray(lastCardResources) || !lastCardResources.length) return;
  // Manager-compose containers are named <project>-<service>-<n> and
  // cloudflared ships as aio-tunnel, so match by service suffix.
  const findContainer = (key) => {
    if (!key) return null;
    const wanted = [key, `${key}-1`];
    const found = lastCardResources.find((c) => {
      const n = String(c?.name || '').toLowerCase();
      return wanted.includes(n) || wanted.some((w) => n.endsWith(`-${w}`));
    });
    if (found) return found;
    if (key === 'cloudflared') {
      return lastCardResources.find((c) => String(c?.name || '').toLowerCase() === 'aio-tunnel') || null;
    }
    return null;
  };
  const checked = formatCardCheckedAt(lastCardCheckedAt);
  const levelOf = (value, kind) => (typeof resourceThresholdLevel === 'function' ? resourceThresholdLevel(value, kind) : { level: 'ok' });
  const fmtMb = (mb) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`);
  const mkRow = (label, value, pct, info) => {
    const row = document.createElement('div');
    row.className = 'service-card-res-row';
    const labelEl = document.createElement('span');
    labelEl.className = 'service-card-res-label';
    labelEl.textContent = label;
    const valueEl = document.createElement('strong');
    valueEl.className = 'service-card-res-value';
    valueEl.textContent = value;
    const bar = document.createElement('div');
    bar.className = 'telemetry-mini-bar service-card-res-bar';
    const fill = document.createElement('div');
    fill.className = 'telemetry-mini-fill';
    if (fill.dataset) fill.dataset.level = info?.level || 'ok';
    fill.style.width = `${Math.min(Math.max(pct, 0), 100)}%`;
    bar.appendChild(fill);
    row.append(labelEl, valueEl, bar);
    return row;
  };
  document.querySelectorAll('[data-resources-for]').forEach((host) => {
    const key = host.dataset?.resourcesFor || '';
    const c = findContainer(key);
    if (!c) { host.hidden = true; return; }
    const cpuNum = parseFloat(c.cpu_percent) || 0;
    const memPct = parseFloat(c.mem_percent) || 0;
    const memUsed = Number(c.mem_used_mb || 0);
    const memLimit = Number(c.mem_limit_mb || 0);
    host.replaceChildren(
      mkRow('CPU', `${cpuNum.toFixed(1)}%`, cpuNum, levelOf(cpuNum, 'cpu')),
      mkRow('MEMORY', memLimit ? `${fmtMb(memUsed)} / ${fmtMb(memLimit)}` : fmtMb(memUsed), memPct, levelOf(memPct, 'mem')),
    );
    if (checked) {
      const t = document.createElement('span');
      t.className = 'service-card-checked';
      t.textContent = `checked ${checked}`;
      host.appendChild(t);
    }
    host.hidden = false;
  });
}

function buildDiagnosticsSummary() {
  const readText = (id, fallback = '') => {
    const el = document.getElementById(id);
    const txt = (el?.textContent || '').trim();
    return txt || fallback;
  };
  const lines = [
    '=== AIO PORTAL DIAGNOSTICS SUMMARY ===',
    `Captured: ${new Date().toISOString()}`,
    `Last Telemetry Update: ${readText('health-last-updated', 'Not recorded')}`,
    '',
    '--- TELEMETRY ---',
    `Containers: ${readText('health-fleet-count', '--')}`,
    `Memory: ${readText('health-mem-used', '--')} (${readText('health-mem-host', '--')})`,
    `CPU Load: ${readText('health-cpu-load', '--')} (${readText('health-cpu-sub', '--')})`,
    `Watchdog: ${readText('health-watchdog-state', '--')}`,
    `Backups: ${readText('health-backup-summary', '--')}`,
    `Zilean DMM: ${readText('zilean-dmm-availability', '--')} [${readText('zilean-scraping-badge', '--')}] | ${readText('zilean-torrent-hash-count', '--')} | ${readText('zilean-last-sync-status', '--')}`,
    `Zilean Schedule: ${readText('zilean-schedule-hint', '--')}`
  ];

  const tbody = document.getElementById('telemetry-table-body');
  if (tbody && Array.isArray(tbody.children) && tbody.children.length > 0) {
    const rows = Array.from(tbody.children)
      .map(tr => Array.from(tr.children || []).map(td => (td.textContent || '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | '))
      .filter(row => row && !row.includes('Loading live container metrics'));
    if (rows.length > 0) {
      lines.push('', '--- CONTAINER FLEET ---', ...rows);
    }
  }

  lines.push('', '--- DIAGNOSTICS SUITE ---', readText('diagnostics-output', 'Not run yet.'));
  lines.push('', '--- REACHABILITY ---', readText('reachability-summary', 'Not tested yet.'));
  const reachDetails = readText('reachability-results', '');
  if (reachDetails) {
    lines.push(reachDetails.replace(/\s+\n/g, '\n').replace(/\n{3,}/g, '\n\n'));
  }

  const optionalOutputs = [
    ['BENCHMARK', 'benchmark-output', 'Not run yet.'],
    ['BYPASSARR', 'flaresolverr-output', 'Not probed yet.'],
    ['SMOKE TEST', 'smoke-output', 'Not run yet.'],
    ['PROVIDER CHECK', 'provider-output', 'Not run yet.'],
    ['PROFILE RECOMMENDATION', 'profile-output', 'Not run yet.'],
    ['UPDATE PLAN', 'update-output', 'Backup is recommended before updates.']
  ];
  for (const [label, id, placeholder] of optionalOutputs) {
    const val = readText(id, '');
    if (val && val !== placeholder) {
      lines.push('', `--- ${label} ---`, val);
    }
  }
  return lines.join('\n');
}

async function updateZileanCacheStats(providedStats) {
  const availEl = document.getElementById('zilean-dmm-availability');
  const countEl = document.getElementById('zilean-torrent-hash-count');
  const syncEl = document.getElementById('zilean-last-sync-status');
  if (!availEl && !countEl && !syncEl) return;

  try {
    let stats = providedStats;
    if (!stats || typeof stats !== 'object' || Object.keys(stats).length === 0) {
      let res = null;
      try {
        res = await api('/api/zilean-stats');
      } catch (_) {
        res = await api('/api/zilean');
      }
      stats = (res && res.stats) ? res.stats : (res || {});
    }
    const isHealthy = Boolean(stats.healthy);
    syncZileanCacheCardIndicator(stats);

    if (availEl) {
      availEl.textContent = isHealthy ? 'Available' : 'Unavailable';
      availEl.className = isHealthy ? 'stat-val text-green' : 'stat-val text-amber';
    }
    if (countEl) {
      const bits = [];
      if (stats.status_code) bits.push(`HTTP ${stats.status_code}`);
      if (stats.latency_ms) bits.push(`${stats.latency_ms} ms`);
      if (stats.engine) bits.push(String(stats.engine));
      countEl.textContent = `Zilean: ${bits.length ? bits.join(' · ') : 'not reported'}`;
    }
    if (syncEl) {
      if (stats.last_sync) {
        syncEl.textContent = `Last Sync: ${stats.last_sync}`;
      } else if (isHealthy) {
        syncEl.textContent = `Last Sync: ${stats.latency_ms ? `Active (${stats.latency_ms}ms)` : 'Synced'}`;
      } else {
        syncEl.textContent = `Last Sync: ${stats.error || 'Offline'}`;
      }
    }
  } catch (err) {
    syncZileanCacheCardIndicator({});
    if (availEl) {
      availEl.textContent = 'Unavailable';
      availEl.className = 'stat-val text-amber';
    }
    if (countEl) countEl.textContent = 'Zilean: unavailable';
    if (syncEl) syncEl.textContent = `Last Sync: ${err.message || 'Offline'}`;
  }
}

let healthInterval = null;

function renderFleetLatency(watchdog) {
  const badge = document.getElementById('topbar-latency-badge');
  if (!badge) return;
  const measured = value => Number.isFinite(value) && value >= 0;
  let latency = watchdog.latency_ms;
  if (!measured(latency) && Array.isArray(watchdog.services)) {
    const samples = watchdog.services.map(service => service?.latency_ms).filter(measured);
    if (samples.length) latency = samples.reduce((sum, value) => sum + value, 0) / samples.length;
  }
  const available = measured(latency);
  const ms = Math.round(latency);
  badge.className = 'host-badge latency-badge';
  if (available) badge.className += ' ' + (ms < 50 ? 'latency-green' : ms < 200 ? 'latency-yellow' : 'latency-red');
  const text = document.getElementById('topbar-latency-text') || badge;
  text.textContent = available ? ms + ' ms' : '— ms';
  badge.title = available ? 'Fleet latency' : 'No latency measurements available';
}

function applyTelemetrySnapshot(data, { stream = false } = {}) {
  if (!data) return;
  const res = data.resources || {};
  const wd = data.watchdog || {};
  renderFleetLatency(wd);
  const bk = data.backup || {};
  const idx = data.indexer_health || {};
  const zil = data.zilean || {};
  if (data.zilean) lastZileanStats = data.zilean;

  const countEl = document.getElementById('health-fleet-count');
  if (countEl && (!stream || res.container_count !== undefined)) {
    countEl.textContent = `${res.container_count || 0} Containers`;
  }

  const memPct = Number(res.host_mem_percent || 0);
  const memThreshold = resourceThresholdLevel(memPct, 'mem');
  const memEl = document.getElementById('health-mem-used');
  if (memEl && (!stream || res.total_mem_gb !== undefined)) {
    memEl.textContent = `${res.total_mem_gb || 0} GB`;
    memEl.className = `stat-val ${memThreshold.textClass}`;
  }

  const memSubEl = document.getElementById('health-mem-host');
  if (memSubEl && (!stream || res.host_limit_gb !== undefined)) {
    memSubEl.textContent = `of ${res.host_limit_gb || 0} GB Host (${res.host_mem_percent || 0}%)`;
  }

  const memFill = document.getElementById('health-mem-fill');
  if (memFill && (!stream || res.host_mem_percent !== undefined)) {
    memFill.style.width = `${Math.min(Math.max(memPct, 0), 100)}%`;
    if (memFill.dataset) memFill.dataset.level = memThreshold.level;
  }

  const cpuPct = Number(res.total_cpu_percent || 0);
  const cpuThreshold = resourceThresholdLevel(cpuPct, 'stack_cpu');
  const cpuEl = document.getElementById('health-cpu-load');
  if (cpuEl && (!stream || res.total_cpu_percent !== undefined)) {
    cpuEl.textContent = `${res.total_cpu_percent || 0}%`;
    cpuEl.className = `stat-val ${cpuThreshold.textClass}`;
  }

  const cpuFill = document.getElementById('health-cpu-fill');
  if (cpuFill && (!stream || res.total_cpu_percent !== undefined)) {
    cpuFill.style.width = `${Math.min(Math.max(cpuPct, 0), 100)}%`;
    if (cpuFill.dataset) cpuFill.dataset.level = cpuThreshold.level;
  }

  const cpuSubEl = document.getElementById('health-cpu-sub');
  if (cpuSubEl && (!stream || res.container_count !== undefined)) {
    cpuSubEl.textContent = `Across ${res.container_count || 'active'} containers`;
  }

  const wdEl = document.getElementById('health-watchdog-state');
  if (wdEl && (!stream || wd.total_services !== undefined)) {
    const degradedIdx = Array.isArray(idx.degraded_indexers) ? idx.degraded_indexers.filter(d => d && d.name) : [];
    const idxText = idx.total_indexers ? ` (${idx.healthy_indexers}/${idx.total_indexers} Indexers${degradedIdx.length ? ` · degraded: ${degradedIdx.map(d => d.name).join(', ')}` : ''})` : '';
    const wdHealthy = (wd.overall || wd.overall_status) === 'healthy';
    wdEl.textContent = `${wd.healthy_count || 0} / ${wd.total_services || 0} Online${idxText}`;
    wdEl.className = wdHealthy ? 'stat-val text-green' : 'stat-val text-amber';
    wdEl.title = degradedIdx.length ? degradedIdx.map(d => `${d.name} disabled until ${d.disabled_till || 'unknown'}`).join('\n') : '';
  }

  const bkEl = document.getElementById('health-backup-summary');
  if (bkEl && (!stream || bk.count !== undefined)) {
    const zilText = zil.healthy ? ' • Zilean DMM Active' : '';
    bkEl.textContent = `${bk.count || 0} Backups (${bk.total_size_mb || 0} MB) • Retaining 7${zilText}`;
  }

  updateHealthLastUpdated(data.timestamp, 'ok', stream ? 'Live' : 'Updated');

  if (Array.isArray(res.containers) && res.containers.length) {
    lastCardResources = res.containers;
    lastCardCheckedAt = data.timestamp || '';
  }
  // Service probes may arrive without host container statistics.
  if (data.zilean || res.containers?.length) updateServiceCardResources();
}

async function refreshEngineStatus() {
  const valEl = document.getElementById('engine-status-val');
  const subEl = document.getElementById('engine-status-sub');
  try {
    const data = await api('/api/engine-status');
    if (!valEl) return;
    if (!data || !data.available) {
      valEl.textContent = 'Unavailable';
      if (subEl) subEl.textContent = 'Engine API not reachable';
      return;
    }
    const program = data.program || {};
    valEl.textContent = program.running ? 'Running' : 'Stopped';
    valEl.className = program.running ? 'stat-val text-green' : 'stat-val text-amber';
    const bits = [];
    if (program.version) bits.push(`v${String(program.version).replace(/^v/, '')}`);
    if (typeof program.uptimeMs === 'number') bits.push(`up ${Math.round(program.uptimeMs / 60000)}m`);
    for (const kind of ['usenet', 'torrent']) {
      const engine = data.engines?.[kind];
      if (engine) bits.push(`${kind}: ${engine.state}${engine.via ? ` via ${engine.via}` : ''}`);
      const lib = data.library?.[kind];
      if (lib && typeof lib.total === 'number') bits.push(`${kind} library ${lib.total}`);
    }
    if (subEl) subEl.textContent = bits.join(' · ') || 'Engine idle';
  } catch (_) {
    if (valEl) valEl.textContent = 'Unavailable';
    if (subEl) subEl.textContent = 'Engine API not reachable';
  }
}

async function refreshHealthTelemetry() {
  try {
    const data = await api('/api/health-stats');
    if (!data || !data.success) {
      updateHealthLastUpdated(null, 'error');
      return false;
    }

    applyTelemetrySnapshot(data, { stream: false });
    refreshEngineStatus().catch(() => {});
    await updateZileanCacheStats(data.zilean || {});

    const tbody = document.getElementById('telemetry-table-body');
    if (tbody && Array.isArray(data.resources?.containers)) {
      renderTelemetryFleetRows(tbody, data.resources.containers);
    }
    return true;
  } catch (err) {
    updateHealthLastUpdated(err?.message, 'error');
    console.error('Failed to refresh health telemetry:', err);
    return false;
  }
}

function initApplicationUpdates() {
  const weekly = document.getElementById('weekly-updates');
  const run = document.getElementById('apply-updates');
  const rollback = document.getElementById('rollback-updates');
  const status = document.getElementById('update-schedule-state');
  const output = document.getElementById('update-results');
  if (!weekly || !run || !rollback || !status || !output) return;
  let loading = false;
  let timer;
  let previous = [];
  const visible = () => !document.hidden && !run.closest('[hidden]');
  const actions = {
    run: () => api('/api/updates/run', {method:'POST'}),
    rollback: () => api('/api/updates/rollback', {method:'POST'}),
    enable: () => api('/api/updates/enable', {method:'POST'}),
    disable: () => api('/api/updates/disable', {method:'POST'})
  };
  async function refresh(action) {
    clearTimeout(timer);
    if (loading || (!action && !visible())) return;
    loading = true;
    weekly.disabled = run.disabled = rollback.disabled = true;
    let wait = 30000;
    try {
      const data = await (action ? actions[action]() : api('/api/updates'));
      previous = data.rollback || [];
      weekly.checked = Boolean(data.next);
      weekly.disabled = run.disabled = Boolean(data.running);
      rollback.disabled = data.running || !previous.length;
      status.textContent = [
        data.running ? 'Updating applications…' : '',
        data.next ? 'Next run ' + new Date(data.next * 1000).toLocaleString() : 'Weekly updates off',
        data.last ? 'Last run ' + new Date(data.last * 1000).toLocaleString() : ''
      ].filter(Boolean).join(' · ');
      output.textContent = Object.entries(data.results || {}).map(([service,result]) => service + ' — ' + result).join('\n');
      if (data.running) wait = 3000;
    } catch (error) {
      status.textContent = error.status === 409 ? 'Busy or no rollback available. Checking again…' : 'Update controller unavailable. Retrying…';
      if (error.status === 409) wait = 3000;
    } finally {
      loading = false;
      if (visible()) timer = setTimeout(() => refresh(), wait);
    }
  }
  weekly.addEventListener('change', () => {
    const enable = weekly.checked;
    weekly.checked = !enable;
    if (!enable || confirm('Apply weekly updates starting in seven days? Services may restart during playback.')) {
      return refresh(enable ? 'enable' : 'disable');
    }
  });
  run.addEventListener('click', () => {
    if (confirm('Apply the pinned images now? Changed services will restart and playback may pause.')) return refresh('run');
  });
  rollback.addEventListener('click', () => {
    if (confirm('Disable weekly updates and restore previous images for ' + previous.join(', ') + '? Databases will stay unchanged.')) return refresh('rollback');
  });
  document.addEventListener('portal:navigation', () => refresh());
  document.addEventListener('visibilitychange', () => refresh());
  refresh();
}

function initHealthTelemetry() {
  document.getElementById('refresh-health')?.addEventListener('click', async event => {
    const btn = event.currentTarget;
    const origText = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.setAttribute?.('aria-busy', 'true');
      btn.textContent = 'Refreshing…';
    }
    if (typeof updateHealthLastUpdated === 'function') updateHealthLastUpdated(null, 'loading');
    try {
      const ok = await refreshHealthTelemetry();
      if (ok) {
        notify('Stack health updated ↻');
      } else {
        notify('Stack health refresh failed', true);
      }
    } catch (err) {
      notify(`Stack health refresh failed: ${err.message}`, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.removeAttribute?.('aria-busy');
        btn.textContent = origText;
      }
    }
  });

  document.getElementById('run-watchdog-probe')?.addEventListener('click', async event => {
    const btn = event.currentTarget;
    const origText = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.setAttribute?.('aria-busy', 'true');
      btn.textContent = 'Probing…';
    }
    try {
      notify('Running watchdog probe…');
      const probeRes = await api('/api/watchdog', { method: 'POST' });
      notify(`Watchdog probe complete: ${probeRes.healthy_count || 0}/${probeRes.total_services || 0} services healthy!`);
      await refreshHealthTelemetry();
    } catch (e) {
      notify(`Watchdog probe failed: ${e.message}`, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.removeAttribute?.('aria-busy');
        btn.textContent = origText;
      }
    }
  });

  document.getElementById('btn-prune-backups')?.addEventListener('click', async event => {
    const keepVal = document.getElementById('backup-keep-last')?.value || 5;
    try {
      await pruneBackups(keepVal, event.currentTarget);
    } catch (err) {
      notify(`Failed to prune backups: ${err.message}`, true);
    }
  });

  const select = document.getElementById('auto-refresh-select');
  const advanced = document.getElementById('advanced-tools');
  const sectionVisible = id => {
    if (!window.portalNavigation) return !!advanced?.open;
    const section = document.getElementById(id);
    return !!section && !section.closest('[hidden]');
  };
  const updateInterval = () => {
    clearInterval(healthInterval);
    healthInterval = null;
    const interval = Number(select?.value);
    if (sectionVisible('telemetry') && !document.hidden && interval > 0) {
      healthInterval = setInterval(refreshHealthTelemetry, interval);
    }
  };
  select?.addEventListener('change', updateInterval);
  let healthVisible = false, maintenanceVisible = false;
  const refreshVisibleSection = () => {
    const health = sectionVisible('telemetry') && !document.hidden;
    const maintenance = sectionVisible('maintenance') && !document.hidden;
    if (health && !healthVisible) refreshHealthTelemetry();
    if (maintenance && !maintenanceVisible) refreshMaintenance().catch(error => notify(error.message, true));
    healthVisible = health;
    maintenanceVisible = maintenance;
    updateInterval();
  };
  document.addEventListener('portal:navigation', refreshVisibleSection);
  refreshVisibleSection();
  advanced?.addEventListener('toggle', () => {
    updateInterval();
    if (advanced.open && !document.hidden) {
      refreshHealthTelemetry();
      refreshMaintenance().catch(error => notify(error.message, true));
    }
  });

  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        if (healthEventSource) {
          try { healthEventSource.close(); } catch (_) {}
          healthEventSource = null;
        }
        if (healthInterval) {
          clearInterval(healthInterval);
          healthInterval = null;
        }
        if (pollTimer) {
          clearTimeout(pollTimer);
          pollTimer = null;
        }
        if (readinessTimer) {
          clearTimeout(readinessTimer);
          readinessTimer = null;
        }
      } else {
        startHealthStream();
        pollSetup();
        pollPlaybackReadiness();
        if (sectionVisible('telemetry')) refreshHealthTelemetry();
        updateInterval();
      }
    });
  }
}

let healthEventSource = null;

function applyHealthStreamPayload(data) {
  if (!data) return;
  const isFlatProbe = !data.watchdog && (Array.isArray(data.services) || data.overall_status !== undefined || data.healthy_count !== undefined);
  const res = data.resources || {};
  const wd = isFlatProbe ? data : (data.watchdog || {});
  const zil = data.zilean || data.zilean_stats || {};
  const normalized = isFlatProbe
    ? {
        timestamp: data.timestamp,
        resources: res,
        watchdog: { ...wd, overall: wd.overall || wd.overall_status },
        zilean: zil,
        indexer_health: data.indexer_health || {}
      }
    : {
        ...data,
        watchdog: { ...wd, overall: wd.overall || wd.overall_status }
      };

  applyTelemetrySnapshot(normalized, { stream: true });

  if (zil && Object.keys(zil).length > 0) {
    updateZileanCacheStats(zil);
  }

  const tbody = document.getElementById('telemetry-table-body');
  if (tbody && Array.isArray(res.containers) && res.containers.length > 0) {
    renderTelemetryFleetRows(tbody, res.containers);
  }
}

function startHealthStream() {
  if (typeof window === 'undefined' || !window.EventSource) return;
  if (typeof document !== 'undefined' && document.hidden) return;
  if (healthEventSource) {
    try { healthEventSource.close(); } catch (_) {}
    healthEventSource = null;
  }
  try {
    healthEventSource = new EventSource('/api/health-stream');
    const onTelemetry = (e) => {
      try {
        const payload = JSON.parse(e.data);
        applyHealthStreamPayload(payload);
      } catch (err) {
        console.warn('Failed to parse SSE telemetry:', err);
      }
    };
    healthEventSource.addEventListener('telemetry', onTelemetry);
    healthEventSource.onmessage = onTelemetry;
    healthEventSource.onerror = () => {
      if (healthEventSource) {
        healthEventSource.close();
        healthEventSource = null;
      }
    };
  } catch (_) {}
}

async function initPlayerPreferences() {
  const audioSel = document.getElementById('player-pref-audio-lang');
  const subSel = document.getElementById('player-pref-sub-lang');
  const modeSel = document.getElementById('player-pref-sub-mode');
  const fontSel = document.getElementById('player-pref-font-scale');
  const saveBtn = document.getElementById('btn-save-player-prefs');
  const outPre = document.getElementById('player-prefs-output');

  if (!saveBtn) return;

  try {
    const prefs = await api('/api/player-preferences');
    if (prefs) {
      const audio = prefs.audio_language || prefs.audioLanguage;
      const sub = prefs.subtitle_language || prefs.subtitleLanguage;
      const mode = prefs.subtitle_mode || prefs.subtitleMode;
      const scale = prefs.font_scale || prefs.fontScale;
      if (audioSel && audio) audioSel.value = audio;
      if (subSel && sub) subSel.value = sub;
      if (modeSel && mode) modeSel.value = mode;
      if (fontSel && scale) fontSel.value = String(scale);
      if (outPre) {
        outPre.textContent = `Loaded preferences: audio=${audio || 'eng'}, subtitles=${sub || 'eng'} (${mode || 'forced'}), scale=${scale || 100}%`;
      }
    }
  } catch (err) {
    if (outPre) outPre.textContent = `Using default presets (error: ${err.message})`;
  }

  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    const origText = saveBtn.textContent;
    saveBtn.textContent = 'Saving…';
    try {
      const payload = {
        audio_language: audioSel ? audioSel.value : 'eng',
        subtitle_language: subSel ? subSel.value : 'eng',
        subtitle_mode: modeSel ? modeSel.value : 'forced',
        font_scale: fontSel ? Number(fontSel.value) : 100
      };
      const res = await api('/api/player-preferences', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res && res.success) {
        const merge = res.config_merge || res.aiostreams_sync || null;
        const mergeErr = res.sync_error || res.aiostreams_error || (merge && merge.error) || '';
        const mergeOk = merge ? (merge.ok !== false && merge.synced !== false && !mergeErr) : (res.synced === true);
        let mergeLine = 'AIOStreams config merge: not configured — prefs are portal-local until the stack password is applied.';
        if (mergeErr || (merge && merge.ok === false) || (merge && merge.synced === false)) {
          const reason = mergeErr || merge?.message || merge?.status || 'merge failed';
          mergeLine = `AIOStreams config merge: FAILED (${reason})`;
          notify(`Player presets saved locally, but AIOStreams config merge failed: ${reason}`, true);
        } else if (mergeOk) {
          const detail = (res.sync_detail && res.sync_detail.audioLanguage === 'merged')
            ? 'audio language merged into AIOStreams; subtitle/font presets portal-local (AIOStreams has no subtitle setting)'
            : (merge && (merge.message || merge.status)) || 'synced';
          mergeLine = `AIOStreams config merge: ${detail}`;
          notify('Player presets saved; audio language merged into AIOStreams.');
        } else if (res.warning) {
          mergeLine = `AIOStreams config merge: ${res.warning}`;
          notify(`Player presets saved (${res.warning})`);
        } else {
          notify('Player presets saved successfully! 💾');
        }
        if (outPre) {
          outPre.textContent = `✓ Saved at ${new Date().toLocaleTimeString()} — ${mergeLine}\n` + JSON.stringify(res.preferences || payload, null, 2);
        }
      } else {
        throw new Error(res?.detail || res?.error || 'Failed to save player preferences');
      }
    } catch (err) {
      notify(`Failed to save player presets: ${err.message}`, true);
      if (outPre) outPre.textContent = `Error: ${err.message}`;
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = origText;
    }
  });
}

function arrayBufferToBase64(buffer) {
  let binary = '';
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < bytes.byteLength; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return window.btoa(binary);
}

function base64ToArrayBuffer(base64) {
  const binary = window.atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes.buffer;
}

async function deriveAesGcmKey(passphrase, saltBytes, iterations = 600000) {
  const enc = new TextEncoder();
  const rawKey = await window.crypto.subtle.importKey(
    'raw',
    enc.encode(passphrase),
    { name: 'PBKDF2' },
    false,
    ['deriveKey']
  );
  return window.crypto.subtle.deriveKey(
    {
      name: 'PBKDF2',
      salt: saltBytes,
      iterations: iterations,
      hash: 'SHA-256'
    },
    rawKey,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt']
  );
}

const BUNDLE_IMPORT_ALLOWED_KEYS = new Set([
  'BASE_URL', 'AIOMETADATA_HOST', 'AIOMETADATA_TEMPLATE', 'AIO_ANIME_REPLICAS', 'AIO_TUNNEL_REPLICAS',
  'PORT_PORTAL', 'PORT_AIOSTREAMS', 'PORT_AIOMETADATA', 'PORT_BTTRSUBS', 'PORT_PICTORIUM',
  'STREAMING_MODE', 'BACKUP_SCHEDULE', 'BACKUP_KEEP_LAST', 'WATCHDOG_INTERVAL', 'ADDON_PASSWORD', 'TZ',
  'ENABLE_ANIME_SOURCES', 'ENABLE_TORRENTIO', 'TORRENTIO_URL', 'ENABLE_DMM',
  'ZILEAN_ENABLE_SCRAPING', 'ZILEAN_SCRAPE_SCHEDULE', 'ZILEAN_BATCH_SIZE', 'ZILEAN_THREADS', 'ZILEAN_GC_SERVER',
  'ZILEAN_CPU_LIMIT', 'ZILEAN_CPU_SHARES', 'ZILEAN_USE_LUCENE',
  'SCRAPER_TIMEOUT_MS', 'BUILTIN_DEFAULT_ZILEAN_TIMEOUT',
  'LUMIERE_SEARCH_RESULT_LIMIT', 'LUMIERE_SEARCH_TIMEOUT_MS', 'LUMIERE_SEARCH_TTL_SECONDS', 'LUMIERE_SUGGEST_TIMEOUT_MS',
  'ETL_POLL_INTERVAL', 'ETL_REBUILD_WINDOW',
  'ENABLE_REMUXDB', 'JELLYFIN_ENABLED', 'JELLYFIN_PIN_SIGN_IN', 'AIO_ROOT_REDIRECT_TO_PLAYER',
  'AIO_PRECACHE_NEXT_EPISODE', 'AIO_PRECACHE_FAILOVER',
  'AIO_AUTO_REMOVE_DOWNLOADS', 'AIO_PRELOAD_STREAMS', 'AIO_AUTOPLAY_METHOD',
  'TRANSCODER_HWACCEL', 'TRANSCODER_PREFERRED_LANG', 'TRANSCODER_MAX_BITRATE', 'TRANSCODER_MAX_HEIGHT', 'TRANSCODER_CACHE_MB',
  'AIO_ARE_YOU_STILL_THERE', 'AIO_AYST_EPISODES', 'AIO_AYST_COOLDOWN_MINUTES',
  'AIO_RESULT_LIMIT_GLOBAL', 'AIO_RESULT_LIMIT_RESOLUTION', 'AIO_PREFERRED_RESOLUTION', 'AIO_PROWLARR_FALLBACK_THRESHOLD',
  'AIO_LIVE_TV_ENABLED', 'AIO_LIVE_TV_M3U_URL', 'AIO_LIVE_TV_XMLTV_URL',
  'AIO_LIVE_TV_XTREAM_SERVER', 'AIO_LIVE_TV_XTREAM_USERNAME', 'AIO_LIVE_TV_XTREAM_PASSWORD',
  'DISCORD_WEBHOOK_URL',
  'CLOUDFLARE_TUNNEL_TOKEN', 'CLOUDFLARE_ZONE_ID', 'CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_ORIGIN_URL',
  'TMDB_API_KEY', 'TVDB_API_KEY', 'FANART_API_KEY', 'MDBLIST_API_KEY', 'GEMINI_API_KEY', 'RPDB_API_KEY',
  'REALDEBRID_API_KEY', 'TORBOX_API_KEY', 'PREMIUMIZE_API_KEY', 'ALLDEBRID_API_KEY',
  'DEBRIDLINK_API_KEY', 'EASYDEBRID_API_KEY', 'OFFCLOUD_API_KEY', 'SEEDR_API_KEY',
  'EASYNEWS_USER', 'EASYNEWS_PASSWORD',
  'TRAKT_CLIENT_ID', 'TRAKT_CLIENT_SECRET', 'SIMKL_CLIENT_ID', 'SIMKL_CLIENT_SECRET',
  'ANILIST_CLIENT_ID', 'ANILIST_CLIENT_SECRET', 'ANILIST_TOKEN',
  'SUBDL_API_KEY', 'SUBSOURCE_API_KEY', 'WYZIE_API_KEY', 'OPENSUBTITLES_API_KEY',
  'BTTRSUBS_MANIFEST_URL',
  'MEDIA_INFO_PROBE', 'MEDIA_INFO_PROBE_ON', 'BTTRSUBS_PUBLIC_URL', 'CACHE_WARMUP_ON_STARTUP',
  'STREAM_CACHE_TTL', 'PIPELINE_CACHE_TTL', 'PICTORIUM_QUALITY_SOURCE', 'LUMIERE_SUGGEST_ENABLED',
  'PROWLARR_EXTRA_INDEXERS', 'FLARESOLVERR_LOG_LEVEL', 'BYPASSARR_HTTP_PROBE_FIRST', 'PORT_FLARESOLVERR', 'JIKAN_API_BASE', 'YOMI_INDEXER_ENABLED', 'YOMI_PUBLIC_URL', 'YOMI_TMDB_TOKEN', 'YOMI_ADMIN_TOKEN', 'PORT_YOMI', 'PORT_ANIME_META',
  'ZILEAN_MEM_LIMIT', 'FLARESOLVERR_MEM_LIMIT', 'AIOMETADATA_MEM_LIMIT',
  'AIOSTREAMS_MEM_LIMIT', 'POSTGRES_MEM_LIMIT', 'PICTORIUM_MEM_LIMIT',
  'PROWLARR_MEM_LIMIT', 'BTTRSUBS_MEM_LIMIT', 'YOMI_MEM_LIMIT',
  'LUMIERE_MEM_LIMIT', 'REDIS_MEM_LIMIT',
  'USENET_ENABLED', 'USENET_HOST', 'USENET_PORT', 'USENET_USER', 'USENET_PASS',
  'USENET_CONNECTIONS', 'USENET_SSL', 'USENET_PRIORITY', 'USENET_PAR2_REBUILD',
  'USENET_EXTRA_SERVERS', 'USENET_EXTRA_INDEXERS',
  'NZB_INDEXER_URL', 'NZB_INDEXER_API_KEY'
]);

function decodeBase64Utf8(b64) {
  if (!b64 || typeof b64 !== 'string') return '';
  const bytes = new Uint8Array(base64ToArrayBuffer(b64));
  return new TextDecoder().decode(bytes);
}

function filterImportedBundleEnv(rawEnv) {
  if (!rawEnv || typeof rawEnv !== 'object' || Array.isArray(rawEnv)) return {};
  const working = { ...rawEnv };
  if (working.USENET_USER_B64 && !working.USENET_USER) {
    try { working.USENET_USER = decodeBase64Utf8(working.USENET_USER_B64); } catch (_) {}
  }
  if (working.USENET_PASS_B64 && !working.USENET_PASS) {
    try { working.USENET_PASS = decodeBase64Utf8(working.USENET_PASS_B64); } catch (_) {}
  }
  for (const field of ['USENET_EXTRA_SERVERS', 'USENET_EXTRA_INDEXERS']) {
    const b64Key = `${field}_B64`;
    if (working[b64Key] && !working[field]) {
      try {
        const parsed = JSON.parse(decodeBase64Utf8(working[b64Key]));
        if (Array.isArray(parsed)) working[field] = parsed;
      } catch (_) {}
    }
  }
  const legacyProfileKey = 'COMPOSE_' + 'PROFILES';
  if (typeof working[legacyProfileKey] === 'string' && working[legacyProfileKey].trim()) {
    const migrated = migrateLegacyComposeProfilesValue(working[legacyProfileKey]);
    if (working.AIO_ANIME_REPLICAS === undefined) working.AIO_ANIME_REPLICAS = migrated.AIO_ANIME_REPLICAS;
    if (working.AIO_TUNNEL_REPLICAS === undefined) working.AIO_TUNNEL_REPLICAS = migrated.AIO_TUNNEL_REPLICAS;
  }
  const filtered = {};
  for (const [key, val] of Object.entries(working)) {
    if (key.endsWith('_B64')) continue;
    if (key === 'AIO_PORTAL_MANAGED_PASSWORD' || key === 'AIOMETADATA_APPLIED_TEMPLATE' || key === 'AIO_PASSWORD_PREVIOUS') continue;
    if (!BUNDLE_IMPORT_ALLOWED_KEYS.has(key)) continue;
    if (val === undefined || val === null) continue;
    if (key === 'ADDON_PASSWORD' && (typeof val !== 'string' || !/^[A-Za-z0-9_.!@%+~=-]{12,64}$/.test(val))) continue;
    filtered[key] = val;
  }
  return filtered;
}

function initEncryptedBundle() {
  const passInput = document.getElementById('bundle-passphrase');
  const exportBtn = document.getElementById('btn-export-encrypted-bundle');
  const importBtn = document.getElementById('btn-import-encrypted-bundle');
  const fileInput = document.getElementById('bundle-file-input');
  const outputPre = document.getElementById('bundle-output');

  if (!exportBtn || !importBtn || !fileInput) return;

  exportBtn.addEventListener('click', async () => {
    const passphrase = passInput ? passInput.value.trim() : '';
    if (!passphrase || passphrase.length < 6) {
      notify('Passphrase must be at least 6 characters for client-side encryption.', true);
      if (passInput) passInput.focus();
      return;
    }

    exportBtn.disabled = true;
    exportBtn.textContent = 'Encrypting…';
    try {
      const rawBundle = await api('/api/config-bundle-raw', { method: 'POST' }).catch(() => null);
      const envData = (rawBundle && rawBundle.env) || await api('/api/env').catch(() => ({}));
      const prefsData = (rawBundle && rawBundle.player_preferences) || await api('/api/player-preferences').catch(() => ({}));
      const bundlePayload = {
        env: envData,
        player_preferences: prefsData,
        version: 'aio-bundle-v2',
        exported_at: new Date().toISOString()
      };

      const salt = window.crypto.getRandomValues(new Uint8Array(16));
      const iv = window.crypto.getRandomValues(new Uint8Array(12));
      const key = await deriveAesGcmKey(passphrase, salt, 600000);

      const enc = new TextEncoder();
      const encodedPayload = enc.encode(JSON.stringify(bundlePayload));
      const ciphertext = await window.crypto.subtle.encrypt(
        { name: 'AES-GCM', iv },
        key,
        encodedPayload
      );

      const exportObject = {
        format: 'aio-bundle-v2',
        algorithm: 'AES-256-GCM',
        iterations: 600000,
        salt: arrayBufferToBase64(salt),
        iv: arrayBufferToBase64(iv),
        ciphertext: arrayBufferToBase64(ciphertext),
        created_at: new Date().toISOString()
      };

      const blob = new Blob([JSON.stringify(exportObject, null, 2)], { type: 'application/json' });
      const dlUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = dlUrl;
      a.download = `aio-bundle-encrypted-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(dlUrl);

      notify('Encrypted settings bundle exported successfully! 🔐');
      if (outputPre) {
        outputPre.textContent = `✓ Exported AES-256-GCM bundle (${exportObject.ciphertext.length} bytes encrypted payload). Keep your passphrase safe.`;
      }
    } catch (err) {
      notify(`Export failed: ${err.message}`, true);
      if (outputPre) outputPre.textContent = `Export error: ${err.message}`;
    } finally {
      exportBtn.disabled = false;
      exportBtn.textContent = 'Export Encrypted Bundle 🔐';
    }
  });

  importBtn.addEventListener('click', () => {
    const passphrase = passInput ? passInput.value.trim() : '';
    if (!passphrase) {
      notify('Please enter your bundle passphrase above before selecting an import file.', true);
      if (passInput) passInput.focus();
      return;
    }
    fileInput.click();
  });

  fileInput.addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;

    const passphrase = passInput ? passInput.value.trim() : '';
    if (!passphrase) {
      notify('Please enter your bundle passphrase to decrypt.', true);
      fileInput.value = '';
      return;
    }

    if (outputPre) outputPre.textContent = `Decrypting ${file.name}…`;
    try {
      const text = await file.text();
      const bundle = JSON.parse(text);
      if (bundle.format !== 'aio-bundle-v2' || !bundle.ciphertext || !bundle.salt || !bundle.iv) {
        throw new Error('Invalid bundle format: missing aio-bundle-v2 structure.');
      }

      const salt = base64ToArrayBuffer(bundle.salt);
      const iv = base64ToArrayBuffer(bundle.iv);
      const ciphertext = base64ToArrayBuffer(bundle.ciphertext);
      const iterations = bundle.iterations || 600000;
      let key;
      let decryptedBytes;
      try {
        key = await deriveAesGcmKey(passphrase, new Uint8Array(salt), iterations);
        decryptedBytes = await window.crypto.subtle.decrypt(
          { name: 'AES-GCM', iv: new Uint8Array(iv) },
          key,
          ciphertext
        );
      } catch (decryptErr) {
        if (iterations !== 100000) {
          key = await deriveAesGcmKey(passphrase, new Uint8Array(salt), 100000);
          decryptedBytes = await window.crypto.subtle.decrypt(
            { name: 'AES-GCM', iv: new Uint8Array(iv) },
            key,
            ciphertext
          );
        } else {
          throw decryptErr;
        }
      }

      const dec = new TextDecoder();
      const decryptedJson = dec.decode(decryptedBytes);
      const data = JSON.parse(decryptedJson);

      let restoredEnv = false;
      let restoredPrefs = false;

      const filteredEnv = filterImportedBundleEnv(data.env);
      if (Object.keys(filteredEnv).length > 0) {
        await api('/api/save-env', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(filteredEnv)
        });
        restoredEnv = true;
      }

      if (data.player_preferences && Object.keys(data.player_preferences).length > 0) {
        await api('/api/player-preferences', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data.player_preferences)
        });
        restoredPrefs = true;
      }

      notify('Bundle decrypted and settings restored successfully! 🚀');
      if (outputPre) {
        outputPre.textContent = `✓ Successfully restored bundle from ${data.exported_at || bundle.created_at || 'archive'} (env: ${restoredEnv}, prefs: ${restoredPrefs}).`;
      }
      setTimeout(() => {
        loadSettings();
      }, 500);
    } catch (err) {
      notify(`Decryption failed: Check passphrase. (${err.message})`, true);
      if (outputPre) outputPre.textContent = `Decryption failed: ${err.message}. Ensure passphrase matches the one used during export.`;
    } finally {
      fileInput.value = '';
    }
  });
}

// Per-browser theme picker: preference lives in localStorage, resolved
// onto <html data-theme>. The head theme.js script does the same thing
// before first paint; this wires the select and live system changes.
function initThemePicker() {
  const valid = ['dark', 'light', 'ocean', 'ember'];
  const readPref = () => {
    try {
      const stored = localStorage.getItem('aio-theme');
      return valid.includes(stored) ? stored : 'dark';
    } catch (_) { return 'dark'; }
  };
  const apply = pref => {
    document.documentElement.dataset.theme = pref;
    document.documentElement.dataset.themePref = pref;
  };
  let pref = readPref();
  apply(pref);
  const select = document.getElementById('theme-select');
  if (select) {
    select.value = pref;
    select.addEventListener('change', () => {
      pref = valid.includes(select.value) ? select.value : 'dark';
      try { localStorage.setItem('aio-theme', pref); } catch (_) {}
      apply(pref);
    });
  }
}
try { initThemePicker(); } catch (_) {}

function initShortcutsAndHUD() {
  const shortcutsBtn = document.getElementById('btn-shortcuts-help');
  const shortcutsModal = document.getElementById('shortcuts-modal');
  const closeShortcutsBtn = document.getElementById('close-shortcuts-modal');
  let activeElementBeforeShortcutsModal = null;
  let shortcutsBackdropPointerDown = false;

  const openShortcutsModal = () => {
    if (!shortcutsModal || shortcutsModal.open) return;
    activeElementBeforeShortcutsModal = typeof document !== 'undefined' ? document.activeElement : null;
    if (typeof shortcutsModal.showModal === 'function') {
      shortcutsModal.showModal();
    } else {
      shortcutsModal.setAttribute('open', '');
      closeShortcutsBtn?.focus?.({ preventScroll: true });
    }
  };

  const closeShortcutsModal = () => {
    if (!shortcutsModal) return;
    if (typeof shortcutsModal.close === 'function') {
      if (shortcutsModal.open) shortcutsModal.close();
    } else {
      shortcutsModal.removeAttribute('open');
    }
    if (activeElementBeforeShortcutsModal && activeElementBeforeShortcutsModal.isConnected !== false && typeof activeElementBeforeShortcutsModal.focus === 'function') {
      try { activeElementBeforeShortcutsModal.focus({ preventScroll: true }); } catch (_) {}
    }
    activeElementBeforeShortcutsModal = null;
  };

  if (shortcutsBtn && shortcutsModal) {
    shortcutsBtn.addEventListener('click', openShortcutsModal);
  }
  if (closeShortcutsBtn && shortcutsModal) {
    closeShortcutsBtn.addEventListener('click', closeShortcutsModal);
  }
  if (shortcutsModal) {
    shortcutsModal.addEventListener('cancel', (e) => {
      e.preventDefault();
      closeShortcutsModal();
    });
    shortcutsModal.addEventListener('pointerdown', (e) => {
      const rect = shortcutsModal.getBoundingClientRect?.();
      if (!rect) return;
      shortcutsBackdropPointerDown = e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom;
    });
    shortcutsModal.addEventListener('click', (e) => {
      const rect = shortcutsModal.getBoundingClientRect?.();
      if (!rect) return;
      const outside = e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom;
      if (outside && shortcutsBackdropPointerDown) closeShortcutsModal();
      shortcutsBackdropPointerDown = false;
    });
  }

  const toggleHudBtn = document.getElementById('btn-toggle-stats-hud');
  const closeHudBtn = document.getElementById('btn-close-stats-hud');
  const statsHud = document.getElementById('player-stats-hud');

  // Stats HUD: values are read live from the embedded player's <video>
  // element (same-origin when the frame is loaded via the portal proxy).
  // Nothing is invented — a field with no real source shows "—".
  let hudTimer = null;
  let hudFrameSample = null; // {frames, at} for fps estimation
  let hudManifestCache = {src: '', video: '', audio: ''};

  function hudVideoElement() {
    try {
      const frame = document.getElementById('service-frame-iframe');
      const doc = frame && (frame.contentDocument || frame.contentWindow?.document);
      return (doc && doc.querySelector('video')) || null;
    } catch (_) {
      return null; // cross-origin (direct-port player): DOM is not readable
    }
  }

  function hudSet(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  function hudBufferedAhead(video) {
    try {
      const t = video.currentTime;
      const buf = video.buffered;
      for (let i = 0; i < buf.length; i++) {
        if (t >= buf.start(i) && t <= buf.end(i)) return buf.end(i) - t;
      }
    } catch (_) {}
    return null;
  }

  let hudPaintSeq = 0;
  async function hudManifestCodecs(src) {
    if (!src || src.startsWith('blob:') || !src.includes('.m3u8')) return {video: '', audio: ''};
    if (hudManifestCache.src === src) return hudManifestCache;
    try {
      const res = await fetch(src, {credentials: 'same-origin'});
      if (!res.ok) return {src, video: '', audio: ''};
      const text = await res.text();
      const m = text.match(/CODECS="([^"]+)"/i);
      const parts = m ? m[1].split(',').map((s) => s.trim()) : [];
      const vid = parts.find((p) => /^(avc1|hvc1|hev1|vp09|vp9|av01|mp4v)/i.test(p)) || '';
      const aud = parts.find((p) => /^(mp4a|ac-3|ec-3|opus|aac|eac3)/i.test(p)) || '';
      hudManifestCache = {src, video: vid, audio: aud};
      return hudManifestCache;
    } catch (_) {
      return {src, video: '', audio: ''};
    }
  }

  function paintHud() {
    if (statsHud && statsHud.style.display === 'none') {
      // Hidden behind our back (e.g. viewer closed): stop polling.
      if (hudTimer) { clearInterval(hudTimer); hudTimer = null; }
      return;
    }
    const video = hudVideoElement();
    if (!video) {
      hudFrameSample = null;
      hudSet('hud-stat-resolution', '—');
      hudSet('hud-stat-codec', '—');
      hudSet('hud-stat-audio', '—');
      hudSet('hud-stat-latency', '—');
      hudSet('hud-stat-buffer', '—');
      hudSet('hud-stat-delivery', '—');
      return;
    }
    hudSet('hud-stat-resolution', video.videoWidth && video.videoHeight ? `${video.videoWidth}×${video.videoHeight}` : '—');

    let fpsText = '';
    let droppedText = '—';
    try {
      const q = video.getVideoPlaybackQuality ? video.getVideoPlaybackQuality() : null;
      if (q) {
        droppedText = String(q.droppedVideoFrames ?? 0);
        const now = Date.now();
        if (hudFrameSample && q.totalVideoFrames > hudFrameSample.frames && !video.paused) {
          const dt = (now - hudFrameSample.at) / 1000;
          if (dt >= 0.5) fpsText = ` · ${Math.round((q.totalVideoFrames - hudFrameSample.frames) / dt)} fps`;
        }
        hudFrameSample = {frames: q.totalVideoFrames, at: now};
      }
    } catch (_) {}
    hudSet('hud-stat-latency', droppedText);

    const ahead = hudBufferedAhead(video);
    hudSet('hud-stat-buffer', ahead === null ? '—' : `${ahead.toFixed(1)} s ahead`);

    const src = video.currentSrc || video.src || '';
    hudSet('hud-stat-delivery', src.startsWith('blob:') ? 'MSE / Adaptive' : (src.includes('.m3u8') ? 'HLS adaptive' : (src ? 'Direct file' : '-')));

    const paintSeq = ++hudPaintSeq;
    hudManifestCodecs(src).then(({video: vcodec, audio: acodec}) => {
      if (statsHud.style.display === 'none' || paintSeq !== hudPaintSeq) return;
      hudSet('hud-stat-codec', `${vcodec || '—'}${fpsText}`);
      hudSet('hud-stat-audio', acodec || '—');
    }).catch(() => {});
  }

  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('message', (event) => {
      if (!statsHud || statsHud.style.display === 'none') return;
      const frame = document.getElementById('service-frame-iframe');
      if (!frame || !event || event.source !== frame.contentWindow) return;
      if (!activeFrameOrigin || event.origin !== activeFrameOrigin) return;
      const data = event.data;
      if (!data || typeof data !== 'object' || data.type !== 'aio-hud-stats') return;
      if (!data.active) {
        hudSet('hud-stat-resolution', '—');
        hudSet('hud-stat-codec', '—');
        hudSet('hud-stat-audio', '—');
        hudSet('hud-stat-latency', '—');
        hudSet('hud-stat-buffer', '—');
        hudSet('hud-stat-delivery', '—');
        return;
      }
      const w = Number(data.width || 0), h = Number(data.height || 0);
      hudSet('hud-stat-resolution', (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) ? `${Math.round(w)}×${Math.round(h)}` : '—');
      const fps = typeof data.fps === 'string' && /^[0-9]+ fps$/.test(data.fps) ? ` · ${data.fps}` : '';
      hudSet('hud-stat-codec', `—${fps}`);
      hudSet('hud-stat-latency', Number.isFinite(Number(data.dropped)) ? String(Math.max(0, Math.round(Number(data.dropped)))) : '—');
      const buf = data.bufferAhead === null ? null : Number(data.bufferAhead);
      hudSet('hud-stat-buffer', (buf !== null && Number.isFinite(buf) && buf >= 0) ? `${buf.toFixed(1)} s ahead` : '—');
      const allowedDelivery = new Set(['MSE / Adaptive', 'HLS adaptive', 'Direct file']);
      hudSet('hud-stat-delivery', allowedDelivery.has(data.delivery) ? data.delivery : '—');
    });
  }

  function setHudVisible(visible) {
    if (!statsHud) return;
    statsHud.style.display = visible ? 'block' : 'none';
    toggleHudBtn?.setAttribute?.('aria-expanded', visible ? 'true' : 'false');
    if (visible) {
      paintHud();
      if (!hudTimer && typeof setInterval === 'function') hudTimer = setInterval(paintHud, 1000);
    } else if (hudTimer) {
      clearInterval(hudTimer);
      hudTimer = null;
    }
  }

  function toggleHud() {
    if (!statsHud) return;
    const isHidden = statsHud.style.display === 'none' || !statsHud.style.display;
    setHudVisible(isHidden);
  }

  if (toggleHudBtn) toggleHudBtn.addEventListener('click', toggleHud);
  if (closeHudBtn && statsHud) {
    closeHudBtn.addEventListener('click', () => setHudVisible(false));
  }

  const launchEmbeddedBtn = document.getElementById('btn-launch-embedded-player');
  if (launchEmbeddedBtn) {
    launchEmbeddedBtn.addEventListener('click', (e) => {
      e.preventDefault();
      const aioPort = (cachedEnv && cachedEnv.ports && cachedEnv.ports.aiostreams) || (cachedEnv && cachedEnv.PORT_AIOSTREAMS) || 3001;
      const rawPlayerUrl = cachedManifestInfo?.jellyfinWebPlayer || `${location.protocol}//${location.hostname}:${aioPort}/jellyfin/web/`;
      const playerUrl = safeHttpUrl(rawPlayerUrl, false);
      if (playerUrl) window.open(playerUrl, '_blank', 'noopener,noreferrer');
    });
  }

  const navMap = {
    '1': '#startup-readiness',
    '2': '#step-streaming-providers',
    '3': '#step-addon-catalogs',
    '4': '#anime-section-card',
    '5': '#step-admin-network',
    '6': '#integrations',
    '7': '#player-users',
    '8': '#maintenance'
  };

  function jumpToShortcut(hash, behavior) {
    const target = document.querySelector(hash);
    if (!target) return;
    window.portalNavigation?.showTarget(target, true);
    target.scrollIntoView({ behavior });
    if (window.location?.hash !== hash) history.pushState(null, '', hash);
  }

  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && (e.key === 'Enter' || e.key.toLowerCase() === 's')) {
        const setupForm = document.getElementById('setup-form');
        const setupBtn = document.getElementById('setup-button');
        if (setupForm && setupBtn && !setupBtn.disabled) {
          e.preventDefault();
          setupBtn.click();
        }
        return;
      }

      if (e.key === 'Escape') {
        const frameDialog = document.getElementById('service-frame-modal');
        if (frameDialog && frameDialog.open) {
          e.preventDefault();
          closeServiceViewer();
          return;
        }
        const logDialog = document.getElementById('service-log-dialog');
        if (logDialog && logDialog.open) {
          e.preventDefault();
          closeLogDialog();
          return;
        }
        const lumiereDialog = document.getElementById('lumiere-stats-dialog');
        if (lumiereDialog && lumiereDialog.open) {
          e.preventDefault();
          closeLumiereStatsDialog();
          return;
        }
        if (shortcutsModal && shortcutsModal.open) {
          e.preventDefault();
          closeShortcutsModal();
          return;
        }
        if (statsHud && statsHud.style.display !== 'none') {
          e.preventDefault();
          setHudVisible(false);
          return;
        }
        return;
      }

      const tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : '';
      const isInput = tag === 'input' || tag === 'textarea' || tag === 'select' || (e.target && e.target.isContentEditable);
      if (isInput) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      const scrollBehavior = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ? 'auto' : 'smooth';

      if (e.key === '?' || (e.shiftKey && e.key === '/')) {
        e.preventDefault();
        if (shortcutsModal) {
          if (shortcutsModal.open) closeShortcutsModal();
          else openShortcutsModal();
        }
      } else if (e.key === 'f' || e.key === 'F') {
        const frameDialog = document.getElementById('service-frame-modal');
        if (frameDialog && frameDialog.open) {
          e.preventDefault();
          if (!document.fullscreenElement) {
            frameDialog.requestFullscreen?.().catch(() => {});
          } else {
            document.exitFullscreen?.().catch(() => {});
          }
        }
      } else if (e.key === 'g' || e.key === 'G') {
        e.preventDefault();
        toggleHud();
      } else if (e.key === 'r' || e.key === 'R') {
        e.preventDefault();
        notify('Refreshing stack health ↻');
        refreshHealthTelemetry();
      } else if (e.key === 'p' || e.key === 'P') {
        e.preventDefault();
        const testBtn = document.getElementById('btn-test-playback');
        const openPlayerBtn = document.getElementById('aiostreams-player-action');
        if (testBtn && !testBtn.disabled) {
          testBtn.click();
          jumpToShortcut('#playback-test-card', scrollBehavior);
        } else if (openPlayerBtn && openPlayerBtn.style.display !== 'none') {
          openPlayerBtn.click();
        }
      } else if (e.key === 'e' || e.key === 'E') {
        e.preventDefault();
        jumpToShortcut('#card-encrypted-bundle', scrollBehavior);
        document.getElementById('bundle-passphrase')?.focus({ preventScroll: true });
      } else if (navMap[e.key]) {
        e.preventDefault();
        jumpToShortcut(navMap[e.key], scrollBehavior);
      }
    });
  }
}

function initOpsStatusline() {
  const pageEl = document.getElementById('ops-statusline-page');
  const clockEl = document.getElementById('ops-statusline-clock');
  const upEl = document.getElementById('ops-statusline-up');
  if (!pageEl && !clockEl && !upEl) return;
  const shortNames = [['Home', 'home'], ['Streaming', 'streaming'], ['Catalog', 'catalog'], ['Extras', 'extras'], ['Access', 'access'], ['Services', 'services'], ['People', 'people'], ['Tools', 'tools']];
  const updatePage = () => {
    if (!pageEl) return;
    const active = document.querySelector('.topbar-nav-link[aria-current="page"]');
    const label = active ? active.textContent.trim() : 'home';
    const activeIdx = shortNames.findIndex(([prefix]) => label.startsWith(prefix));
    pageEl.textContent = shortNames.map(([, name], i) => `${i + 1}:${name}${i === activeIdx ? '*' : ''}`).join('  ');
  };
  const tick = () => {
    if (clockEl) clockEl.textContent = new Date().toISOString().slice(11, 19) + 'Z';
    if (upEl) {
      const pill = document.getElementById('services-online-pill');
      const match = pill ? pill.textContent.trim().match(/(\d+)\s*\/\s*(\d+)/) : null;
      upEl.textContent = match ? `${match[1]}/${match[2]} up` : '— up';
    }
  };
  document.addEventListener('portal:navigation', updatePage);
  updatePage();
  tick();
  setInterval(tick, 1000);
}

async function refreshYomiTelemetry() {
  const pill = document.getElementById('yomi-telemetry-pill');
  const summary = document.getElementById('yomi-telemetry-summary');
  if (!pill && !summary) return;
  try {
    const res = await api('/api/yomi/stats');
    if (res && res.success) {
      if (pill) {
        pill.textContent = `v${res.version || '1.1'} · ${res.crosswalkEntries || 0} IDs`;
        pill.dataset.state = 'on';
      }
      if (summary) {
        const provs = res.providers ? Object.entries(res.providers).filter(([, v]) => v).map(([k]) => k).join(', ') : 'none';
        summary.textContent = `Cache: ${res.cache?.entries ?? 0} entries · AniBridge: ${res.anibridgeLoaded ? 'loaded' : 'off'} · Providers: ${provs || 'none'}`;
      }
    }
  } catch (_) {
    if (pill) { pill.textContent = 'Offline'; pill.dataset.state = 'off'; }
  }
}

runOperations();
initApplicationUpdates();
initHealthTelemetry();
startHealthStream();
refreshYomiTelemetry();
initPlayerPreferences();
initEncryptedBundle();
initShortcutsAndHUD();
initOpsStatusline();
Promise.allSettled([loadSettings(),loadManifest().finally(refreshServices),pollSetup()]).then(results=>{
  const failed = results.find(result=>result.status==='rejected');
  if (failed) setProgress('Could not load this instance',failed.reason.message);
});

renderPlaybackReadiness();
pollPlaybackReadiness();

function getStackTuningPayload() {
  return collectEnvFieldDefs(STACK_TUNING_FIELD_DEFS);
}

function hasUnsavedStackTuning() {
  const env = typeof cachedEnv !== 'undefined' && cachedEnv ? cachedEnv : {};
  return areEnvFieldDefsDirty(STACK_TUNING_FIELD_DEFS, env);
}

async function saveMemLimits() {
  const btn = document.getElementById('save-mem-limits');
  const statusEl = document.getElementById('mem-limits-status');
  const memPayload = getMemLimitsPayload();
  for (const [key, val] of Object.entries(memPayload)) {
    if (!isValidMemLimit(val)) {
      const msg = `Invalid memory limit for ${key}: ${val}`;
      if (statusEl) statusEl.textContent = msg;
      notify(msg, true);
      return false;
    }
  }
  setBusy(btn, true, 'Saving…');
  setPill('resources-status-pill', 'Saving…', 'busy');
  try {
    const res = await api('/api/save-env', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(memPayload),
    });
    if (res?.success === false) throw new Error(res.error || res.message || 'Could not save memory limits.');
    if (typeof cachedEnv !== 'undefined' && cachedEnv) {
      Object.assign(cachedEnv, memPayload);
    }
    setPill('resources-status-pill', 'Limits saved', 'ok');
    if (statusEl) statusEl.textContent = 'Saved to .env — restart services to apply new container limits.';
    notify('Per-service memory limits saved. Restart services to apply.', false);
    return true;
  } catch (err) {
    setPill('resources-status-pill', 'Save failed', 'error');
    if (statusEl) statusEl.textContent = err.message || 'Could not save memory limits.';
    notify(err.message || 'Could not save memory limits.', true);
    return false;
  } finally {
    setBusy(btn, false);
  }
}

for (const presetBtn of (document.querySelectorAll ? document.querySelectorAll('.mem-preset-btn[data-mem-preset]') : [])) {
  presetBtn.addEventListener('click', () => {
    applyMemLimitPreset(presetBtn.dataset?.memPreset);
  });
}
document.getElementById('save-mem-limits')?.addEventListener('click', () => {
  saveMemLimits();
});

document.getElementById('btn-restart-service')?.addEventListener('click', async () => {
  const btn = document.getElementById('btn-restart-service');
  const saveRestartBtn = document.getElementById('btn-save-and-restart-service');
  const select = document.getElementById('restart-service-select');
  const statusEl = document.getElementById('restart-service-status');
  const service = select ? select.value : '';
  const unsavedTuning = hasUnsavedStackTuning();
  if (btn) btn.disabled = true;
  if (saveRestartBtn) saveRestartBtn.disabled = true;
  if (statusEl) {
    if (statusEl.dataset) delete statusEl.dataset.state;
    statusEl.textContent = service ? `Restarting ${service}…` : 'Restarting stack…';
  }
  try {
    const res = await api('/api/restart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(service ? { service } : {}),
    });
    if (res?.success === false) throw new Error(res.error || res.message || 'Restart failed.');
    const baseMsg = res.message || (service ? `Restart initiated for ${service}.` : 'Stack restart initiated.');
    const hintSuffix = unsavedTuning ? ' Note: unsaved tuning edits above were not written to .env — use Save & Restart Service to apply them.' : '';
    if (statusEl) {
      statusEl.textContent = baseMsg + hintSuffix;
      if (statusEl.dataset) statusEl.dataset.state = unsavedTuning ? 'warn' : 'ok';
    }
    notify(baseMsg, false);
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = err.message || 'Restart failed.';
      if (statusEl.dataset) statusEl.dataset.state = 'error';
    }
    notify(err.message || 'Restart failed.', true);
  } finally {
    if (btn) btn.disabled = false;
    if (saveRestartBtn) saveRestartBtn.disabled = false;
  }
});

document.getElementById('btn-save-and-restart-service')?.addEventListener('click', async () => {
  const btn = document.getElementById('btn-save-and-restart-service');
  const restartBtn = document.getElementById('btn-restart-service');
  const select = document.getElementById('restart-service-select');
  const statusEl = document.getElementById('restart-service-status');
  const service = select ? select.value : '';
  const tuningPayload = getStackTuningPayload();
  if (btn) btn.disabled = true;
  if (restartBtn) restartBtn.disabled = true;
  if (statusEl) {
    if (statusEl.dataset) delete statusEl.dataset.state;
    statusEl.textContent = service
      ? `Saving tuning to .env and queuing configuration for ${service}…`
      : 'Saving tuning to .env and queuing stack configuration…';
  }
  try {
    const saved = await api('/api/save-env', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tuningPayload),
    });
    if (saved?.success === false) throw new Error(saved.error || saved.message || 'Could not save tuning.');
    if (typeof cachedEnv !== 'undefined' && cachedEnv) {
      Object.assign(cachedEnv, tuningPayload);
    }
    const res = await api('/api/restart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(service ? { service, apply: true } : { apply: true }),
    });
    if (res?.success === false) throw new Error(res.error || res.message || 'Could not queue configuration.');
    const targetLabel = service || 'stack services';
    const msg = res.message || `Saved tuning to .env and queued configuration for ${targetLabel}.`;
    if (statusEl) {
      statusEl.textContent = `${msg} Check setup progress and service readiness before using the stack.`;
      if (statusEl.dataset) statusEl.dataset.state = 'ok';
    }
    notify(`Saved tuning and queued configuration for ${targetLabel}.`, false);
    if (typeof pollSetup === 'function') {
      lastJobStatus = 'running';
      pollSetup();
    }
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = err.message || 'Save & restart failed.';
      if (statusEl.dataset) statusEl.dataset.state = 'error';
    }
    notify(err.message || 'Save & restart failed.', true);
  } finally {
    if (btn) btn.disabled = false;
    if (restartBtn) restartBtn.disabled = false;
  }
});

document.getElementById('btn-test-zilean-search')?.addEventListener('click', async (e) => {
  const btn = e?.currentTarget || document.getElementById('btn-test-zilean-search');
  const statusEl = document.getElementById('zilean-test-status');
  const orig = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Testing Zilean…';
  }
  if (statusEl) {
    if (statusEl.dataset) delete statusEl.dataset.state;
    statusEl.textContent = 'Querying Zilean DMM search endpoint…';
  }
  try {
    const res = await api('/api/zilean-stats');
    const stats = res && res.stats ? res.stats : (res || {});
    const healthy = Boolean(stats.healthy);
    const latency = stats.latency_ms !== undefined && stats.latency_ms !== null ? ` (${stats.latency_ms}ms)` : '';
    const detail = healthy
      ? `✓ Zilean search online${latency} — ${stats.engine || 'DMM Hash Search'}`
      : `✗ Zilean search unavailable${stats.error ? `: ${stats.error}` : ''}`;
    if (statusEl) {
      statusEl.textContent = detail;
      if (statusEl.dataset) statusEl.dataset.state = healthy ? 'ok' : 'error';
    }
    notify(detail, !healthy);
  } catch (err) {
    const msg = `✗ Zilean search check failed: ${err.message}`;
    if (statusEl) {
      statusEl.textContent = msg;
      if (statusEl.dataset) statusEl.dataset.state = 'error';
    }
    notify(msg, true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = orig || 'Test Zilean Search ⚡';
    }
  }
});

document.getElementById('btn-zilean-logs')?.addEventListener('click', () => {
  if (typeof showContainerLogs === 'function') showContainerLogs('zilean');
});

document.getElementById('enable-anime-support')?.addEventListener('change', event => {
  applyAnimeExperienceToggle(Boolean(event.currentTarget?.checked));
});
for (const animeDepId of ['aio-anime-replicas', 'enable-anime-sources', 'aiometadata-template']) {
  document.getElementById(animeDepId)?.addEventListener('change', () => {
    syncAnimeControlsState();
  });
}

for (const backupBtn of (document.querySelectorAll ? document.querySelectorAll('[data-download-backup="true"]') : [])) {
  backupBtn.addEventListener('click', async event => {
    const btn = event.currentTarget;
    if (btn) btn.disabled = true;
    try {
      const response = await fetch('/api/backup', { method: 'POST', credentials: 'same-origin' });
      if (!response.ok) {
        let errMsg = `Backup failed (HTTP ${response.status})`;
        try {
          const payload = await response.json();
          if (payload?.error) errMsg = payload.error;
        } catch (_) {}
        throw new Error(errMsg);
      }
      const blob = await response.blob();
      const disposition = response.headers?.get?.('Content-Disposition') || '';
      const nameMatch = disposition.match(/filename="?([^";]+)"?/i);
      const filename = nameMatch ? nameMatch[1] : `aio-backup-${Date.now()}.tar.gz`;
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = filename;
      document.body?.appendChild?.(link);
      link.click?.();
      link.remove?.();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      notify('Backup archive created and download started.', false);
    } catch (err) {
      notify(err.message || 'Backup creation failed.', true);
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}
