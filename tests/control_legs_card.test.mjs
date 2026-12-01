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

// the legs bench's to box is a bare number box with snap off: a typed 40.3 stays 40.3 and the arrive run sends it as typed (not 40.5,
// the 0.5 grid the box's step would give)
test('the legs bench: a typed to of 40.3 is kept and sent as 40.3 (snap off), not moved to the 0.5 grid', async () => {
  const { install: installDom } = await import('./fake_dom.mjs');
  installDom();
  const sent = [];
  let spec = null;
  legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, (m) => sent.push(m));
  const all = [spec.body[0], ...spec.body[0].all()];
  const to = all.find((n) => n.attrs?.['aria-label'] === 'to');
  const arrive = all.find((n) => n.tagName === 'BUTTON' && n.textContent === 'arrive');
  to.value = '40.3';
  to.dispatch('change');
  arrive.dispatch('click');
  assert.equal(sent.at(-1).to, 40.3);
});

// a degenerate or inverted move limit from the host (hello.moveLimits) is not used: hello does not throw, the boxes keep the bounds they
// had, and the card's status line says what was wrong
test('the legs bench: a degenerate or inverted hello limit does not throw; the bounds stay and the status line says why', async () => {
  const { install: installDom } = await import('./fake_dom.mjs');
  installDom();
  let spec = null;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  const all = [spec.body[0], ...spec.body[0].all()];
  const to = all.find((n) => n.attrs?.['aria-label'] === 'to');
  const peak = all.find((n) => n.attrs?.['aria-label'] === 'peak');
  const say = all.find((n) => n.className === 'line');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  const before = [to.attrs.min, to.attrs.max, peak.attrs.max];
  assert.deepEqual(before, ['-60', '60', '20']);
  assert.doesNotThrow(() => panel.hello({ moveLimits: { thetaDeg: [60, -60], peakMaxDegS: 20 } }), 'inverted theta');
  assert.match(say.textContent, /thetaDeg/);
  assert.deepEqual([to.attrs.min, to.attrs.max, peak.attrs.max], before, 'inverted: the bounds stay');
  assert.doesNotThrow(() => panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 0.05 } }), 'peakMax below its floor');
  assert.match(say.textContent, /peakMaxDegS/);
  assert.deepEqual([to.attrs.min, to.attrs.max, peak.attrs.max], before, 'peak: the bounds stay');
});
