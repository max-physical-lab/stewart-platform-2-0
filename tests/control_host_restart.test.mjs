// A host restart (#245, #241): the page's per-host view (the lease, the power card, the windows' status lines) belongs to the
// session that said it. When the line goes away it is forgotten, so a renewal sends no claim on the old holder's word while
// the new host builds, and a new session's hello sets it again from its own message.
import assert from 'node:assert/strict';
import test, { mock } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
import { FakeSocket, sockets } from './control_fakes.mjs';
import { noAsk } from './wire_ask.mjs';
useVerbRows();

install();
Object.defineProperty(document, 'hidden', { value: true, configurable: true }); // frames are handed on as they come (no animation frames here)
globalThis.WebSocket = FakeSocket;
globalThis.location = { protocol: 'http:', host: 'twin' };
const { makeLink } = await import('hwc/control/link.js');
const { makeLease } = await import('hwc/control/lease.js');
const { powerCard } = await import('hwc/control/power.js');
const { makeView } = await import('hwc/control/power/view.js');
const { NO_MACHINE, rowOf } = await import('../web/control/gate/boardstate.js');
const { powerView } = makeView(rowOf, NO_MACHINE); // this machine's board words (gate/boardstate.js)
const { createGate } = await import('hwc/control/gate/gate.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { reasonSlot } = await import('hwc/control/notice/index.js');
const F = (holder, ttl = 5, who = null) => ({ lease: { holder, who, ttl } });
const isClaim = (m) => m.type === 'claim';

test('a host restart: the old holder is forgotten at the line going away; no claim is sent before the new hello', () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  try {
    let t = 0;
    const ticks = [];
    const events = [];
    const lease = makeLease({ who: 'playground', send: (m) => link.send(m), up: () => link.up(), visible: () => true, clock: () => t, every: (fn) => ticks.push(fn) });
    const link = makeLink({ now: () => t,
      onHello: (h) => { events.push('hello'); lease.hello(h); },
      onFrame: (f) => { lease.frame(f); },
      onDown: () => { events.push('down'); lease.forget(); } });
    const a = sockets.at(-1);
    a.open();
    a.say({ type: 'hello', you: 3, leaseRenewS: 1 });
    a.say({ type: 'frame', host: {}, ...F(3) });
    assert.equal(lease.view().mine, true, 'this page drives on the old host');
    a.onclose(); // the host process is killed
    assert.deepEqual(events, ['hello', 'down']);
    assert.equal(lease.view().mine, false, 'the old lease is not this session\'s any more');
    t += 5000; ticks.at(-1)(); // a renewal due while the host is gone: nothing to send, nothing to claim
    mock.timers.tick(1000); // RETRY_MS: the new host's line
    const b = sockets.at(-1);
    assert.notEqual(b, a);
    b.open(); // the new host is building its session: no hello yet
    t += 5000; ticks.at(-1)(); // the renewal timer runs during the build: the old holder's word must not claim the lease
    assert.deepEqual(b.sent.filter(isClaim).map(noAsk), [], 'no claim before the new host says hello');
    b.say({ type: 'hello', you: 1, leaseRenewS: 1 });
    b.say({ type: 'frame', host: {}, ...F(null, null) });
    assert.equal(lease.view().free, true, 'the new host has no holder: the chip says so');
    assert.deepEqual(events, ['hello', 'down', 'hello']);
  } finally {
    mock.timers.reset();
  }
});

test('the power card: a host restart clears the state the old session showed until the new host\'s frame says it', () => {
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
  const sent = [];
  const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: () => null }));
  const card = powerCard(desk, (m) => sent.push(m), { ...POWER_RIG, clock: () => 0, later: () => 0, gate });
  const word = () => card.root.querySelector('.pword').textContent;
  const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
  // a live frame, then the frame on show (the page samples each frame after its frame: its status words come from update)
  const show = (state) => {
    card.frame({ host: { power: P(state) }, power_can: null });
    card.update({ status: powerView(P(state)), progress: null, dist: null, deg: null });
  };
  card.hello({ powerWords: {} });
  show('on');
  assert.equal(word(), 'on');
  card.forget(); // the line went away
  assert.equal(word(), '–', 'the old session\'s on is not shown');
  assert.equal(card.root.querySelectorAll('.legcell').length, 0, 'nor its drives');
  show('on'); // the same state again, from the new host: shown (the card does not skip it as unchanged)
  assert.equal(word(), 'on');
  card.forget();
  show('off');
  assert.equal(word(), 'off');
});

test('the Script card: a refusal of the old session is forgotten at the restart', () => {
  const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: () => null }));
  const card = scriptCard(() => {}, gate, reasonSlot().lane(2, { visible: () => true }));
  card.routines([{ name: 'sway', duration_us: 5e6 }]);
  card.failed('ValueError: the old host');
  assert.match(card.root.textContent, /ValueError: the old host/);
  card.forget();
  assert.doesNotMatch(card.root.textContent, /ValueError/);
});
