// The in-flight store's per-value asks and the same-name Run (web/control/proto/inflight.js), on a fake clock: a reboot is asked per leg
// (two legs confirm and are refused on their own; a refusal, with no leg on the wire, ends the oldest asking leg); a Run of the name a
// run already has is confirmed only by the run that began after the press (its elapsed fits the time since the press); endWord never
// reads an entry still asking.
import assert from 'node:assert/strict';
import test from 'node:test';
import { endWord, inflight, makeInflight } from '../web/control/proto/inflight.js';
import { askKey, confirmOf } from '../web/control/proto/confirm.js';
import { hostRefusal } from './host_refusals.mjs';

function fakeClock() {
  let t = 0;
  const timers = [];
  return {
    now: () => t,
    after: (ms, fn) => { const x = { at: t + ms, fn, live: true }; timers.push(x); return () => { x.live = false; }; },
    advance(ms) { t += ms; for (const x of timers) if (x.live && x.at <= t) { x.live = false; x.fn(); } },
  };
}
const reboot = (leg, legs) => ({ power_can: { reboot: { legs } } });

test('a reboot is asked per leg: askKey names the leg, and each leg takes the reboot entry', () => {
  assert.equal(askKey('power', 'reboot', { leg: 2 }), 'power.reboot.2');
  assert.equal(askKey('power', 'release', {}), 'power.release', 'a command without a per-value key is keyed as before');
  assert.equal(confirmOf('power.reboot.2').timeout, 'reboot');
  assert.equal(confirmOf('power.reboot.2').by, 'frame');
  assert.equal(confirmOf('power.rebootx').by, 'none', 'a key only a prefix of the base is not a reboot');
});

test('two legs asked at once are confirmed each on its own: a frame shows the leg that left the list, the other still asks', () => {
  const clk = fakeClock();
  const s = makeInflight(clk);
  s.begin(askKey('power', 'reboot', { leg: 1 }), { leg: 1 });
  s.begin(askKey('power', 'reboot', { leg: 2 }), { leg: 2 });
  s.frame(reboot(1, [2]));
  assert.equal(s.get('power.reboot.1').state, 'shown', 'leg 1 left the reboot list: it booted');
  assert.equal(s.get('power.reboot.2').state, 'asking', 'leg 2 is still listed: it asks on');
});

test('a host refusal ends exactly its leg\'s ask, whichever leg was asked first: leg 2 refused while leg 1 still asks', () => {
  const s = makeInflight(fakeClock());
  s.begin('power.reboot.1', { leg: 1 });
  s.begin('power.reboot.2', { leg: 2 });
  s.refuse('power', hostRefusal({ type: 'power', action: 'reboot', leg: 2 }).action, { leg: hostRefusal({ type: 'power', action: 'reboot', leg: 2 }).leg }, s.get('power.reboot.2').ask);
  assert.equal(s.get('power.reboot.2').state, 'refused');
  assert.equal(s.get('power.reboot.1').state, 'asking', 'the older leg is not blamed: it still asks');
});

test('a refusal that names no leg ends no reboot (a wait that names no ask is not guessed at: it lapses)', () => {
  const s = makeInflight(fakeClock());
  s.begin('power.reboot.1', { leg: 1 });
  assert.equal(s.refuse('power', 'reboot'), false);
  assert.equal(s.get('power.reboot.1').state, 'asking');
});

test('a refusal of a command with no per-value key is exact, never a prefix: cal.vision does not end cal.vision.measure', () => {
  const s = makeInflight(fakeClock());
  s.begin('cal.vision.measure', {});
  assert.equal(s.refuse('cal', 'vision'), false, 'cal.vision is not a per-value command');
  assert.equal(s.get('cal.vision.measure').state, 'asking');
});

test('a Run of the name a run already has: only the run that began after the press confirms it (its elapsed fits the time since the press)', () => {
  const clk = fakeClock();
  const s = makeInflight(clk);
  clk.advance(10_000);
  s.frame({ host: { script: { name: 'sway', elapsed: 30, T: 60 } } }); // the live run, before the press
  s.begin('script', { name: 'sway' });
  clk.advance(1000); // one second after the press: the live run is at 31 s, its frame still shows it
  s.frame({ host: { script: { name: 'sway', elapsed: 31, T: 60 } } });
  assert.equal(s.get('script').state, 'asking', 'the live run does not confirm the press');
  clk.advance(500);
  s.frame({ host: { script: { name: 'sway', elapsed: 0.5, T: 60 } } }); // the new run, 0.5 s in: it began after the press
  assert.equal(s.get('script').state, 'shown');
});

test('a refusal of a same-name Run still wins: the wait ends refused and the new run does not turn it shown', () => {
  const clk = fakeClock();
  const s = makeInflight(clk);
  s.frame({ host: { script: { name: 'sway', elapsed: 30, T: 60 } } });
  s.begin('script', { name: 'sway' });
  s.refuse('script', null, {}, s.get('script').ask);
  clk.advance(200);
  s.frame({ host: { script: { name: 'sway', elapsed: 0.2, T: 60 } } });
  assert.equal(s.get('script').state, 'refused');
});

test('endWord reads the last ended command, never one still asking (the asking entry is skipped)', () => {
  inflight.begin('claim.take', {});
  assert.equal(endWord('claim.take'), 'done', 'an entry still asking is not an end: the default stands');
  inflight.resolve('claim.take', 'refused');
  assert.equal(endWord('claim.take'), 'refused');
  inflight.begin('script', {});
  assert.equal(endWord('claim.take', 'script'), 'refused', 'the older refused end stands while the newer ask still asks: the asking one is not an end');
  inflight.drop('claim.take');
  inflight.drop('script');
});
