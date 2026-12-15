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

test('topbar picker offers system, dark, light, ocean and ember', () => {
  assert.match(html, /id="theme-select"/);
  for (const value of ['system', 'dark', 'light', 'ocean', 'ember']) {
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

test('app.js wires the picker to localStorage and live system changes', () => {
  assert.match(js, /function initThemePicker\(\)/);
  assert.match(js, /localStorage\.setItem\('aio-theme'/);
  assert.match(js, /prefers-color-scheme: light/);
});
