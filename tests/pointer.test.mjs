// The pointer router (web/control/pointer.js): a press has exactly one owner, the tool decides which, an unowned
// press is the orbit's (and a tap), Escape cancels, the tool cannot change under a live press.
import assert from 'node:assert/strict';
import test from 'node:test';
import { makeRouter } from '../web/control/pointer.js';

// a bare event system: handlers by element and type; fire() runs them like the browser (capture on the host first)
function rig({ canMove = () => true } = {}) {
  const on = { host: {}, window: {}, canvas: {} }, at = (who) => (type, f) => (on[who][type] ??= []).push(f);
  const host = { addEventListener: at('host') };
  const canvas = { dataset: {}, parentElement: host, addEventListener: at('canvas') };
  globalThis.window = { addEventListener: at('window') };
  const controls = { enabled: true };
  const router = makeRouter(canvas, { controls, canMove });
  const fire = (who, type, o = {}) => {
    const e = { type, pointerId: 1, isPrimary: true, button: 0, buttons: 0, clientX: 0, clientY: 0, target: canvas, key: '', stopped: false,
      stopPropagation() { this.stopped = true; }, preventDefault() {}, ...o };
    for (const f of on[who][type] ?? []) f(e);
    return e;
  };
  const press = (o) => fire('host', 'pointerdown', o);
  const move = (o) => fire('window', 'pointermove', o);
  const up = (o) => fire('window', 'pointerup', o);
  const key = (k, type = 'keydown', o = {}) => fire('window', type, { key: k, ...o });
  return { router, canvas, controls, press, move, up, key, fire };
}
// an owner that claims every press and records what its session heard
function owner(router, tool, prio, { claims = true, result } = {}) {
  const o = { tool, prio, name: `${tool}${prio}`, heard: [], claimed: 0,
    claim() {
      o.claimed++;
      return claims ? { move: () => o.heard.push('move'), up: () => { o.heard.push('up'); return result; },
        cancel: () => o.heard.push('cancel'), second: () => { o.heard.push('second'); return true; } } : null;
    } };
  router.add(o);
  return o;
}

test('a press has one owner: the highest priority of the tool gets it, the others never hear of it', () => {
  const r = rig(), low = owner(r.router, 'move', 1), high = owner(r.router, 'move', 2), other = owner(r.router, 'disturb', 9);
  const e = r.press();
  r.move(); r.up();
  assert.deepEqual(high.heard, ['move', 'up']);
  assert.deepEqual([low.claimed, low.heard.length, other.claimed, other.heard.length], [0, 0, 0, 0]);
  assert.ok(e.stopped, 'the orbit controls never see an owned press');
});

test('a higher owner that declines passes the press down; the tool decides which owners are asked at all', () => {
  const r = rig(), pose = owner(r.router, 'move', 1), hands = owner(r.router, 'disturb', 1), sling = owner(r.router, 'disturb', 2, { claims: false });
  assert.equal(r.router.tool(), 'move');
  r.press(); r.up();
  assert.deepEqual([pose.heard, hands.claimed], [['up'], 0]); // Move: the plate drag, the hands are not asked
  assert.ok(r.router.use('disturb'));
  r.press(); r.up();
  assert.deepEqual([sling.claimed, hands.heard, pose.heard], [1, ['up'], ['up']]); // Disturb: the sling declined, the hands took it
});

test('a press nobody owns is the orbit\'s: not stopped, controls on; a click is a tap, a drag is not', () => {
  const r = rig(), o = owner(r.router, 'move', 1, { claims: false });
  const taps = [];
  r.router.tap((e) => taps.push(e));
  const e = r.press({ clientX: 10, clientY: 10 });
  assert.ok(!e.stopped && r.controls.enabled && !r.router.busy());
  r.up({ clientX: 12, clientY: 11 });
  assert.equal(taps.length, 1);
  r.press({ clientX: 10, clientY: 10 });
  r.move({ clientX: 30, clientY: 10 });
  r.up({ clientX: 10, clientY: 10 }); // came back: still a drag
  assert.equal(taps.length, 1);
  assert.equal(o.heard.length, 0);
});

test('an owned press that only clicked is a tap too when its session says so', () => {
  const r = rig();
  owner(r.router, 'move', 1, { result: 'tap' });
  const taps = [];
  r.router.tap((e) => taps.push(e));
  r.press(); r.up();
  assert.equal(taps.length, 1);
});

test('the orbit is off while a session lives and on after it, however it ends', () => {
  const r = rig(), o = owner(r.router, 'move', 1);
  r.press();
  assert.ok(!r.controls.enabled && r.router.busy());
  r.up();
  assert.ok(r.controls.enabled && !r.router.busy());
  r.press();
  r.fire('window', 'pointercancel');
  assert.ok(r.controls.enabled);
  assert.deepEqual(o.heard, ['up', 'cancel']);
});

test('Escape cancels the live session once; what the pointer does after is nobody\'s', () => {
  const r = rig(), o = owner(r.router, 'disturb', 1);
  r.router.use('disturb');
  r.press();
  r.key('Escape');
  assert.deepEqual(o.heard, ['cancel']);
  assert.ok(r.controls.enabled && !r.router.busy());
  r.move(); r.up();
  assert.deepEqual(o.heard, ['cancel']);
  r.key('Escape'); // nothing live: nothing
  assert.deepEqual(o.heard, ['cancel']);
});

test('only the owner\'s pointer moves it; a second finger is the owner\'s, and ends it when it says so', () => {
  const r = rig(), o = owner(r.router, 'move', 1);
  r.press();
  r.move({ pointerId: 7 });
  assert.deepEqual(o.heard, []);
  const e = r.press({ pointerId: 7, isPrimary: false });
  assert.deepEqual(o.heard, ['second']);
  assert.ok(e.stopped && !r.router.busy() && r.controls.enabled);
  const free = r.press({ pointerId: 8, isPrimary: false }); // no live press: the pinch is the orbit's
  assert.ok(!free.stopped);
});

test('the tool cannot change under a live press: not by the switch, not by a key', () => {
  const r = rig(), pose = owner(r.router, 'move', 1), hands = owner(r.router, 'disturb', 1);
  r.press();
  assert.equal(r.router.use('disturb'), false);
  r.key('d');
  assert.equal(r.router.tool(), 'move');
  r.up();
  r.key('d');
  assert.equal(r.router.tool(), 'disturb');
  r.press(); r.up();
  assert.deepEqual([pose.heard, hands.heard], [['up'], ['up']]);
});

test('M and D pick the tool; a held key is borrowed and goes back, a tapped one stays; typing in a field is not a key', async () => {
  const r = rig();
  r.key('d'); r.key('d', 'keyup');
  assert.equal(r.router.tool(), 'disturb'); // a tap: chosen
  r.key('m');
  await new Promise((go) => setTimeout(go, 380));
  r.key('m', 'keyup');
  assert.equal(r.router.tool(), 'disturb'); // held: borrowed, back to what it was
  r.key('m', 'keydown', { target: { tagName: 'INPUT' } });
  assert.equal(r.router.tool(), 'disturb');
  r.key('m', 'keydown', { metaKey: true });
  assert.equal(r.router.tool(), 'disturb');
});

test('the default follows what can be done: Move where the plate can be dragged, else Disturb; a mode change resets the pick', () => {
  let can = true;
  const r = rig({ canMove: () => can }), seen = [];
  r.router.onTool((t, c) => seen.push([t, c]));
  assert.equal(r.router.tool(), 'move');
  r.router.use('disturb');
  assert.equal(r.router.tool(), 'disturb'); // the user's pick holds…
  r.router.sync();
  assert.equal(r.router.tool(), 'disturb');
  can = false; r.router.sync(); // …until the mode takes Move away
  assert.equal(r.router.use('move'), false);
  r.key('m');
  assert.equal(r.router.tool(), 'disturb');
  can = true; r.router.sync(); // and back: the default again
  assert.equal(r.router.tool(), 'move');
  assert.deepEqual(seen.at(-1), ['move', true]);
});

test('hover is the tool\'s: the cursor comes from its owners only, and leaves when the tool or the pointer goes', async () => {
  const r = rig(), left = [];
  r.router.add({ tool: 'move', prio: 1, claim: () => null, hover: () => 'move', leave: () => left.push('move') });
  r.router.add({ tool: 'disturb', prio: 1, claim: () => null, hover: () => 'hands', leave: () => left.push('hands') });
  r.move();
  assert.equal(r.canvas.dataset.cur, 'move');
  r.router.use('disturb');
  assert.deepEqual(left, ['move']);
  assert.equal(r.canvas.dataset.cur, undefined);
  await new Promise((go) => setTimeout(go, 60));
  r.move();
  assert.equal(r.canvas.dataset.cur, 'hands');
  r.move({ target: {} }); // off the canvas
  assert.equal(r.canvas.dataset.cur, undefined);
});
