const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('assets/app.js', 'utf8');
// Shared UI helpers (setPill / setBusy / withBusy / setTestStep*) that
// extracted functions such as runPlaybackTest and runOperations depend on.
const sharedHelpers = source.slice(source.indexOf('function setPill('), source.indexOf('let usenetPasswordSaved'));

function renderEnv(savedKeys) {
  const targets = new Map();
  const makeNode = (tag) => ({
    tagName: tag,
    children: [],
    style: {},
    dataset: {},
    handlers: {},
    setAttribute(name, value) { this[name] = value; },
    addEventListener(type, handler) { this.handlers[type] = handler; },
    append(...kids) {
      for (const kid of kids) {
        if (kid && typeof kid === 'object') this.children.push(kid);
      }
    }
  });
  const context = vm.createContext({
    document: {
      getElementById(id) {
        if (!targets.has(id)) targets.set(id, makeNode('div'));
        return targets.get(id);
      },
      createElement: (tag) => makeNode(tag),
      createTextNode: (text) => ({ text })
    },
    savedKeys: savedKeys || new Set(),
    api: async () => ({}),
    notify: () => {},
    setFormDirty: () => {}
  });
  const validation = source.slice(source.indexOf('const SUPPORTED_VALIDATION_PROVIDERS ='), source.indexOf('function renderFields('));
  const renderFn = source.slice(source.indexOf('function renderFields('), source.indexOf("renderFields('provider-fields'"));
  vm.runInContext(sharedHelpers + '\n' + validation + '\n' + renderFn, context);
  const labelsOf = (id) => targets.get(id).children.filter((n) => n.tagName === 'label');
  const toggleOf = (id) => targets.get(id).children.find((n) => n.id === `${id}-show-all`);
  const pickerOf = (id) => targets.get(id).children.find((n) => n.tagName === 'select');
  return { context, targets, labelsOf, toggleOf, pickerOf };
}

const fourKeys = [
  ['KEY_ONE', 'Key One', '1'],
  ['KEY_TWO', 'Key Two', '2'],
  ['KEY_THREE', 'Key Three', '3'],
  ['KEY_FOUR', 'Key Four', '4']
];

test('small groups get no show-all toggle and all fields stay visible', () => {
  const env = renderEnv();
  env.context.renderFields('test-fields', fourKeys.slice(0, 2));
  assert.equal(env.toggleOf('test-fields'), undefined);
  assert.equal(env.pickerOf('test-fields'), undefined);
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, false]);
});

test('large groups hide all but the first field and offer a show-all toggle', () => {
  const env = renderEnv();
  env.context.renderFields('test-fields', fourKeys);
  const toggle = env.toggleOf('test-fields');
  assert.ok(toggle, 'expected a show-all toggle button');
  assert.equal(toggle.textContent, 'Show all keys');
  assert.equal(toggle['aria-expanded'], 'false');
  assert.ok(env.pickerOf('test-fields'), 'the service picker stays');
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, true, true, true]);
  assert.deepEqual(
    env.labelsOf('test-fields').map((l) => l.children[1].id),
    ['KEY_ONE', 'KEY_TWO', 'KEY_THREE', 'KEY_FOUR']
  );
});

test('toggling reveals every key in the group, toggling back hides them again', () => {
  const env = renderEnv();
  env.context.renderFields('test-fields', fourKeys);
  const toggle = env.toggleOf('test-fields');
  toggle.handlers.click();
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, false, false, false]);
  assert.equal(toggle.textContent, 'Hide extra keys');
  assert.equal(toggle['aria-expanded'], 'true');
  toggle.handlers.click();
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, true, true, true]);
  assert.equal(toggle.textContent, 'Show all keys');
  assert.equal(toggle['aria-expanded'], 'false');
});

test('toggling one group leaves the other group collapsed', () => {
  const env = renderEnv();
  env.context.renderFields('group-a', fourKeys);
  env.context.renderFields('group-b', fourKeys);
  env.toggleOf('group-a').handlers.click();
  assert.deepEqual(env.labelsOf('group-a').map((l) => l.hidden), [false, false, false, false]);
  assert.deepEqual(env.labelsOf('group-b').map((l) => l.hidden), [false, true, true, true]);
  assert.equal(env.toggleOf('group-b').textContent, 'Show all keys');
});

test('saved keys stay visible when the group is collapsed again', () => {
  const env = renderEnv(new Set(['KEY_THREE']));
  env.context.renderFields('test-fields', fourKeys);
  const toggle = env.toggleOf('test-fields');
  toggle.handlers.click();
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, false, false, false]);
  toggle.handlers.click();
  assert.deepEqual(env.labelsOf('test-fields').map((l) => l.hidden), [false, true, false, true]);
});
