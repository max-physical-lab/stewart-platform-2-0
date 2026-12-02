// The console (web/control/console.js) on happy-dom: no E-stop and no mode pills (user 11-30: the Power card's E-stop,
// Pose control's mode switch: control_modeswitch.test.mjs); End loads keeps its room; a refusal's words show in its status line; a sim has TIME and TOOL and no LINK, a real machine the other way round;
// View ▾'s help is grouped (a heading and a list per group).
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';

install();
// happy-dom nodes lack the few DOM calls the console makes on placement and hit tests
const proto = document.createElement('div').constructor.prototype;
proto.contains = function contains(n) { return n === this || [...this.querySelectorAll("*")].includes(n); };
proto.getBoundingClientRect = () => ({ left: 0, right: 0, top: 0, bottom: 0 });
const appended = [];
const noop = () => {};
const mq = () => ({ matches: false, addEventListener: noop });
Object.assign(globalThis, { window: { matchMedia: mq, addEventListener: noop, innerWidth: 1280 },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop } });
document.body.append = (...n) => appended.push(...n.filter((x) => x.getAttribute?.('data-kit') !== 'reasons')); // the kit's reason box is not the console's
document.addEventListener = noop;
const { makeConsole: makeBar } = await import('../web/control/console.js');
const { machinePill } = await import('../web/control/machinepill.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { icon } = await import('../web/control/disturb/gicons.js');
const SVG_NS = 'http://www.w3.org/2000/svg';

const feed = { span: () => 1, setSpan: noop, onSpan: noop };
const bar = () => makeBar({ onGhost: noop, onRate: noop, feed, onReset: noop, show: [], pause: document.createElement('button') });
const every = (root) => [root, ...root.querySelectorAll("*")];
const find = (root, pred) => every(root).find(pred);
const button = (label) => find(appended.find((n) => cls(n, 'console')), (n) => n.tagName === 'BUTTON' && n.textContent === label);
const cls = (n, c) => n.className.split(' ').includes(c);
// a title: the property (a lock sets it) or the attribute (the builders set it)
const titleOf = (n) => n.title || n.getAttribute('title');

test('the console has no E-stop and no mode pills: the Power card has the one E-stop, Pose control the modes (11-30)', () => {
  appended.length = 0;
  const b = bar();
  assert.equal(button('E-stop'), undefined);
  assert.equal(find(appended.find((n) => cls(n, 'console')), (n) => n.getAttribute?.('data-verb') === 'mode'), undefined);
  b.lock('Not connected to the host');
});

test('End loads sends its stop, and its room stays while no load acts', () => {
  appended.length = 0;
  let ends = 0;
  const b = makeBar({ onGhost: noop, onRate: noop, onEndLoads: () => { ends += 1; }, feed, onReset: noop, show: [],
    pause: document.createElement('button') });
  const end = button('End loads');
  assert.ok(end, 'End loads is a button of the console');
  assert.ok(cls(end, 'danger') && cls(end, 'opt'), 'the safety tier');
  // a kit lock while no load acts (console.js: its reason is the title; its room kept)
  b.loads(false);
  assert.equal(end.getAttribute('aria-disabled'), 'true', 'no load acts: locked');
  b.loads(true);
  assert.equal(end.getAttribute('aria-disabled'), null, 'a load acts: unlocked');
  end.dispatchEvent(new Event('click'));
  assert.equal(ends, 1);
});

// Phase 6: End loads is the one control of sim.undisturb (the Disturb card has none); its lock is the gate's (the link) and the
// console's own (no load acts), the gate's reason first
test('End loads is the one sim.undisturb control, locked by the gate\'s link as well as by no load acting', () => {
  appended.length = 0;
  // the real sim.undisturb row: an absent row now hides (cb214cc3), so the link-down case reads the row this machine has
  const rowOf = (type, action = null) => VERB_ROWS.find((v) => v.type === type && (v.action ?? null) === action) ?? null;
  const down = createGate(() => ({ up: false, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
  const b = makeBar({ onGhost: noop, onRate: noop, onEndLoads: noop, feed, onReset: noop, show: [], pause: document.createElement('button'), gate: down });
  const end = button('End loads');
  assert.equal(end.getAttribute('data-verb'), 'sim.undisturb');
  assert.equal(end.getAttribute('data-widget'), 'disturb.off');
  assert.equal(end.getAttribute('aria-disabled'), 'true');
  assert.equal(titleOf(end), 'Not connected to the host', 'the gate\'s reason first');
  b.loads(true);
  assert.equal(end.getAttribute('aria-disabled'), 'true', 'a load acting does not unlock a link that is down');
});

test('a refusal says its words in the status line (role=alert) and a lock does not hide them; ready when neither', () => {
  appended.length = 0;
  const b = bar();
  const lockLine = find(appended[0], (n) => cls(n, 'status') && n.getAttribute('role') === 'status');
  const sayLine = find(appended[0], (n) => cls(n, 'status') && n.getAttribute('role') === 'alert');
  assert.equal(lockLine.textContent, 'ready');
  assert.equal(sayLine.hasAttribute('hidden'), false, 'both live nodes are in the tree at load (no hidden attribute)');
  assert.equal(sayLine.classList.contains('collapsed'), true, 'no refusal is said yet: the say line is collapsed, not hidden');
  b.say('the host refused: out of reach');
  assert.equal(sayLine.textContent, 'the host refused: out of reach');
  assert.equal(sayLine.classList.contains('collapsed'), false);
  assert.equal(lockLine.classList.contains('collapsed'), true, 'the lock line steps aside (collapsed) while the refusal is said');
  assert.equal(lockLine.hasAttribute('hidden'), false, 'and stays in the tree');
  assert.equal(sayLine.getAttribute('role'), 'alert', 'a refusal is announced (role=alert) on its own node');
  b.lock('Power is off');
  assert.equal(sayLine.textContent, 'the host refused: out of reach', 'the refusal holds over the lock: lock() does not hide what was said (policy.notice.say)');
  assert.equal(lockLine.getAttribute('role'), 'status', 'the lock line never takes the alert role');
});

test('a sim has TIME and TOOL and no LINK; a real machine has LINK and neither', () => {
  appended.length = 0;
  const machine = machinePill();
  const b = makeBar({ onGhost: noop, onRate: noop, feed, onReset: noop, show: [], pause: document.createElement('button'), machine });
  const rowOf = (c) => find(appended.find((n) => cls(n, 'console')), (n) => cls(n, 'row') && cls(n, c));
  b.configure({ kMax: 4, disturb: {} }, 'sim');
  assert.deepEqual(['time', 'world', 'link'].map((c) => rowOf(c).hidden), [false, false, true]);
  b.configure(null, 'real');
  assert.deepEqual(['time', 'world', 'link'].map((c) => rowOf(c).hidden), [true, true, false]);
  assert.equal(button('End loads').hidden, true, 'nothing to end on a real machine');
});

test('the help in View ▾: a heading and a list per group, the page words kept', () => {
  appended.length = 0;
  bar();
  const help = find(appended.find((n) => cls(n, 'viewpop')), (n) => cls(n, 'help'));
  const heads = every(help).filter((n) => n.tagName === 'H3').map((h) => h.textContent);
  assert.deepEqual(heads, ['Time', 'Mouse', 'Keys', 'Disturb']);
  assert.equal(every(help).filter((n) => n.tagName === 'UL').length, 4);
  const disturb = every(help).filter((n) => n.tagName === 'LI').map((li) => li.textContent);
  assert.ok(disturb.includes('Hit taps the plate') && disturb.includes('Wind gusts the ball'));
});

test('the tool icons are SVG in the SVG namespace: icon() declares it, so the parsed pictogram draws (a null namespace draws nothing)', () => {
  assert.match(icon('move', 15), /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" /);
  const b = bar();
  b.tools({ use: () => ({ ok: true }), tool: () => 'move', onTool: (fn) => fn('move', true), reason: () => null });
  const svgs = every(b.root).filter((n) => n.localName === 'svg'); // an SVG element's tagName keeps its case (svg)
  assert.equal(svgs.length, 2, 'Move and Hand each carry one pictogram');
  for (const s of svgs) assert.equal(s.namespaceURI, SVG_NS);
});

// Phase 6: the TOOL row names its tools for what they do: Drag (the plate), Disturb (the hands); a Drag the plate cannot take says
// why with the word Drag (the title), never Move
test('the TOOL row: Drag and Disturb, and the Drag title says why it is dim (Drag, not Move)', () => {
  appended.length = 0;
  const b = bar();
  b.tools({ use: () => ({ ok: true }), tool: () => 'move', onTool: (fn) => fn('move', false), reason: () => 'Pick Stream or Move mode' });
  const names = every(b.root).filter((n) => cls(n, 'lbl')).map((n) => n.textContent);
  assert.deepEqual(names, ['Drag', 'Disturb']);
  const drag = every(b.root).find((n) => n.getAttribute?.('title')?.startsWith('Drag'));
  assert.equal(drag.getAttribute('title'), 'Drag: Pick Stream or Move mode');
});

// End loads is a kit lock while no load acts: aria-disabled with its reason as the title; the press is swallowed; a load acting unlocks it
test('End loads: locked with the reason until a load acts; a locked press does nothing', () => {
  let ended = 0;
  const c = makeBar({ onGhost: noop, onRate: noop, onEndLoads: () => { ended += 1; }, feed, onReset: noop, show: [], pause: document.createElement('button') });
  c.configure({ kMax: 4, disturb: true });
  const end = find(c.root, (n) => n.tagName === 'BUTTON' && n.textContent === 'End loads');
  assert.equal(end.getAttribute('aria-disabled'), 'true');
  assert.match(end.title, /no load is acting/);
  assert.equal(end.getAttribute('data-off'), null, 'no data-off hack');
  end.dispatchEvent(new Event('click'));
  assert.equal(ended, 0);
  c.loads(true);
  assert.equal(end.getAttribute('aria-disabled'), null);
  assert.equal(end.title, 'end every load and take the weight off');
  end.dispatchEvent(new Event('click'));
  assert.equal(ended, 1);
  c.loads(false);
  assert.equal(end.getAttribute('aria-disabled'), 'true');
});

// View ▾ is a disclosure (aria-expanded, aria-controls its popover); Reset layout is a kit button in it
test('View ▾ is a disclosure; its Reset layout is a kit button', () => {
  appended.length = 0;
  bar();
  const view = find(appended[0], (n) => n.tagName === 'BUTTON' && n.textContent === 'View ▾');
  assert.equal(view.getAttribute('aria-expanded'), 'false');
  assert.equal(view.getAttribute('aria-controls'), 'view-pop');
  const reset = find(appended.find((n) => cls(n, 'viewpop')), (n) => n.tagName === 'BUTTON' && n.textContent === 'Reset layout');
  assert.ok(reset && cls(reset, 'opt'), 'the kit pill');
});

// TIME's rate: the kit's slider on the page's id and verb (tagged on its range); a drag past the ceiling settles on a power of two
// (settle), the readout shows the settled rate, and a change asks the host for it; a double-click asks for 1×
test('the time scale is a tagged kit range: it settles near a power of two, reads its rate, and a change asks the host', () => {
  const asked = [];
  const b = makeBar({ onGhost: noop, onRate: (k) => asked.push(k), feed, onReset: noop, show: [], pause: document.createElement('button') });
  b.configure({ kMax: 64, disturb: false }, 'sim');
  const every2 = [b.root, ...b.root.querySelectorAll("*")];
  const range = every2.find((n) => n.id === 'rate');
  const out = every2.find((n) => n.id === 'rate-out');
  assert.equal(range.getAttribute('data-verb'), 'sim.timescale');
  assert.equal(range.getAttribute('data-widget'), 'bar.rate');
  range.value = '0.95'; // of the 0..6 track: a value 0.05 short of 1 settles on 1 (2×)
  range.dispatchEvent(new Event('input'));
  assert.equal(out.textContent, '2.0×');
  range.dispatchEvent(new Event('change'));
  assert.deepEqual(asked, [2]);
  range.dispatchEvent(new Event('dblclick'));
  assert.equal(out.textContent, '1.0×');
  assert.deepEqual(asked, [2, 1], 'a double-click asks 1×');
});

// a double-click on the rate is 1× by the slider itself: the browser's range value goes back to 0 (log2 of 1×) and the host is asked for 1×
test('a double-click on the time scale resets the slider to 1× (range value 0) and asks the host for 1×', () => {
  const asked = [];
  const b = makeBar({ onGhost: noop, onRate: (k) => asked.push(k), feed, onReset: noop, show: [], pause: document.createElement('button') });
  b.configure({ kMax: 64, disturb: false }, 'sim');
  const range = [b.root, ...b.root.querySelectorAll("*")].find((n) => n.id === 'rate');
  range.value = '0.95';
  range.dispatchEvent(new Event('input'));
  range.dispatchEvent(new Event('change'));
  assert.notEqual(range.value, '0');
  range.dispatchEvent(new Event('dblclick'));
  assert.equal(range.value, '0', 'the slider is at 1×');
  assert.equal(asked.at(-1), 1, 'and 1× is what the host is asked for');
});

// a machine that cannot run 1× (kMax < 1: logMax < 0): the double-click asks for its fastest, 2^logMax, not 1×
test('a double-click on the time scale on a machine that cannot run 1× asks for its fastest (2^logMax), not 1×', () => {
  const asked = [];
  const b = makeBar({ onGhost: noop, onRate: (k) => asked.push(k), feed, onReset: noop, show: [], pause: document.createElement('button') });
  b.configure({ kMax: 0.5, disturb: false }, 'sim');
  const every2 = [b.root, ...b.root.querySelectorAll("*")];
  const range = every2.find((n) => n.id === 'rate');
  const out = every2.find((n) => n.id === 'rate-out');
  range.dispatchEvent(new Event('dblclick'));
  assert.deepEqual(asked, [0.5], 'asks for kMax (2^-1), the fastest this machine runs');
  assert.equal(out.textContent, '0.50×', 'the readout shows the fastest');
  assert.notEqual(asked.at(-1), 1, 'not 1×');
});

test('a new session configures the console: a timescale ask that waits is ended (the hello drops it, the new session\'s rate is shown)', async () => {
  const { inflight } = await import('../web/control/proto/inflight.js');
  inflight.clear();
  inflight.begin('sim.timescale', { k: 2 });
  bar().configure({ kMax: 8, disturb: false }, 'sim');
  assert.equal(inflight.asking('sim.timescale'), false, 'the hello ends the old session\'s ask');
  inflight.clear();
});

test('a refusal says for policy.notice.say, then the lock reason (or ready) shows again', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  try {
    appended.length = 0;
    const b = bar();
    const lockLine = find(appended[0], (n) => cls(n, 'status') && n.getAttribute('role') === 'status');
    const sayLine = find(appended[0], (n) => cls(n, 'status') && n.getAttribute('role') === 'alert');
    b.say('the host refused: out of reach');
    b.lock('Power is off');
    t.mock.timers.tick(3999);
    assert.equal(sayLine.textContent, 'the host refused: out of reach', 'still said just before its time');
    t.mock.timers.tick(1);
    assert.equal(sayLine.classList.contains('collapsed'), true, 'the refusal cleared: its node steps aside (collapsed, still in the tree)');
    assert.equal(lockLine.textContent, 'Power is off', 'the lock reason is the line again');
    assert.equal(lockLine.classList.contains('collapsed'), false);
    b.lock(null);
    assert.equal(lockLine.textContent, 'ready');
  } finally { t.mock.timers.reset(); }
});

// a collapsed status line is visually hidden (the clip pattern), never display:none or hidden: it stays in the accessibility tree and
// out of the foot's flow, so the line beside it keeps the row (measured in Chrome: a box-less line still held its full row before)
test('a collapsed status line is visually hidden: out of flow, clipped to 1px, not display:none', async () => {
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(new URL('../web/look/console.css', import.meta.url), 'utf8');
  const m = css.match(/\.console \.status\.collapsed\s*\{([^}]*)\}/);
  assert.ok(m, 'a .console .status.collapsed rule exists');
  const body = m[1].replace(/\s+/g, ' ');
  assert.match(body, /position: absolute/);
  assert.match(body, /clip: rect\(0(px)? 0(px)? 0(px)? 0(px)?\)/);
  assert.match(body, /width: 1px/);
  assert.match(body, /height: 1px/);
  assert.doesNotMatch(body, /display: none|visibility: hidden/);
});

// the time scale's readout is hatched (class capped) from the ceiling up: at 4× on a machine whose ceiling is 4×, the readout is capped
test('the time scale readout is capped from the ceiling up (log2 k at or past the ceiling)', () => {
  const b = bar();
  b.configure({ kMax: 64, disturb: false }, 'sim');
  const out = [b.root, ...b.root.querySelectorAll('*')].find((n) => n.id === 'rate-out');
  b.frame(4, 4); // the ceiling is log2(min(64, 4)) = 2: a rate of 4× is at it
  assert.equal(out.classList.contains('capped'), true, 'at the ceiling: hatched');
  b.frame(2, 4); // below it: not hatched
  assert.equal(out.classList.contains('capped'), false, 'below the ceiling: not hatched');
});

// a hand on the time scale holds the slider: a frame's rate does not move it until the hand is off
test('a hand on the time scale holds it: a frame does not move the slider or its readout', () => {
  const b = bar();
  b.configure({ kMax: 64, disturb: false }, 'sim');
  const every2 = [b.root, ...b.root.querySelectorAll('*')];
  const range = every2.find((n) => n.id === 'rate'), out = every2.find((n) => n.id === 'rate-out');
  const before = [range.value, out.textContent];
  range.dispatchEvent(new Event('pointerdown'));
  b.frame(32, null); // the sim runs at 32×: the slider would go to it, unless held
  assert.deepEqual([range.value, out.textContent], before, 'held: the frame leaves the slider where the hand put it');
});
