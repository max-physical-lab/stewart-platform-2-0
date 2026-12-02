// The Disturb dock and card on happy-dom (web/control/disturb/guia.js, web/control/disturb/card.js): every labelled control carries its label
// as an attribute, Move and paused gate the right controls (the tools stay on), Copy answers on the line under the view,
// the ± weight keys lock with the dock (Move, paused), the dock's width follows its open state,
// and the CSS keeps the tools clickable in Move (gestui.css). No layout here: the widths are checked in a browser.
// End loads is the console's (console_end test); the card has none.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
// the card's event list appends rows with appendChild, which happy-dom leaves out (it has append)
const fakeNode = Object.getPrototypeOf(document.createElement('div'));
fakeNode.appendChild ??= function appendChild(c) { this.append(c); return c; };
const { mountDock } = await import('../web/control/disturb/guia.js');
const { disturbCard } = await import('../web/control/disturb/card.js');
const { copyText } = await import('../web/control/disturb/gmodel.js');
const { DOCK_OPEN, dockPx } = await import('../web/control/disturb/guia.js');
const { plainWords } = await import('../web/control/disturb/ghud.js');
const { GESTURES } = await import('../web/control/disturb/gicons.js');
const { DIRS } = await import('../web/control/disturb/gmodel.js');

// a dock on a fake window: the router's tool callback is kept so a test can move the tool and the pause
function dock(ctx = {}) {
  const body = document.createElement('div');
  const win = { root: { classList: { add() {}, toggle: () => false, contains: () => false }, style: { setProperty() {}, removeProperty() {} }, querySelector: () => body } };
  const router = { busy: () => false, onTool(fn) { this.fn = fn; } };
  const d = mountDock({ win, router, hover() {}, copy() {}, stop() {}, copyable: true, state: () => ({}), set() {},
    weight: () => ({ cancel() {}, dispose() {}, lock() {} }), ...ctx });
  return { d, body, tool: (t) => router.fn(t) };
}
const buttons = (body) => body.querySelectorAll('button');
const kindOf = (b) => (b.className.includes('g-tool') ? 'tool' : b.className.includes('g-ic') ? 'gesture' : 'kind-or-mod');
const labelled = (body, label) => buttons(body).find((b) => b.getAttribute('aria-label')?.startsWith(label));

// How a control is locked: the kit's buttons, seg options and toggles are aria-disabled while locked (lock.js), an input natively
// disabled. The dock's buttons are all kit buttons now, so either mark counts as locked.
const mechanism = () => (b) => b.getAttribute('aria-disabled') === 'true' || b.disabled === true;

test('the dock\'s labels are attributes, not JS expandos (aria-label is what readers and selectors see)', () => {
  const { body } = dock();
  const all = buttons(body);
  assert.ok(all.length >= 14, 'kinds, mods, seven gestures and three tools');
  for (const b of all) {
    assert.equal(typeof b.getAttribute('aria-label'), 'string', `${b.textContent}: aria-label attribute`);
    assert.equal(b['aria-label'], undefined, 'no expando');
  }
  const root = body.children[0]; // the dock: note, kind row, modifiers, gestures, tools
  assert.equal(root.children[1].getAttribute('role'), 'group', 'the kinds are the kit\'s seg');
  assert.equal(root.children[1].getAttribute('aria-label'), 'Kind');
});

test('Move: the kind row, the modifiers and the gestures are off, Copy and More stay on, and the dock says why', () => {
  const { body, tool } = dock();
  const off = mechanism();
  tool('move');
  for (const b of buttons(body)) {
    if (kindOf(b) === 'tool') assert.ok(!off(b), `${b.getAttribute('aria-label')} stays on in Move`);
    else assert.equal(off(b), true, `${b.getAttribute('aria-label')} is off in Move`);
  }
  const note = body.children[0].children[0];
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, 'Pick ✋ Disturb to use the hands');
});

test('paused: the hands are off and the note says Resume; Copy stays on; back to Disturb, all on again', () => {
  const { d, body, tool } = dock();
  const off = mechanism();
  tool('disturb');
  d.paused(true);
  const gestures = buttons(body).filter((b) => kindOf(b) === 'gesture');
  assert.ok(gestures.every((b) => off(b) === true));
  assert.ok(!off(labelled(body, 'Copy')));
  const note = body.children[0].children[0];
  assert.equal(note.textContent, 'Resume to disturb');
  d.paused(false);
  assert.ok(gestures.every((b) => off(b) === false));
  assert.equal(note.hidden, true);
});

// Move: the kit locks the kinds, the modifiers and the gestures (aria-disabled, a click swallowed, the reason as the title), so the dock
// itself takes the pointer and a mouse user sees the reason; only the ± row, which the kit does not lock, is blocked by the CSS
test('the CSS blocks no dock or tools row in Move: the kit locks the controls, the title shows the reason; only the ± row is blocked', () => {
  const css = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8');
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, sel, body]) => ({ sel: sel.trim(), body }));
  const blocked = rules.filter((r) => /pointer-events\s*:\s*none/.test(r.body)).flatMap((r) => r.sel.split(',').map((x) => x.trim()));
  assert.ok(!blocked.some((s) => /\.gui-a-dock(\.inert)?$/.test(s)), 'the dock itself is not blocked');
  assert.ok(!blocked.some((s) => /\.g-tiles$|\.g-mods/.test(s)), 'the tiles wrapper and the modifiers are not blocked (the kit locks them)');
  assert.ok(!blocked.some((s) => s.includes('.g-tools')), 'the tools row stays clickable');
  assert.ok(blocked.some((s) => s.includes('.g-step')), 'the ± row, not kit-locked, is blocked in Move');
});

test('Copy answers on the line under the view: nothing yet, no clipboard, copied, refused', async () => {
  const said = [];
  const desk = { add: () => ({ root: document.createElement('section'), show() {} }) };
  const card = disturbCard(desk, () => {}, { onSay: (t, tone) => said.push([t, tone]) });
  card.copyLast();
  assert.deepEqual(said.at(-1), ['Nothing to copy yet', '']);  // (a plain note: the 'tip' tone went with the idle tip, 15da4c53)

  const cmd = { type: 'sim', action: 'disturb', kind: 'tap', size: 4 };
  card.frame({ weight: null, events: [{ cmd, say: 'a tap of 4 N', live: false, metrics: { done: false }, label: 'Click', size: 4, unit: 'N' }] });

  Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
  card.copyLast();
  assert.deepEqual(said.at(-1), ['Copy failed: no clipboard here', 'bad']);

  const written = [];
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (t) => { written.push(t); } } }, configurable: true });
  card.copyLast();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(said.at(-1), ['Copied the last load as a command', 'ok']);
  assert.equal(written[0], copyText(cmd));

  Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: () => Promise.reject(new Error('denied')) } }, configurable: true });
  card.copyLast();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(said.at(-1), ['Copy failed: denied', 'bad']);
});

test('the card has no End loads (Phase 6: the console\'s one control of sim.undisturb); one size, the open state sets the width', () => {
  let cfg = null;
  const desk = { add: (c) => { cfg = c; return { root: document.createElement('section'), show() {} }; } };
  disturbCard(desk, () => {});
  assert.deepEqual(cfg.head, [], 'no head control: End loads is the console\'s, always in view');
  assert.deepEqual(cfg.sizes, ['m'], 'one size: the open state sets the width');
});

test("the dock's width: the card's when open, the content's (max-content) when closed", () => {
  const root = (open) => ({ classList: { contains: (c) => open && c === 'open' } });
  assert.equal(DOCK_OPEN, '300px');
  assert.equal(dockPx(root(true)), '300px');
  assert.equal(dockPx(root(false)), 'max-content');
});

test('the result line reads in plain words: at rest after, not at rest, peak kept', () => {
  assert.equal(plainWords('✓ 1.2 s · peak 0.03 mm · settled 0.0 s'), '✓ 1.2 s, peak 0.03 mm, at rest after 0.0 s');
  assert.equal(plainWords('✗ hit · peak 1.5 mm · not settled'), '✗ hit, peak 1.5 mm, not at rest');
  assert.equal(plainWords('Copied the last load as a command'), 'Copied the last load as a command');
});

test('Move: a locked gesture tile and modifier shows the dock\'s reason as its title (lock.js), and unlocks to its own', () => {
  const { body, tool } = dock();
  const gesture = buttons(body).find((b) => kindOf(b) === 'gesture');
  const own = gesture.getAttribute('title');
  tool('move');
  assert.equal(gesture.getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  const mod = labelled(body, 'Dir');
  assert.equal(mod.getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  tool('disturb');
  assert.equal(gesture.getAttribute('title'), own);
  assert.equal(mod.getAttribute('title'), 'the direction of a click on the ball or the table, with no drag (the arrow shows it)');
});

// the ± kg keys (gweight.js) take the dock's own reason, as the grid does: locked in Move and while paused, on again after
test('± kg: locked in Move and while paused, with the dock\'s reason as the title; on again after', async () => {
  const { attachWeight } = await import('../web/control/disturb/gweight.js');
  const picker = { plateXY: () => null }, hud = { hover() {} };
  const { d, body, tool } = dock({ weight: (icon, host) => attachWeight(icon, picker, 10, hud, { send() {}, enabled: () => true, host, failed() {} }) });
  const step = buttons(body).filter((b) => b.className.includes('g-pm'));
  assert.equal(step.length, 2, 'the − and + of the weight row');
  const off = mechanism();
  tool('disturb');
  assert.ok(step.every((b) => !off(b)), '± on with the Disturb tool');
  tool('move');
  assert.ok(step.every((b) => off(b)), '± locked in Move');
  assert.equal(step[0].getAttribute('title'), 'Pick ✋ Disturb to use the hands');
  tool('disturb');
  d.paused(true);
  assert.ok(step.every((b) => off(b)), '± locked while paused');
  assert.equal(step[1].getAttribute('title'), 'Resume to disturb');
  d.paused(false);
  assert.ok(step.every((b) => !off(b)), '± on again');
});

// the labels start with what shows (WCAG 2.5.3): Dir and Twist name their value; the ± row is outside the tiles' group
test('Dir and Twist: the name starts with the visible text, and the weight row goes in the tiles\' wrapper, not the group', () => {
  let host = null;
  const { d, body } = dock({ weight: (icon, h) => { host = h; return { cancel() {}, dispose() {}, lock() {} }; } });
  d.sync(null, { kind: 'hit', lift: false, dir: 0, twist: 1 });
  for (const b of buttons(body).filter((x) => /^(Dir|↻|↺)/.test(x.textContent))) {
    assert.ok(b.getAttribute('aria-label').startsWith(b.textContent), `${b.getAttribute('aria-label')} starts with ${b.textContent}`);
  }
  const group = buttons(body).find((b) => kindOf(b) === 'gesture').parentNode;
  assert.ok(host && host.getAttribute('role') !== 'group' && !host.className.split(' ').includes('tiles'), 'the ± row\'s host is not the group');
  assert.ok(host.children.includes(group), 'the tiles\' group sits in the wrapper, beside the ± row');
});

// a press on an unlit gesture tile puts back the gesture the model holds (the seg is not a choice): grid.set(lastOn)
test('a press on an unlit gesture tile puts back the one the model holds', () => {
  const { d, body } = dock();
  d.sync({ phase: 'charge', key: 'plate' }, { dir: 0, twist: 1 }); // the live gesture: the click (hit)
  const tiles = buttons(body).filter((b) => kindOf(b) === 'gesture');
  const push = tiles.find((b) => b.getAttribute('aria-label').startsWith('Push')); // the drag gesture is the Push tile (not the Drag tool)
  const hit = tiles.find((b) => b.getAttribute('aria-label').startsWith('Click'));
  assert.equal(hit.getAttribute('aria-pressed'), 'true');
  push.dispatchEvent(new Event('click'));
  assert.equal(push.getAttribute('aria-pressed'), 'false', 'the unlit tile is not left lit');
  assert.equal(hit.getAttribute('aria-pressed'), 'true', 'the model\'s gesture is put back');
});

// the ± row is placed in the host the dock gives it (the tiles' wrapper), never in the tiles' role=group (gweight.js)
test('the ± row goes into the host the dock gives, not into the tiles\' group the weight cell is in', async () => {
  const { attachWeight } = await import('../web/control/disturb/gweight.js');
  const host = document.createElement('div'), group = document.createElement('div');
  group.setAttribute('role', 'group');
  const icon = document.createElement('button');
  group.append(icon);
  host.append(group);
  const w = attachWeight(icon, { plateXY: () => null }, 10, { hover() {} }, { send() {}, enabled: () => true, host });
  assert.ok(host.children.some((c) => c.className.includes('g-step')), 'the ± row is in the host');
  assert.ok(!group.children.some((c) => c.className.includes('g-step')), 'and not in the group');
  w.dispose();
});

// Dir and Twist name their value for every direction and both twist signs (the name starts with the visible text, WCAG 2.5.3)
test('Dir and Twist: every direction and both twist signs keep the name starting with the visible text', () => {
  const { d, body } = dock();
  for (let dir = 0; dir < DIRS.length; dir += 1) {
    for (const twist of [1, -1]) {
      d.sync(null, { kind: 'hit', lift: false, dir, twist });
      const shown = buttons(body).filter((x) => /^(Dir|↻|↺)/.test(x.textContent));
      assert.equal(shown.length, 2, `dir ${dir}, twist ${twist}: Dir and Twist are shown`);
      for (const b of shown) assert.ok(b.getAttribute('aria-label').startsWith(b.textContent), `${b.getAttribute('aria-label')} starts with ${b.textContent}`);
    }
  }
});

// the ± row sits over the tiles' spare cell: seven gestures on the two-column grid leave the bottom-right cell empty (GESTURES has seven),
// so the overlay is placed there, outside the tiles' group (the group would take it as a tile)
test('the ± overlay sits over the spare cell: seven gestures, and the overlay declares its place', () => {
  assert.equal(GESTURES.length, 7, 'seven tiles leave one spare cell of the two-column grid');
  const css = readFileSync(new URL('../web/look/gestui.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
  const decl = {};
  for (const [, sel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!sel.split(',').map((x) => x.trim()).includes('.g-tiles > .g-step')) continue;
    for (const [, k, v] of body.matchAll(/([\w-]+)\s*:\s*([^;]+);/g)) decl[k] = v.trim();
  }
  assert.equal(decl.position, 'absolute');
  assert.equal(decl.right, '0');
  assert.equal(decl.bottom, '0');
  assert.equal(decl.left, 'calc(50% + 3px)', 'from the middle of the cell (the gap of 6 px half-way), to the right edge');
  assert.equal(decl.height, '44px', 'the tile\'s own height');
  assert.match(css, /\.g-tiles\s*\{[^}]*position:\s*relative/, 'the wrapper is the containing block');
});

// a refused press leaves the kind row where the model holds it: the press asks the model (ctx.set), a refusal changes nothing, and the
// seg is set back to what the model holds (the last accepted kind)
test('a refused kind press reverts the row to the last accepted kind', () => {
  let held = 'hit';
  const { body } = dock({ state: () => ({ kind: held }), set: () => {} }); // set: the model refuses (nothing changes)
  const kinds = () => buttons(body).filter((b) => b.getAttribute('aria-label')?.startsWith('Kind '));
  const pressed = () => kinds().filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.getAttribute('aria-label'));
  const before = pressed();
  assert.equal(before.length, 1, 'one kind lit');
  const other = kinds().find((b) => b.getAttribute('aria-pressed') !== 'true');
  other.dispatchEvent(new Event('click'));
  assert.deepEqual(pressed(), before, 'the refused press: the last accepted kind is lit again');
});

// the locked dock takes no hover: pointer-events are not none on the locked tiles (gestui.css), so pointerenter reaches them. A live tile
// lights its surface; a locked one does not (the plate/ball/table would light for a gesture that cannot fire); a hover set before the lock
// is cleared by it
test('a live tile lights its surface on pointerenter; a locked tile does not, and locking clears a hover already lit', async () => {
  const { SURFACE } = await import('../web/control/disturb/gicons.js');
  const calls = [];
  const { d, body, tool } = dock({ hover: (k) => calls.push(k), busy: () => false });
  const live = buttons(body).filter((b) => kindOf(b) === 'gesture');
  live[0].dispatchEvent(new Event('pointerenter'));
  assert.deepEqual(calls, [SURFACE[GESTURES[0]]], 'live: the tile lights its surface');
  calls.length = 0;
  tool('move'); // the hand is still over the tile: its surface is lit when the lock comes
  assert.deepEqual(calls, [null], 'locking while a hover is lit clears it');
  calls.length = 0;
  live[1].dispatchEvent(new Event('pointerenter'));
  assert.deepEqual(calls, [], 'locked (Move): pointerenter on a tile calls no hover');
  tool('disturb');
  calls.length = 0;
  d.paused(true);
  live[2].dispatchEvent(new Event('pointerenter'));
  assert.deepEqual(calls, [], 'locked (paused): pointerenter calls no hover');
});

// a tile left during a press must not keep its hover: the press owns the hud channel, so pointerleave clears `hovered` even while busy
// (only the ctx.hover(null) call waits for the press). A later lock then has nothing to clear and calls no hover(null), so it cannot
// wipe the hud the press lit.
test('a tile left during a press drops its hover; a later lock then calls no hover(null)', () => {
  const calls = [];
  let busy = false;
  const { body, tool } = dock({ hover: (k) => calls.push(k), busy: () => busy });
  const live = buttons(body).filter((b) => kindOf(b) === 'gesture');
  live[0].dispatchEvent(new Event('pointerenter'));
  assert.equal(calls.length, 1, 'live: the tile lit its surface');
  calls.length = 0;
  busy = true;
  live[0].dispatchEvent(new Event('pointerleave'));
  assert.deepEqual(calls, [], 'busy: pointerleave calls no hover (the press holds the surface)');
  busy = false;
  tool('move');
  assert.deepEqual(calls, [], 'the lock after a press-time leave calls no hover(null): the dock lit nothing');
});
