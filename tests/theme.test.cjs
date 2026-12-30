const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(root, 'assets', 'app.css'), 'utf8');
const js = fs.readFileSync(path.join(root, 'assets', 'app.js'), 'utf8');

test('head theme.js resolves the stored theme before the stylesheet', () => {
  const themeJs = fs.readFileSync(path.join(root, 'assets', 'theme.js'), 'utf8');
  const scriptAt = html.indexOf('/assets/theme.js');
  const cssAt = html.indexOf('/assets/app.css');
  assert.ok(scriptAt > -1, 'head loads theme.js');
  assert.ok(cssAt > -1 && scriptAt < cssAt, 'theme.js runs before app.css');
  assert.ok(!html.includes("localStorage.getItem('aio-theme')"), 'no inline theme script remains');
  assert.match(themeJs, /localStorage\.getItem\('aio-theme'\)/);
  assert.match(themeJs, /document\.documentElement\.dataset\.theme/);
});

test('topbar picker offers dark, light, ocean and ember', () => {
  assert.match(html, /id="theme-select"/);
  assert.doesNotMatch(html, /<option[^>]+value="system"/);
  for (const value of ['dark', 'light', 'ocean', 'ember']) {
    assert.match(html, new RegExp(`value="${value}"`), `option ${value}`);
  }
});

test('css defines light, ocean and ember token overrides', () => {
  assert.match(css, /:root\[data-theme="light"\]/);
  assert.match(css, /color-scheme: light/);
  assert.match(css, /:root\[data-theme="ocean"\]/);
  assert.match(css, /:root\[data-theme="ember"\]/);
  assert.match(css, /\.theme-select/);
});

test('app.js wires the picker to localStorage', () => {
  assert.match(js, /function initThemePicker\(\)/);
  assert.match(js, /localStorage\.setItem\('aio-theme'/);
});

test('text and status colors stay readable on each theme surface', () => {
  function luminance(hex) {
    const linear = hex.match(/[\da-f]{2}/gi).map(pair => {
      const value = parseInt(pair, 16) / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
  }
  const palettes = {};
  for (const [, theme = 'dark', declarations] of css.matchAll(/:root(?:\[data-theme="(\w+)"\])?\s*\{([^}]+)\}/g)) {
    const colors = palettes[theme] ??= {};
    for (const [, key, hex] of declarations.matchAll(/--([\w-]+):\s*(#[\da-f]{6});/gi)) {
      colors[key] = luminance(hex);
    }
  }
  for (const theme of ['dark', 'light', 'ocean', 'ember']) {
    const values = { ...palettes.dark, ...palettes[theme] };
    function check(text, surface) {
      const a = values[text], b = values[surface];
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      assert.ok(ratio >= 4.5, `${theme} ${text} on ${surface} has contrast ${ratio.toFixed(2)}`);
    }
    for (const surface of ['bg', 'panel', 'panel-sunken', 'panel-elevated']) {
      for (const text of ['text-main', 'text-sub', 'text-muted', 'text-faint', 'accent-cyan', 'accent-gold', 'green', 'red', 'violet']) {
        check(text, surface);
      }
    }
    check('color-text-on-accent', 'accent-cyan');
    check('color-text-on-accent', 'green');
  }
});

test('dynamic status labels inherit the active palette when switching themes', () => {
  assert.doesNotMatch(js, /(?:style\.color\s*=|color:|setStep\()[^;\n]*#[a-f\d]{6}\b/i);
});
