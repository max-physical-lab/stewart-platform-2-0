// The crank-level rig's Legs card (web/control/panels/legs.js) shows through its window's show(), never by setting hidden itself: the
// library (library.js) decides with the × and Components. It set root.hidden on every frame, so its × did nothing (user 11-30).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { install } from './dom.mjs';

install();
const { legsPanel } = await import('../web/control/panels/legs.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'))); // the move row (hello.verbs)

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
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  const sent = [];
  let spec = null;
  legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, (m) => sent.push(m));
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const to = all.find((n) => n.getAttribute?.('aria-label') === 'to');
  const arrive = all.find((n) => n.tagName === 'BUTTON' && n.textContent === 'arrive');
  to.value = '40.3';
  to.dispatchEvent(new Event('change'));
  arrive.dispatchEvent(new Event('click'));
  assert.equal(sent.at(-1).to, 40.3);
});

// a degenerate or inverted move limit from the host (hello.moveLimits) is not used: hello does not throw, the boxes keep the bounds they
// had, and the card's status line says what was wrong
test('the legs bench: a degenerate or inverted hello limit does not throw; the bounds stay and the status line says why', async () => {
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  let spec = null;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const to = all.find((n) => n.getAttribute?.('aria-label') === 'to');
  const peak = all.find((n) => n.getAttribute?.('aria-label') === 'peak');
  const say = all.find((n) => n.classList?.contains('line'));
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  const before = [to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')];
  assert.deepEqual(before, ['-60', '60', '20']);
  assert.doesNotThrow(() => panel.hello({ moveLimits: { thetaDeg: [60, -60], peakMaxDegS: 20 } }), 'inverted theta');
  assert.match(say.textContent, /thetaDeg/);
  assert.deepEqual([to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')], before, 'inverted: the bounds stay');
  assert.doesNotThrow(() => panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 0.05 } }), 'peakMax below its floor');
  assert.match(say.textContent, /peakMaxDegS/);
  assert.deepEqual([to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')], before, 'peak: the bounds stay');
});

// the validator and the peak box share one floor (PEAK_MIN): a limit at the floor is used, one below it is refused and the box keeps its bounds
test('the legs bench: a peak limit at the box floor is used; the floor is the peak box min; a missing peakMaxDegS says it is missing', async () => {
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  let spec = null;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const peak = all.find((n) => n.getAttribute?.('aria-label') === 'peak');
  const say = all.find((n) => n.classList?.contains('line'));
  assert.equal(peak.getAttribute('min'), '0.1', 'the box floor');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 0.1 } });
  assert.match(say.textContent, /peakMaxDegS 0\.1 is not above 0\.1/, 'at the floor: refused (the box needs min below max)');
  assert.equal(peak.getAttribute('max'), null, 'at the floor: the box keeps its bounds');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 0.11 } });
  assert.equal(peak.getAttribute('max'), '0.11', 'just above the floor: used');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60] } });
  assert.match(say.textContent, /peakMaxDegS missing/, 'missing: says it is missing');
  assert.equal(peak.getAttribute('max'), '0.11', 'missing: the bounds stay');
});

// a degenerate theta range (low == high) is refused like an inverted one: the bounds and the move limits stay, and the status line says why
test('the legs bench: thetaDeg low == high is refused; the bounds and the move limit stay, and move still uses the old limit', async () => {
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  let spec = null;
  const sent = [];
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, (m) => sent.push(m));
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const to = all.find((n) => n.getAttribute?.('aria-label') === 'to');
  const peak = all.find((n) => n.getAttribute?.('aria-label') === 'peak');
  const say = all.find((n) => n.classList?.contains('line'));
  const moveAll = all.find((n) => n.textContent === 'move all');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  const before = [to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')];
  panel.hello({ moveLimits: { thetaDeg: [10, 10], peakMaxDegS: 20 } });
  assert.match(say.textContent, /thetaDeg \[10,10\] is not a low\.\.high range/, 'status says why');
  assert.deepEqual([to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')], before, 'the bounds stay');
  moveAll.dispatchEvent(new Event('click'));
  assert.equal(say.textContent, '', 'move: not refused for lack of hello (the old limit is kept)');
  assert.equal(sent.at(-1)?.type, 'move', 'move: sent under the old limit');
});

// hello without moveLimits: the move limit is null, so move is refused ('not in hello yet') while the boxes keep their last bounds
test('the legs bench: hello without moveLimits clears the move limit (move says it is not in hello yet) and the boxes keep their bounds', async () => {
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  let spec = null;
  const sent = [];
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, (m) => sent.push(m));
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const to = all.find((n) => n.getAttribute?.('aria-label') === 'to');
  const say = all.find((n) => n.classList?.contains('line'));
  const moveAll = all.find((n) => n.textContent === 'move all');
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  panel.hello({});
  assert.equal(to.getAttribute('min'), '-60', 'the box keeps its bounds');
  moveAll.dispatchEvent(new Event('click'));
  assert.match(say.textContent, /not in hello yet/);
  assert.equal(sent.filter((m) => m.type === 'move').length, 0);
});

// recovery: an invalid hello puts its reason on the status line; the next valid hello adopts the limits and clears that reason
// (only the validator's own message: a status the frame wrote meanwhile is left alone)
test('the legs bench: a valid hello after an invalid one clears the validator message and restores the bounds', async () => {
  const { install: installDom } = await import('./dom.mjs');
  installDom();
  let spec = null;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  const all = [spec.body[0], ...spec.body[0].querySelectorAll("*")];
  const to = all.find((n) => n.getAttribute?.('aria-label') === 'to');
  const peak = all.find((n) => n.getAttribute?.('aria-label') === 'peak');
  const say = all.find((n) => n.classList?.contains('line'));
  panel.hello({ moveLimits: { thetaDeg: [-60, 60], peakMaxDegS: 20 } });
  panel.hello({ moveLimits: { thetaDeg: [60, -60], peakMaxDegS: 20 } });
  assert.match(say.textContent, /thetaDeg/, 'invalid: the reason is shown');
  panel.hello({ moveLimits: { thetaDeg: [-30, 30], peakMaxDegS: 15 } });
  assert.equal(say.textContent, '', 'valid: the validator message is cleared');
  assert.deepEqual([to.getAttribute('min'), to.getAttribute('max'), peak.getAttribute('max')], ['-30', '30', '15'], 'valid: the bounds are adopted');
  panel.hello({ moveLimits: { thetaDeg: [-30, 30], peakMaxDegS: 0.05 } });
  assert.match(say.textContent, /peakMaxDegS/);
  panel.frame({ state: 'idle', theta: [], cmd: [], note: 'leg 3 stalled' }); // the frame's own note (the page's path: the line's set)
  panel.hello({ moveLimits: { thetaDeg: [-40, 40], peakMaxDegS: 15 } });
  assert.equal(say.textContent, 'leg 3 stalled', 'valid: a status the frame wrote is not wiped');
  assert.deepEqual([to.getAttribute('min'), to.getAttribute('max')], ['-40', '40']);
});

// the legs table (the kit's table): an error that rounds to zero shows 0.00 (no -0.00), an unknown one the dash, six rows
test('the legs table: a negative-zero error shows 0.00, an unknown error the dash, one row per leg', () => {
  let spec;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  panel.frame({ state: 'on', theta: [0, 0, 0, 0, 0, null], cmd: [0.001, 0, 0, 0, 0, 0], run: null });
  const tds = spec.body[0].querySelectorAll('td');
  assert.equal(tds.length, 18, 'six rows of three cells');
  assert.equal(tds[2].textContent, '0.00', 'leg 0 err -0.001 is 0.00');
  assert.equal(tds[17].textContent, '–', 'leg 5 err unknown is the dash');
  assert.match(spec.body[0].textContent, /leg 5/);
  assert.doesNotMatch(spec.body[0].textContent, /NaN|-0\.00/);
});

// one fixture where theta, command and error differ per leg: each cell of each row is its own leg's value, numbers right-aligned
test('the legs table: each cell of each row shows its own leg (theta, command, error), numbers right-aligned', () => {
  let spec;
  const panel = legsPanel({ add: (s) => { spec = s; return { root: {}, show() {} }; } }, () => {});
  panel.frame({ state: 'on', theta: [10.2, 20.4, 30.6, 40.8, 51, null], cmd: [1.1, 2.2, 3.3, 4.4, 5.5, 6.6], run: null });
  const tds = spec.body[0].querySelectorAll('td');
  const want = [['10.2', '1.1', '9.10'], ['20.4', '2.2', '18.20'], ['30.6', '3.3', '27.30'], ['40.8', '4.4', '36.40'],
    ['51.0', '5.5', '45.50'], ['–', '6.6', '–']];
  want.forEach((row, leg) => row.forEach((text, c) => assert.equal(tds[3 * leg + c].textContent, text, `leg ${leg} cell ${c}`)));
  for (const td of tds) assert.match(td.className, /\bn\b/, `${td.textContent} is right-aligned`);
});

// happy-dom's textContent is one text child node, as in a browser (the kit's table reads childNodes: a set cell holds a text node)
test('happy-dom: textContent is one text child node; \'\' leaves none', () => {
  const td = document.createElement('td');
  td.textContent = '1.0';
  assert.equal(td.childNodes.length, 1);
  assert.equal(td.firstChild.nodeType, 3);
  assert.equal(td.textContent, '1.0');
  td.textContent = '';
  assert.equal(td.childNodes.length, 0);
});

// the run-current box is built before the hello: its min, max and start are the host's currents (host/base/currents.py), pinned here so a
// host change shows as a failing test rather than a page that starts out of step with the host
test('the run-current box before the hello: min, max and start are the host\'s (host/base/currents.py)', async () => {
  const { CURRENT_BOX } = await import('../web/control/calibrate/legs.js');
  const py = readFileSync(new URL('../host/base/currents.py', import.meta.url), 'utf8');
  const range = /^CURRENT_MIN, CURRENT_MAX, CURRENT_DEFAULT = (\d+), (\d+), \d+/m.exec(py);
  const start = /^CURRENT_PAGE_DEFAULT = (\d+)/m.exec(py);
  assert.ok(range && start, 'host/base/currents.py has the three current constants');
  assert.deepEqual(CURRENT_BOX, { min: Number(range[1]), max: Number(range[2]), value: Number(start[1]) });
});
