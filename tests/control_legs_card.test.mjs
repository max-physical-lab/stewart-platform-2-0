// The crank-level rig's Legs card (web/control/panels/legs.js) shows through its window's show(), never by setting hidden itself: the
// library (library.js) decides with the × and Components. It set root.hidden on every frame, so its × did nothing (user 11-30).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { legsPanel } = await import('../web/control/panels/legs.js');

test('the card asks to show once when frames carry legs and once when they stop; it never touches hidden', () => {
  const calls = [], root = { hidden: 'untouched' };
  const panel = legsPanel({ add: () => ({ root, show: (v) => calls.push(v) }) }, () => {});
  const legs = { state: 'off', theta: [0, 0, 0, 0, 0, 0], cmd: [0, 0, 0, 0, 0, 0] };
  panel.frame(legs); panel.frame(legs); panel.frame(undefined); panel.frame(undefined);
  assert.deepEqual(calls, [false, true, false]);
  assert.equal(root.hidden, 'untouched');
});

// the command row wraps (panes.css), so a narrow card keeps its buttons whole
test('the legs bench command row wraps: flex, wrap', async () => {
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(new URL('../web/look/panes.css', import.meta.url), 'utf8');
  assert.match(css, /\.legs-controls\s*\{[^}]*display:\s*flex;[^}]*flex-wrap:\s*wrap;/);
});
