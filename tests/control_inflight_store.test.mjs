import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// This machine's confirmation table (web/control/plan.js) where a frame could confirm too early: a finished run of the same script, a
// mode still certifying, a float timescale.
import assert from 'node:assert/strict';
import test, { beforeEach } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight, makeInflight } from 'hwc/control/proto/inflight.js';
import { policy } from 'hwc/control/policy.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { fakeClock } from './control_fakes.mjs';

install();
useVerbRows();
const CLK = fakeClock();
inflight.useClock(CLK);
beforeEach(() => inflight.clear());
const { scriptCard } = await import('hwc/control/scriptcard.js');
const click = (b) => b.dispatchEvent(new Event('click'));
const verb = (root, v) => root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === v);

test('a stale frame of a finished run of the same script confirms no new Run; the host starting this one does', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  click(verb(c.root, 'script'));
  const stale = { host: { script: { name: 'routine', elapsed: 5, T: 5 } } };
  confirmed(stale);
  c.frame(stale);
  assert.equal(inflight.asking('script'), true, 'a finished run is not this one starting');
  const started = { host: { script: { name: 'routine', elapsed: 0, T: 5 } } };
  confirmed(started);
  assert.equal(inflight.get('script').state, 'shown');
});

test('a mode certification is pending, not its answer: the wait is the planning one, and only host.mode confirms it', () => {
  const sent = [];
  cmd.run((m) => sent.push(m), 'mode', null, { mode: 'move' });
  assert.equal(inflight.asking('mode'), true);
  const certifying = { host: { mode: 'idle', certifying: { kind: 'move', name: 'move', mode: 'move', stage: 'certifying', percent: 40 } } };
  confirmed(certifying);
  assert.equal(inflight.asking('mode'), true, 'a certifying frame is not the answer');
  CLK.advance(policy.inflight.ask); // 2 s: the short wait would have lapsed here
  assert.equal(inflight.asking('mode'), true, 'a certification waits the planning wait');
  confirmed({ host: { mode: 'move' } });
  assert.equal(inflight.get('mode').state, 'shown');
  assert.equal(sent.length, 1);
});

test('the timescale is shown at the float the host reports for the asked value (0.1 × 3 is not 0.3 exactly)', () => {
  const s = makeInflight(fakeClock());
  s.begin('sim.timescale', { k: 0.3 });
  s.frame({ k: 0.1 * 3 });
  assert.equal(s.get('sim.timescale').state, 'shown');
});
