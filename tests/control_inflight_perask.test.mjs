// This machine's script entry (web/control/plan.js): a Run of the name a run already has is confirmed only by the run that began after
// the press (its elapsed fits the time since the press).
import assert from 'node:assert/strict';
import test from 'node:test';
import { makeInflight } from 'hwc/control/proto/inflight.js';
import './control_rows.mjs'; // sets this machine's confirmation table
import { fakeClock } from './control_fakes.mjs';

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
