// The page's one in-flight store (web/control/proto/inflight.js, Phase 3a): every command cmd.run sends is `asking` until the host
// shows it (its confirm table entry), refuses it, or its wait lapses (policy.js). Table-driven over the confirm table: each command goes
// through every outcome on a fake clock, and a re-press of a command still asking is not sent twice.
import assert from 'node:assert/strict';
import test from 'node:test';
import { CONFIRM, confirmOf, keyOf, makeInflight, inflight } from '../web/control/proto/inflight.js';
import { policy } from '../web/control/policy.js';
import { cmd } from '../web/control/proto/cmd.js';
import { useVerbRows } from './control_rows.mjs';

// a clock the test moves by hand: a timer fires when the clock passes its time
function fakeClock() {
  let t = 0;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; },
    advance(ms) { t += ms; for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); } },
  };
}
const split = (key) => { const i = key.indexOf('.'); return i < 0 ? [key, null] : [key.slice(0, i), key.slice(i + 1)]; };

// one case per command the confirm table names: the values the page sends, and a frame that shows it (by: 'frame')
const CASE = {
  mode: { values: { mode: 'move' }, shows: { host: { mode: 'move' } }, notYet: { host: { mode: 'idle' } } },
  'sim.pause': { values: { on: true }, shows: { paused: true }, notYet: { paused: false } },
  'sim.timescale': { values: { k: 0.5 }, shows: { k: 0.5 }, notYet: { k: 1 } },
  script: { values: { name: 'sway' }, shows: { host: { script: { name: 'sway', elapsed: 1, T: 10 } } }, notYet: { host: { script: null } } },
  stopScript: { values: {}, shows: { host: { script: null } }, notYet: { host: { script: { name: 'sway', elapsed: 1, T: 10 } } } },
  move: { values: { target: [0, 0, 30, 0, 0, 0], speed: 0.6 } }, // by: 'reply' (the host's planned reply)
  'power.enable': { values: {}, shows: { host: { power: { state: 'enabling' } } }, notYet: { host: { power: { state: 'off' } } } },
  'power.release': { values: {}, shows: { host: { power: { state: 'off' } } }, notYet: { host: { power: { state: 'on' } } } },
  'claim.take': { values: { who: 'playground', you: 3 }, shows: { lease: { holder: 3, who: 'playground' } }, notYet: { lease: { holder: 7, who: 'playground' } } },
  claim: { values: { who: 'playground' } },
  stream: { values: { target: [0, 0, 30, 0, 0, 0] } },
  ranges: { values: { pose: [0, 0, 30, 0, 0, 0], box: [] } },
  'cal.status': { values: {} },
  'cal.job': { values: {} },
  'cal.history': { values: { limit: 50 } },
  'cal.vision': { values: { since: 3 } },
  'power.stop': { values: {} },
  'cal.diff': { values: { a: 1, b: 2 } },
  'cal.vision.measure': { values: {} },
  'cal.vision.tau': { values: {} },
  'sim.preview': { values: { shot: [1, 2] } },
};

test('every command the confirm table names has a case here, and the table names only real outcomes', () => {
  for (const key of Object.keys(CONFIRM)) assert.ok(CASE[key], `${key}: a case for it`);
  for (const [key, c] of Object.entries(CONFIRM)) {
    assert.ok(['frame', 'reply', 'none'].includes(c.by), `${key}: by`);
    assert.ok(['ask', 'planning'].includes(c.timeout), `${key}: timeout names a policy entry`);
    if (c.by === 'frame') assert.equal(typeof c.shown, 'function', `${key}: a frame confirms it`);
  }
  assert.deepEqual(confirmOf('some.unlisted'), { by: 'none', timeout: 'ask' }, 'an unlisted command waits for a refusal or the lapse');
});

test('asking → shown by the frame that shows it (frame) or by the host reply (reply); a frame that does not show it leaves it asking', () => {
  for (const [key, c] of Object.entries(CONFIRM)) {
    if (c.by === 'none') continue;
    const clk = fakeClock(), s = makeInflight(clk), k = CASE[key];
    assert.equal(s.begin(key, k.values), true, `${key}: begins`);
    assert.equal(s.get(key).state, 'asking', `${key}: asking after the send`);
    if (c.by === 'frame') {
      s.frame(k.notYet);
      assert.equal(s.get(key).state, 'asking', `${key}: a frame that does not show it is not its answer`);
      s.frame(k.shows);
    } else s.reply(key);
    assert.equal(s.get(key).state, 'shown', `${key}: shown`);
  }
});

test('a command with no observable confirmation is not confirmed by any frame or reply: it ends by a refusal or the lapse', () => {
  for (const [key, c] of Object.entries(CONFIRM)) {
    if (c.by !== 'none') continue;
    const clk = fakeClock(), s = makeInflight(clk);
    s.begin(key, CASE[key].values);
    s.frame({ host: {} }); s.reply(key);
    assert.equal(s.get(key).state, 'asking', `${key}: no frame or reply confirms it`);
  }
});

test('asking → refused when the host refuses the command (refuse(type, action))', () => {
  for (const key of Object.keys(CONFIRM)) {
    const s = makeInflight(fakeClock());
    s.begin(key, CASE[key].values);
    const [type, action] = split(key);
    assert.equal(s.refuse(type, action), true, `${key}: the refusal ends it`);
    assert.equal(s.get(key).state, 'refused', key);
    assert.equal(s.askedValues(key), null, `${key}: a refused command shows nothing of its own`);
  }
});

test('asking → timeout on the policy wait of its command (fake clock): the shown value reverts at the lapse', () => {
  for (const key of Object.keys(CONFIRM)) {
    const clk = fakeClock(), s = makeInflight(clk), ms = policy.inflight[confirmOf(key).timeout];
    s.begin(key, CASE[key].values);
    clk.advance(ms - 1);
    assert.equal(s.get(key).state, 'asking', `${key}: still asking one ms before the lapse`);
    clk.advance(1);
    assert.equal(s.get(key).state, 'timeout', `${key}: lapsed at ${ms} ms`);
    assert.equal(s.askedValues(key), null, `${key}: the page shows the host's again`);
  }
});

test('a re-press of a command still asking is a no-op (begin → false), unless the command declares rearm', () => {
  for (const key of Object.keys(CONFIRM)) {
    const s = makeInflight(fakeClock());
    s.begin(key, CASE[key].values);
    const again = s.begin(key, CASE[key].values);
    assert.equal(again, !!CONFIRM[key].rearm, `${key}: the same command again`);
  }
  const s = makeInflight(fakeClock());
  s.begin('mode', { mode: 'move' });
  assert.equal(s.begin('mode', { mode: 'stream' }), true, 'another value of the same command is a new command');
});

test('subscribers hear each change of a command (begin, shown, refused, timeout, drop)', () => {
  const clk = fakeClock(), s = makeInflight(clk), heard = [];
  const off = s.on((key, e) => heard.push([key, e?.state ?? null]));
  s.begin('mode', { mode: 'move' }); s.frame({ host: { mode: 'move' } });
  s.begin('mode', { mode: 'idle' }); s.refuse('mode');
  s.begin('sim.pause', { on: true }); clk.advance(policy.inflight.ask);
  s.begin('move', {}); s.drop('move');
  off();
  s.begin('claim', {});
  assert.deepEqual(heard, [['mode', 'asking'], ['mode', 'shown'], ['mode', 'asking'], ['mode', 'refused'],
    ['sim.pause', 'asking'], ['sim.pause', 'timeout'], ['move', 'asking'], ['move', null]]);
});

test('cmd.run: one press sends once; a second press while it asks is not sent; a send that throws leaves nothing asking', () => {
  useVerbRows();
  const clk = fakeClock();
  const restore = inflight.useClock(clk);
  try {
    const sent = [];
    const send = (m) => sent.push(m);
    cmd.run(send, 'mode', null, { mode: 'move' });
    assert.equal(cmd.run(send, 'mode', null, { mode: 'move' }), false, 'a second press: not sent');
    assert.equal(sent.length, 1);
    cmd.run(send, 'claim', null, { who: 'playground' });
    cmd.run(send, 'claim', null, { who: 'playground' });
    assert.equal(sent.filter((m) => m.type === 'claim').length, 2, 'rearm: the lease renewal is sent each time');
    assert.throws(() => cmd.run(() => { throw new Error('link down'); }, 'sim', 'pause', { on: true }), /link down/);
    assert.equal(inflight.get('sim.pause'), null, 'nothing is left asking: the next press sends');
    assert.equal(cmd.run(send, 'sim', 'pause', { on: true }), true);
  } finally { restore(); }
});

test('the host\'s refusal ends the wait where its words are shown (refusals.js → inflight.refuse)', async () => {
  const { makeRefusals } = await import('../web/control/refusals.js');
  const stub = () => ({ failed() {}, say() {}, alert() {} });
  const r = makeRefusals({ now: { alert() {} }, pose: stub(), move: stub(), script: stub(), catcher: stub(), power: stub(),
    disturbs: stub(), bar: stub(), pause: stub(), mode: () => 'idle' });
  inflight.clear();
  cmd.run(() => {}, 'sim', 'pause', { on: true });
  assert.equal(inflight.get('sim.pause').state, 'asking');
  r.refused({ re: 'sim', action: 'pause', message: 'the simulation is paused: Resume first' });
  assert.equal(inflight.get('sim.pause').state, 'refused');
});

test('the waits, pinned: 2 s for a command a frame shows (as the page always lapsed it); 120 s for a Go or a Run, which plan 5–27 s first', () => {
  assert.equal(policy.inflight.ask, 2000);
  assert.equal(policy.inflight.planning, 120000);
  assert.equal(confirmOf('move').timeout, 'planning', 'a Go waits for its planned reply, not the 2 s lapse');
  assert.equal(confirmOf('script').timeout, 'planning', 'a Run waits for the frame that shows it, through its certification');
  assert.equal(confirmOf('sim.pause').timeout, 'ask');
});
