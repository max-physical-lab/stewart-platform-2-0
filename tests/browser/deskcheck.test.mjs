// The smoke's desk check, pinned on fixtures (the DOM reading is smoke.mjs's, run on felix: npm run test:smoke).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { classifyDesk, summarize } from './deskcheck.mjs';

const row = (name, o = {}) => ({ name, pressed: true, na: false, wait: '', hidden: false, ...o });
const win = (id, title, o = {}) => ({ id, title, present: true, shown: true, ...o });

test('a shown window needs no reason', () => {
  const { table, problems } = classifyDesk([win('power', 'Power')], [row('Power')], ['power']);
  assert.deepEqual(problems, []);
  assert.equal(table[0].reason, 'shown');
});

test('a hidden window whose panel waits names what it waits for', () => {
  const desk = [win('collision', 'Collision', { shown: false })];
  const rows = [row('Collision', { na: true, wait: 'Streaming or Move mode' })];
  const { table, problems } = classifyDesk(desk, rows, ['collision']);
  assert.deepEqual(problems, []);
  assert.equal(table[0].reason, 'waits: Streaming or Move mode');
});

test('a window taken off the desk is hidden for that reason', () => {
  const desk = [win('camera', 'Camera', { shown: false })];
  const { table, problems } = classifyDesk(desk, [row('Camera', { pressed: false })], []);
  assert.deepEqual(problems, []);
  assert.match(table[0].reason, /off the desk/);
});

test('a window the rig does not offer has no menu row and says so', () => {
  const desk = [win('pitcher', 'Pitcher', { shown: false })];
  const { table, problems } = classifyDesk(desk, [row('Pitcher', { hidden: true })], []);
  assert.deepEqual(problems, []);
  assert.match(table[0].reason, /not offered/);
});

test('a hidden window with no reason is a problem (on the desk, wanted, not shown)', () => {
  const desk = [win('legs', 'Legs', { shown: false })];
  const { problems, table } = classifyDesk(desk, [row('Legs')], []);
  assert.equal(problems.length, 1);
  assert.match(problems[0], /hidden with no reason/);
  assert.equal(table[0].reason, 'HIDDEN WITHOUT REASON');
});

test('a default window the panel wants must be shown', () => {
  const desk = [win('target', 'Target', { shown: false })];
  const { problems } = classifyDesk(desk, [row('Target', { pressed: false })], ['target']);
  assert.ok(problems.some((p) => /default window its panel wants is not shown/.test(p)));
});

test('a missing window is a problem', () => {
  const { problems } = classifyDesk([win('ball', 'Ball', { present: false, shown: false })], [], []);
  assert.deepEqual(problems, ['ball: not on the page']);
});

test('summary lists every window with its reason', () => {
  const { table } = classifyDesk([win('power', 'Power'), win('camera', 'Camera', { shown: false })],
    [row('Power'), row('Camera', { pressed: false })], []);
  assert.equal(summarize(table), 'power shown; camera hidden (off the desk (taken off in the menu))');
});
