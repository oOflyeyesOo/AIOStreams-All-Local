const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

const css = fs.readFileSync('assets/app.css', 'utf8');

// --border-subtle was used in four rules but never defined in :root. Three
// of them (.anime-section-card, .anime-master-bar, .anime-feature-tile) use
// the bare var() with no fallback, so an undefined variable drops the whole
// border declaration and they render borderless. The fourth
// (.lumiere-progress-card) has a fallback, so it renders a border. The
// exactly-preserving fix defines the variable as transparent (the anime
// rules stay borderless) and keeps the LumiereDB border as a literal.
// Defining it as var(--panel-border) instead would ADD visible borders to
// the anime elements — a look decision, not a cleanup one.

function ruleBody(selector) {
  const start = css.indexOf(selector + ' {');
  assert.notEqual(start, -1, `missing rule ${selector}`);
  return css.slice(start, css.indexOf('}', start) + 1);
}

test('--border-subtle is defined as transparent in :root', () => {
  const rootStart = css.indexOf(':root {');
  assert.notEqual(rootStart, -1, 'missing :root block');
  const root = css.slice(rootStart, css.indexOf('}', rootStart));
  assert.match(root, /--border-subtle:\s*transparent\s*;/, ':root must define --border-subtle: transparent');
  assert.doesNotMatch(root, /--border-subtle:\s*var\(--panel-border\)/,
    'must not be var(--panel-border): that would add visible borders to the anime elements');
});

test('.lumiere-progress-card keeps its literal border', () => {
  const rule = ruleBody('.lumiere-progress-card');
  assert.match(rule, /border:\s*1px solid rgba\(255,\s*255,\s*255,\s*0\.08\);/,
    'the LumiereDB card must keep the border it rendered via its fallback');
  assert.doesNotMatch(rule, /var\(--border-subtle/, 'the LumiereDB card must not use the (transparent) variable');
});

test('the anime rules still use the bare var() with no fallback', () => {
  for (const selector of ['.anime-section-card', '.anime-master-bar', '.anime-feature-tile']) {
    assert.ok(css.includes(selector + ' {'), `missing rule ${selector}`);
    assert.match(ruleBody(selector), /border:\s*1px solid var\(--border-subtle\);/,
      `${selector} must keep the bare var() so it stays borderless, as today`);
  }
  // Exactly three var(--border-subtle) uses may remain: the anime rules.
  // Any other use (or a re-introduced one in the LumiereDB card) fails here.
  const uses = css.match(/var\(--border-subtle/g) || [];
  assert.equal(uses.length, 3, 'exactly three var(--border-subtle) uses should remain');
});
