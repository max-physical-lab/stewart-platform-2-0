// The page's one in-flight store (web/control/proto/inflight.js, Phase 3a): every command cmd.run sends is `asking` until the host
// shows it (its confirm table entry), refuses it, or its wait lapses (policy.js). Table-driven over the confirm table: each command goes
// through every outcome on a fake clock, and a re-press of a command still asking is not sent twice.
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { endWord, makeInflight, inflight } from '../web/control/proto/inflight.js';
import { CONFIRM, askKey, confirmOf, keyOf } from '../web/control/proto/confirm.js';
import { STOPPED as STOPPED_STATES } from '../web/control/gate/powerstate.js';
import { policy } from '../web/control/policy.js';
import { makeStopCues } from '../web/control/stopcue.js';
import { cmd } from '../web/control/proto/cmd.js';
import { useVerbRows } from './control_rows.mjs';
import { fakeClock } from './control_fakes.mjs';

// a clock the test moves by hand: a timer fires when the clock passes its time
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
  'power.motor': { values: { state: 'on' }, shows: { host: { power: { motor: 'on' } } }, notYet: { host: { power: { motor: 'off' } } } },
  park: { values: {}, shows: { host: { mode: 'move', power: { state: 'on' } } }, notYet: { host: { mode: 'idle', power: { state: 'on' } } } },
  'power.reboot': { values: { leg: 2 }, shows: { power_can: { reboot: { legs: [3] } } }, notYet: { power_can: { reboot: { legs: [2] } } } },
  'claim.take': { values: { who: 'playground', you: 3 }, shows: { lease: { holder: 3, who: 'playground' } }, notYet: { lease: { holder: 7, who: 'playground' } } },
  claim: { values: { who: 'playground' } },
  stream: { values: { target: [0, 0, 30, 0, 0, 0] } },
  ranges: { values: { pose: [0, 0, 30, 0, 0, 0], box: [] } },
  'cal.status': { values: {} },
  'cal.job': { values: {} },
  'cal.history': { values: { limit: 50 } },
  'cal.vision': { values: { since: 3 } },
  'power.stop': { values: {}, shows: { host: { power: { state: 'stopped' } } }, notYet: { host: { power: { state: 'on' } } } },
  'calrun.job.stop': { values: {} }, // by: 'reply' (the host's answer to the Stop: its job view; panel.js reply)
  'cal.diff': { values: { a: 1, b: 2 } },
  'cal.vision.measure': { values: {} },
  'cal.vision.tau': { values: {} },
  'sim.preview': { values: { shot: [1, 2] } },
  'routines.compile': { values: { gen: 'sweep', params: {}, req: 1 } }, // by: 'reply' (the host's compiled, superseded or interrupted: web/control/script/compileloop.js message)
  'routines.get': { values: { name: 'wobble' } },
  'routines.save': { values: { name: 'wobble', compiled: 'a' } },
  'routines.delete': { values: { name: 'wobble' } },
  'fan.set': { values: { level: 0.5 } }, // by: 'reply' (the G474's answer, a `fan` message: web/control/panels/fan.js reply)
  'fan.get': { values: {} },
  'light.set': { values: { level: 0.5 } }, // by: 'reply' (a `light` message: the same card)
  'light.get': { values: {} },
};

test('every command the confirm table names has a case here, and the table names only real outcomes', () => {
  for (const key of Object.keys(CONFIRM)) assert.ok(CASE[key], `${key}: a case for it`);
  for (const [key, c] of Object.entries(CONFIRM)) {
    assert.ok(['frame', 'reply', 'none'].includes(c.by), `${key}: by`);
    assert.ok(Object.keys(policy.inflight).includes(c.timeout), `${key}: timeout names a policy entry`);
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
    const [type, action] = split(key);
    const ask = askKey(type, action, CASE[key].values); // the key the page asks under (a reboot's leg included)
    s.begin(ask, CASE[key].values);
    assert.equal(s.refuse(type, action, CASE[key].values, s.get(ask).ask), true, `${key}: the refusal ends it`);
    assert.equal(s.get(ask).state, 'refused', key);
    assert.equal(s.askedValues(ask), null, `${key}: a refused command shows nothing of its own`);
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
    assert.equal(again, !!CONFIRM[key].rearm && !CONFIRM[key].stop, `${key}: the same command again (a Stop collapses within stopRepeat: its own test)`);
  }
  const s = makeInflight(fakeClock());
  s.begin('mode', { mode: 'move' });
  assert.equal(s.begin('mode', { mode: 'stream' }), true, 'another value of the same command is a new command');
});

test('subscribers hear each change of a command (begin, shown, refused, timeout, drop)', () => {
  const clk = fakeClock(), s = makeInflight(clk), heard = [];
  const off = s.on((key, e) => heard.push([key, e?.state ?? null]));
  s.begin('mode', { mode: 'move' }); s.frame({ host: { mode: 'move' } });
  s.begin('mode', { mode: 'idle' }); s.refuse('mode', null, {}, s.get('mode').ask);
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
  const r = makeRefusals({ windows: new Map(), fallback() {}, mode: () => 'idle' }); // no window: the Now panel
  inflight.clear();
  let sent = null;
  cmd.run((m) => { sent = m; }, 'sim', 'pause', { on: true });
  assert.equal(inflight.get('sim.pause').state, 'asking');
  r.refused({ re: 'sim', action: 'pause', ask: sent.ask, message: 'the simulation is paused: Resume first' }); // the host echoes the ask
  assert.equal(inflight.get('sim.pause').state, 'refused');
});

test('the waits, pinned: 2 s for a command a frame shows (as the page always lapsed it); 120 s for a Go or a Run, which plan 5–27 s first', () => {
  assert.equal(policy.inflight.ask, 2000);
  assert.equal(policy.inflight.planning, 120000);
  assert.equal(policy.inflight.reboot, 27000, 'a Reboot waits for the leg to boot: the host gives a leg 25 s (recover.py TIMEOUT), the page 2 s more (policy.js)');
  assert.equal(confirmOf('power.reboot').timeout, 'reboot');
  assert.equal(confirmOf('move').timeout, 'planning', 'a Go waits for its planned reply, not the 2 s lapse');
  assert.equal(confirmOf('script').timeout, 'planning', 'a Run waits for the frame that shows it, through its certification');
  assert.equal(confirmOf('sim.pause').timeout, 'ask');
});

// Stop and E-stop repeat (rearm) but a burst of presses is one: a repeat is collapsed only while the previous identical one is unanswered
// and younger than policy.inflight.stopRepeat; after that, or once answered or refused, it is sent. No other command's state blocks it.
test('a burst of Stop presses (50 within 100 ms) sends once; a press at stopRepeat is sent again', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  let sent = 0;
  for (let i = 0; i < 50; i++) { clk.advance(i === 0 ? 0 : 2); if (s.begin('stopScript', {})) sent++; }
  assert.equal(sent, 1, '50 presses in 100 ms: one send');
  clk.advance(policy.inflight.stopRepeat - 1 - clk.now()); // the first press was at 0
  assert.equal(s.begin('stopScript', {}), false, 'one ms before stopRepeat from the sent press: collapsed');
  clk.advance(1);
  assert.equal(s.begin('stopScript', {}), true, 'at stopRepeat: sent again (the host brakes again)');
});

test('stopRepeat is 250 ms: a Stop 300 ms after the sent one is sent; a Stop answered before the next press is sent at once', () => {
  assert.equal(policy.inflight.stopRepeat, 250, 'the window a burst collapses in (policy.js): 250 ms');
  const clk = fakeClock(), s = makeInflight(clk);
  assert.equal(s.begin('stopScript', {}), true);
  clk.advance(300);
  assert.equal(s.begin('stopScript', {}), true, '300 ms after a sent Stop still asking: a deliberate second press, sent');
  s.resolve('stopScript', 'shown'); // the host answered
  assert.equal(s.begin('stopScript', {}), true, 'answered: the next press at once is sent (the collapse needs an unanswered press)');
});

test('Stop and E-stop are independent: each repeat window is its own', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  assert.equal(s.begin('stopScript', {}), true);
  assert.equal(s.begin('power.stop', {}), true, 'E-stop is not blocked by a Stop asking');
  assert.equal(s.begin('power.stop', {}), false, 'an E-stop repeat within its window collapses');
  s.resolve('stopScript', 'shown');
  assert.equal(s.begin('stopScript', {}), true, 'a Stop is not blocked by an E-stop asking');
});

test('a Stop is never blocked by another command asking (a Run, a move, a mode change)', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('script', { name: 'sway' }); s.begin('move', { target: [0, 0, 0, 0, 0, 0], speed: 1 }); s.begin('mode', { mode: 'move' });
  assert.equal(s.begin('stopScript', {}), true, 'Stop while Run, Go and the mode ask: sent');
  assert.equal(s.begin('power.stop', {}), true, 'E-stop while they ask: sent');
});

test('a refusal ends a Stop wait, so the next press sends at once (no collapse by a refused one)', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  assert.equal(s.begin('stopScript', {}), true);
  clk.advance(10);
  assert.equal(s.refuse('stopScript', null, {}, s.get('stopScript').ask), true);
  assert.equal(s.begin('stopScript', {}), true, 'refused: the next press is sent');
  clk.advance(5);
  s.reply('power.stop'); // not asking: a reply ends nothing
  s.resolve('stopScript', 'shown');
  assert.equal(s.begin('stopScript', {}), true, 'answered: the next press is sent');
});

test('policy.inflight.reboot outlasts the host\'s give-up (recover.py TIMEOUT, tests/host_timeouts.json): the host answers before the page gives up', () => {
  // the page counts from its send, the host from the receipt (later): a page wait equal to the host's TIMEOUT could lapse just before the
  // host's give-up arrives. The page waits longer, by a margin for the link's transit (2 s).
  const { recover_timeout_ms } = JSON.parse(readFileSync(new URL('./host_timeouts.json', import.meta.url), 'utf8'));
  assert.ok(policy.inflight.reboot > recover_timeout_ms, `reboot ${policy.inflight.reboot} ms must exceed the host's ${recover_timeout_ms} ms give-up`);
  assert.ok(policy.inflight.reboot - recover_timeout_ms <= 5000, 'and by a margin, not a guess: at most 5 s more');
});

test('calrun.job.stop has a page sender (the Calibrate card\'s Stop) and its confirm entry: a Stop, confirmed by the host\'s reply', () => {
  assert.equal(CONFIRM['calrun.job.stop']?.stop, true, 'a Stop');
  assert.equal(CONFIRM['calrun.job.stop'].by, 'reply', 'shown by the host\'s reply');
  assert.equal(CONFIRM['calrun.job.stop'].rearm, true, 're-armed on a repeat (a Stop is sent again)');
  const walk = (d) => readdirSync(d).flatMap((n) => (statSync(`${d}/${n}`).isDirectory() ? walk(`${d}/${n}`) : n.endsWith('.js') ? [`${d}/${n}`] : []));
  const root = new URL('../web/control', import.meta.url).pathname;
  const senders = walk(root).filter((p) => /cmd\.run\(\s*send,\s*'calrun',\s*'job\.stop'/.test(readFileSync(p, 'utf8')));
  assert.deepEqual(senders.map((p) => p.slice(root.length + 1)), ['calibrate/job.js'], 'the Calibrate card sends it');
});

test('reconnect (clear) during an unanswered Stop keeps it as a timeout (its cue persists); another ask is dropped', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  const seen = [];
  s.on((key, c) => seen.push([key, c?.state ?? null]));
  s.begin('power.stop', {});
  s.begin('stopScript', {});
  s.begin('sim.pause', { on: true });
  clk.advance(100);
  s.clear();
  assert.equal(s.get('power.stop').state, 'timeout', 'the unanswered E-stop: a timeout, not gone (the operator is told it is unconfirmed)');
  assert.equal(s.get('stopScript').state, 'timeout', 'the unanswered Stop: a timeout');
  assert.equal(s.get('sim.pause'), null, 'a non-stop ask is dropped (no outcome)');
  assert.ok(seen.some(([k, st]) => k === 'power.stop' && st === 'timeout'), 'the subscribers hear the timeout');
});

test('after a reconnect the unanswered Stop is cleared by a frame that shows the machine stopped (the late-shown branch)', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('power.stop', {});
  clk.advance(100);
  s.clear();
  s.frame({ host: { power: { state: 'on' } } });
  assert.equal(s.get('power.stop').state, 'timeout', 'a frame still on: not shown');
  s.frame({ host: { power: { state: 'stopped' } } });
  assert.equal(s.get('power.stop').state, 'shown', 'the stopped frame shows it: the cue clears');
});

test('a Stop the frame shows after its wait lapsed is shown late: the page says so (the cue clears), and a frame before the press does not', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('power.stop', {});
  clk.advance(policy.inflight.ask + 1);
  assert.equal(s.get('power.stop').state, 'timeout', 'the ask wait lapsed');
  s.arrive?.(null);
  const late = { host: { power: { state: 'stopped' } } };
  s.frame(late); // no stamp (a test's frame): a new frame, so it shows the stop
  assert.equal(s.get('power.stop').state, 'shown', 'a frame that shows the stop after the lapse: shown');
  const again = makeInflight(clk);
  again.begin('stopScript', {});
  clk.advance(policy.inflight.ask + 1);
  assert.equal(again.get('stopScript').state, 'timeout');
  again.frame({ host: { script: { name: 'sway', elapsed: 1, T: 10 } } });
  assert.equal(again.get('stopScript').state, 'timeout', 'a frame that still shows the script running shows nothing');
});

test('a Stop whose certification the frame shows winding down waits up to the planning wait from its press, not the ask wait', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('stopScript', {});
  clk.advance(100);
  s.frame({ host: { script: null, certifying: { kind: 'script', name: 'sway' } } });
  clk.advance(policy.inflight.ask + 1000);
  assert.equal(s.get('stopScript').state, 'asking', 'past the ask wait, but the wind-down is shown: still asking');
  clk.advance(policy.inflight.planning - policy.inflight.ask - 1000 - 100 - 1);
  assert.equal(s.get('stopScript').state, 'asking', 'one ms before the planning wait from the press');
  clk.advance(1);
  assert.equal(s.get('stopScript').state, 'timeout', 'at the planning wait from the press: the lapse');
});

test('a Stop waiting on a wind-down is confirmed by the frame that no longer shows the certification', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('power.stop', {});
  s.frame({ host: { power: { state: 'on' }, certifying: { kind: 'move' } } });
  assert.equal(s.get('power.stop').state, 'asking', 'a frame still on: not shown');
  s.frame({ host: { power: { state: 'stopped' }, certifying: null } });
  assert.equal(s.get('power.stop').state, 'shown');
});

test('an E-stop is not shown by a frame that shows the drives enabling (on or enabling is not stopped)', () => {
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('power.stop', {});
  s.frame({ host: { power: { state: 'enabling' } } });
  assert.equal(s.get('power.stop').state, 'asking', 'enabling: not stopped');
  s.frame({ host: { power: { state: 'stopped' } } });
  assert.equal(s.get('power.stop').state, 'shown');
});

// Round 3 (reviewer the stop-cue review, step 5): the E-stop's unanswered cue clears when a frame shows the machine stopped, whatever the entry
// state (asking | timeout | refused). "Stopped" is the host's own set: powerrules STATES enable guard ("off", "stopped"), the states a
// machine stops in; a transitional state (enabling, clearing, booting) is not stopped.
test('E-stop: a frame showing the machine stopped confirms the Stop from timeout and from refused (the cue clears)', () => {
  const clk = fakeClock();
  const I = makeInflight(clk);
  const stopped = (state) => ({ host: { power: { state } } });
  const cue = [];
  I.on((key, c) => { if (key === 'power.stop') cue.push(c?.state); });
  I.arrive({ host: { power: { state: 'on' } } });
  I.begin('power.stop', {}, 1);
  clk.advance(policy.inflight.ask + 1);
  assert.equal(I.get('power.stop').state, 'timeout', 'no answer past the ask wait: the cue is set');
  I.begin('power.stop', {}, 2);
  I.refuse('power', 'stop', {}, 2);
  assert.equal(I.get('power.stop').state, 'refused', 'the re-press is refused: the entry is refused');
  I.frame(I.arrive(stopped('stopped')));
  assert.equal(I.get('power.stop').state, 'shown', 'a frame showing the machine stopped confirms the Stop from refused');
  assert.equal(cue.at(-1), 'shown', 'the subscriber (the cue) hears shown last: it clears');
});

test('E-stop: "stopped" is the host set (off, stopped); transitional states do not confirm a Stop', () => {
  for (const [state, confirms] of [['off', true], ['stopped', true], ['enabling', false], ['clearing', false], ['booting', false], ['on', false]]) {
    const clk = fakeClock();
    const I = makeInflight(clk);
    I.begin('power.stop', {}, 1);
    clk.advance(policy.inflight.ask + 1);
    I.frame(I.arrive({ host: { power: { state } } }));
    assert.equal(I.get('power.stop').state === 'shown', confirms, `state ${state}`);
  }
});

// Round 4 (F1): the stopped set is pinned to its two sources. The host's enable guard (host/safety/powerrules.py STATES, "enable") is
// off/stopped; fault is added on purpose: the firmware's STOP on a fault keeps the state fault and brakes (fw_power.c), so it is stopped.
// Every name must be a firmware state (fw_core.h fw_state); the host guard is a subset; "fault" is the only extra, by decision.
test('the stopped states are the host\'s enable guard plus fault (a deliberate, pinned decision), all firmware states', () => {
  const root = new URL('../', import.meta.url);
  const rules = readFileSync(new URL('host/safety/powerrules.py', root), 'utf8');
  const enable = rules.match(/"enable": \(([^)]*)\)/);
  assert.ok(enable, 'the host\'s enable guard is in powerrules.py');
  const hostStopped = [...enable[1].matchAll(/"([a-z]+)"/g)].map((m) => m[1]);
  const fw = readFileSync(new URL('firmware/g474/core/fw_core.h', root), 'utf8');
  const enumm = fw.match(/typedef enum \{ (FW_BOOTING[^}]*) \} fw_state;/);
  assert.ok(enumm, 'the firmware state enum is in fw_core.h');
  const fwStates = enumm[1].split(',').map((s) => s.trim().replace(/^FW_/, '').toLowerCase());
  for (const s of STOPPED_STATES) assert.ok(fwStates.includes(s), `${s} is a firmware state`);
  assert.deepEqual(hostStopped.filter((s) => !STOPPED_STATES.includes(s)), [], 'the host guard is inside the stopped set');
  assert.deepEqual(STOPPED_STATES.filter((s) => !hostStopped.includes(s)), ['fault'], 'fault is the one extra, by decision');
  const power = readFileSync(new URL('firmware/g474/core/fw_power.c', root), 'utf8');
  // a Stop is taken from fault (stop_from) and every Stop brakes (power_stop), so a Stop from fault brakes
  assert.match(power, /static bool stop_from\([^)]*\) \{[^}]*s == FW_FAULT/, 'the firmware takes a Stop from fault (the basis of the decision)');
  // the body of power_stop, up to its closing brace at column 0 (a fixed character window broke when the body grew, #276)
  const stopBody = power.match(/static bool power_stop\([^)]*\) \{([\s\S]*?)\n\}/)?.[1] ?? '';
  assert.match(stopBody, /f->braked = true;/, 'every Stop the firmware takes brakes (power_stop sets braked)');
  assert.match(power, /FW_POWER_STOP && stop_from\(f, s\)\) return power_stop\(/, 'fw_power routes a Stop through stop_from to power_stop');
});

test('a post-press frame in a transitional state keeps an unanswered Stop; fault, off and stopped answer it', () => {
  for (const [state, answered] of [['enabling', false], ['on', false], ['clearing', false], ['booting', false], ['fault', true], ['off', true], ['stopped', true]]) {
    const clk = fakeClock();
    const I = makeInflight(clk);
    I.begin('power.stop', {}, 1);
    clk.advance(policy.inflight.ask + 1);
    I.frame(I.arrive({ host: { power: { state } } }));
    assert.equal(I.get('power.stop').state === 'shown', answered, `state ${state}`);
  }
});

// F2: every outcome of a Stop that is not shown (its wait lapsed, the host refused it, it was never sent) leaves a sticky cue in its kind's
// words. A re-press keeps it; a shown answer clears it; a refusal never clears a cue that already stands.
const STOP_KINDS = [['power.stop', 'power', 'stop', { host: { power: { state: 'off' } } }], ['stopScript', 'stopScript', null, { host: { script: null } }]];
const KIND_WORD = { 'power.stop': 'E-stop', stopScript: 'Script Stop' };
function stopRig() {
  const clk = fakeClock();
  const I = makeInflight(clk);
  return { clk, I, cues: makeStopCues(I) };
}
function pressStop(I, key, ask) { assert.equal(I.begin(key, {}, ask), true, `${key}: the press is asked`); }
const OUTCOMES = {
  timeout: { run: (r, key, type, action) => r.clk.advance(policy.inflight.ask + 1), text: (k) => `${KIND_WORD[k]}: sent — no answer from the host` },
  refused: { run: (r, key, type, action, ask) => assert.equal(r.I.refuse(type, action, {}, ask, 'the host is busy'), true), text: (k) => `${KIND_WORD[k]} refused: the host is busy` },
  dropped: { run: (r, key) => r.I.drop(key, 'link down'), text: (k) => `${KIND_WORD[k]} not sent: link down` },
};
for (const [key, type, action, shows] of STOP_KINDS) {
  for (const [outcome, o] of Object.entries(OUTCOMES)) {
    test(`${key} ${outcome}: a sticky cue in its words; a re-press keeps it; a shown answer clears it`, () => {
      const r = stopRig();
      pressStop(r.I, key, 1);
      o.run(r, key, type, action, 1);
      assert.deepEqual(r.cues.list(), [o.text(key)], `${key} ${outcome}: the cue`);
      pressStop(r.I, key, 2);
      assert.deepEqual(r.cues.list(), [o.text(key)], `${key} ${outcome}: the re-press (still asking) keeps the cue`);
      r.I.frame(r.I.arrive(structuredClone(shows)));
      assert.deepEqual(r.cues.list(), [], `${key} ${outcome}: a shown answer clears it`);
    });
  }
}

test('a refusal never clears a cue that already stands: a re-press refused after a lapse replaces the words, the cue stays', () => {
  const r = stopRig();
  pressStop(r.I, 'power.stop', 1);
  r.clk.advance(policy.inflight.ask + 1);
  assert.equal(r.cues.list().length, 1, 'the lapse sets the cue');
  pressStop(r.I, 'power.stop', 2);
  assert.equal(r.I.refuse('power', 'stop', {}, 2, 'state_not_allowed'), true);
  assert.deepEqual(r.cues.list(), ['E-stop refused: state_not_allowed'], 'the refusal is in the cue: the stop is still unconfirmed');
});

test('a Stop refused with no reason still says it is refused (no empty words)', () => {
  const r = stopRig();
  pressStop(r.I, 'power.stop', 1);
  r.I.refuse('power', 'stop', {}, 1);
  assert.deepEqual(r.cues.list(), ['E-stop refused: no reason given']);
});

test('a stopScript frame without host says nothing about the script: the ask stays, no cue is cleared', () => {
  const r = stopRig();
  pressStop(r.I, 'stopScript', 1);
  r.I.frame(r.I.arrive({}));
  assert.equal(r.I.get('stopScript').state, 'asking', 'no info: still asking');
  r.clk.advance(policy.inflight.ask + 1);
  assert.equal(r.I.get('stopScript').state, 'timeout');
});

test('endWord ignores a dropped Stop: nothing to say for it (the next outcome of the same control is the one said)', () => {
  const I = inflight;
  assert.equal(I.begin('power.stop', {}, 9001), true);
  I.drop('power.stop', 'link down');
  assert.equal(I.get('power.stop').state, 'dropped', 'a Stop not sent stays an entry with its reason');
  assert.equal(endWord('power.stop'), 'done', 'dropped is not refused, timed out or done-said');
  I.drop('power.stop');
});

test('F1 follow-up: a post-press frame in a transitional state answers an unconfirmed E-stop; its cue says so (not "no answer"), a stopped frame clears it', () => {
  const r = stopRig();
  pressStop(r.I, 'power.stop', 1);
  r.I.frame(r.I.arrive({ host: { power: { state: 'enabling' } } }));
  assert.equal(r.I.get('power.stop').answered, 'enabling', 'the answer is recorded on the ask');
  r.clk.advance(policy.inflight.ask + 1);
  assert.deepEqual(r.cues.list(), ['E-stop: answered, not stopped yet (machine: enabling)']);
  r.I.frame(r.I.arrive({ host: { power: { state: 'stopped' } } }));
  assert.deepEqual(r.cues.list(), [], 'the stopped frame clears the cue');
});

// NIT 5: the link down ends every ask now. A Run or a Move (planning wait) is dropped with its reason, so its busy control says it at once;
// a Stop asking ends as a timeout, its cue sticky until a stopped frame (as clear()).
test('link down: a non-Stop ask ends now as dropped with the reason (its busy control says "not sent: link down", no wait for the lapse)', () => {
  const clk = fakeClock();
  const I = inflight; // endWord reads the page's store
  const restore = I.useClock(clk);
  I.drop('script'); I.drop('move');
  assert.equal(I.begin('script', { name: 'sway' }, 1), true);
  assert.equal(I.begin('move', {}, 2), true);
  I.down('link down');
  assert.equal(I.asking('script'), false, 'the Run is no longer asking');
  assert.equal(I.get('script').state, 'dropped');
  assert.equal(I.get('move').why, 'link down', 'the reason is kept');
  assert.equal(endWord('script'), 'not sent: link down', 'the busy control says why, at once');
  clk.advance(policy.inflight.planning + 1);
  assert.equal(I.get('script').state, 'dropped', 'no lapse can change it after the link is down');
  I.drop('script'); I.drop('move'); restore();
});

test('link down: a Stop asking ends as a timeout and its cue is sticky until a stopped frame', () => {
  const clk = fakeClock();
  const I = makeInflight(clk);
  const cues = makeStopCues(I);
  assert.equal(I.begin('power.stop', {}, 1), true);
  I.down('link down');
  assert.equal(I.get('power.stop').state, 'timeout', 'a Stop that was asking ends as a timeout');
  assert.deepEqual(cues.list(), ['E-stop: sent — no answer from the host'], 'its cue stays');
  I.frame(I.arrive({ host: { power: { state: 'off' } } }));
  assert.deepEqual(cues.list(), [], 'a stopped frame clears it');
});
