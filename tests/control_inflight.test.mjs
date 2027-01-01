// This machine's confirmation table (web/control/plan.js CONFIRM_TABLE) in the in-flight store, and the host and firmware facts the
// page relies on. The store's own rules are tested in hw-console (tests/control_inflight*.test.mjs).
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { makeInflight } from 'hwc/control/proto/inflight.js';
import { confirmOf } from 'hwc/control/proto/confirm.js';
import { CONFIRM_TABLE as CONFIRM } from '../web/control/plan.js';
import { STOPPED as STOPPED_STATES } from 'hwc/control/gate/powerstate.js';
import { policy } from 'hwc/control/policy.js';
import './control_rows.mjs'; // sets this machine's table
import { fakeClock } from './control_fakes.mjs';

// one case per command the confirm table names: the values the page sends, and a frame that shows it (by: 'frame')
const CASE = {
  mode: { values: { mode: 'move' }, shows: { host: { mode: 'move' } }, notYet: { host: { mode: 'idle' } } },
  'sim.pause': { values: { on: true }, shows: { paused: true }, notYet: { paused: false } },
  'sim.timescale': { values: { k: 0.5 }, shows: { k: 0.5 }, notYet: { k: 1 } },
  script: { values: { name: 'sway' }, shows: { host: { script: { name: 'sway', elapsed: 1, T: 10 } } }, notYet: { host: { script: null } } },
  stopScript: { values: {}, shows: { host: { script: null } }, notYet: { host: { script: { name: 'sway', elapsed: 1, T: 10 } } } },
  move: { values: { target: [0, 0, 30, 0, 0, 0], speed: 0.6 } }, // by: 'reply' (the host's planned reply)
  job: { values: { list: 10 } }, // by: 'reply' (the host's records)
  'power.enable': { values: {}, shows: { host: { power: { state: 'enabling' } } }, notYet: { host: { power: { state: 'off' } } } },
  'power.release': { values: {}, shows: { host: { power: { state: 'off' } } }, notYet: { host: { power: { state: 'on' } } } },
  'power.motor': { values: { state: 'on' }, shows: { host: { power: { motor: 'on' } } }, notYet: { host: { power: { motor: 'off' } } } },
  park: { values: {}, shows: { host: { mode: 'move', power: { state: 'on' } } }, notYet: { host: { mode: 'idle', power: { state: 'on' } } } },
  'claim.take': { values: { who: 'playground', you: 3 }, shows: { lease: { holder: 3, who: 'playground' } }, notYet: { lease: { holder: 7, who: 'playground' } } },
  claim: { values: { who: 'playground' } },
  stream: { values: { target: [0, 0, 30, 0, 0, 0] } },
  ranges: { values: { pose: [0, 0, 30, 0, 0, 0], box: [] } },
  'power.stop': { values: {} }, // the board's reply identifies the Stop
  'calrun.job.stop': { values: {}, shows: { host: { recalibrate: { running: false } } }, notYet: { host: { recalibrate: { running: true } } } }, // by: 'frame' (a job view no longer running: web/control/proto/confirm.js)
  'sim.preview': { values: { shot: [1, 2] } },
  'routines.compile': { values: { gen: 'sweep', params: {}, req: 1 } }, // by: 'reply' (the host's compiled, superseded or interrupted: web/control/script/compileloop.js message)
  'routines.get': { values: { name: 'wobble' } },
  'routines.save': { values: { name: 'wobble', compiled: 'a' } },
  'routines.delete': { values: { name: 'wobble' } },
  'fan.set': { values: { level: 0.5 } }, // by: 'reply' (the G474's answer, a `fan` message: web/control/panels/fan.js reply)
  'fan.get': { values: {} },
  'light.set': { values: { level: 0.5 } }, // by: 'reply' (a `light` message: the same card)
  'light.get': { values: {} },
  'calrun.recalibrate': { values: {} }, // by: 'reply' (the host's answer to the Calibrate, its job view: web/control/proto/confirm.js)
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
    } else s.reply(key, s.get(key).ask);
    assert.equal(s.get(key).state, 'shown', `${key}: shown`);
  }
});

test('the waits, pinned: 2 s for a command a frame shows (as the page always lapsed it); 120 s for a Go or a Run, which plan 5–27 s first', () => {
  assert.equal(policy.inflight.ask, 2000);
  assert.equal(policy.inflight.planning, 120000);
  assert.equal(confirmOf('move').timeout, 'planning', 'a Go waits for its planned reply, not the 2 s lapse');
  assert.equal(confirmOf('script').timeout, 'planning', 'a Run waits for the frame that shows it, through its certification');
  assert.equal(confirmOf('sim.pause').timeout, 'ask');
  assert.equal(CONFIRM.claim.rearm && CONFIRM.stream.rearm, true, 'the lease renewal and a drag are sent again');
});

test('calrun.job.stop has a page sender (the Machine window\'s Stop) and its confirm entry: a Stop, shown by a frame whose job is no longer running', () => {
  assert.equal(CONFIRM['calrun.job.stop']?.stop, true, 'a Stop');
  assert.equal(CONFIRM['calrun.job.stop'].by, 'frame', 'shown by the frame that says the job stopped');
  assert.equal(CONFIRM['calrun.job.stop'].rearm, true, 're-armed on a repeat (a Stop is sent again)');
  const clk = fakeClock(), s = makeInflight(clk);
  s.begin('calrun.job.stop', {});
  s.frame({ host: {} });
  assert.equal(s.get('calrun.job.stop').state, 'asking', 'a frame with no job view says nothing');
  s.frame({ host: { recalibrate: { running: true } } });
  assert.equal(s.get('calrun.job.stop').state, 'asking', 'a frame whose job still runs is not its answer');
  clk.advance(policy.inflight.ask + 1);
  s.frame({ host: { recalibrate: { running: true } } });
  assert.equal(s.get('calrun.job.stop').state, 'timeout', 'the wait lapsed while the job still runs');
  s.frame({ host: { recalibrate: { running: false } } });
  assert.equal(s.get('calrun.job.stop').state, 'shown', 'a late frame whose job is down still shows the Stop');
  const walk = (d) => readdirSync(d).flatMap((n) => (statSync(`${d}/${n}`).isDirectory() ? walk(`${d}/${n}`) : n.endsWith('.js') ? [`${d}/${n}`] : []));
  const root = new URL('../web/control', import.meta.url).pathname;
  const senders = walk(root).filter((p) => /cmd\.run\(\s*send,\s*'calrun',\s*'job\.stop'/.test(readFileSync(p, 'utf8')));
  assert.deepEqual(senders.map((p) => p.slice(root.length + 1)), ['power/recovery.js'], 'the Machine window\'s Calibrate sends it');
});

// Round 4 (F1): the stopped set is pinned to its source, the host's enable guard (host/safety/powerrules.py STATES, "enable"): off,
// stopped and fault (#953: a fault holds where the plate stands and Enable resumes it; the firmware's STOP on a fault brakes, fw_power.c).
// Every name must be a firmware state (fw_core.h fw_state).
test('the stopped states are the host\'s enable guard, all firmware states', () => {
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
  assert.deepEqual([...STOPPED_STATES].sort(), [...hostStopped].sort(), 'the stopped set is the host guard');
  const power = readFileSync(new URL('firmware/g474/core/fw_power.c', root), 'utf8');
  // a Stop is taken from fault (stop_from) and every Stop brakes (power_stop), so a fault the user Stops is braked
  assert.match(power, /static bool stop_from\([^)]*\) \{[^}]*s == FW_FAULT/, 'the firmware takes a Stop from fault (the basis of the decision)');
  // the body of power_stop, up to its closing brace at column 0 (a fixed character window broke when the body grew, #276)
  const stopBody = power.match(/static bool power_stop\([^)]*\) \{([\s\S]*?)\n\}/)?.[1] ?? '';
  assert.match(stopBody, /f->braked = true;/, 'every Stop the firmware takes brakes (power_stop sets braked)');
  assert.match(power, /FW_POWER_STOP && stop_from\(f, s\)\) return power_stop\(/, 'fw_power routes a Stop through stop_from to power_stop');
});
