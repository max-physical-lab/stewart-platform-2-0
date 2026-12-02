import { laneFor } from './control_lane.mjs';
// The Move card's lines (web/control/move.js) on happy-dom: Go and what it waits for, the plan, the job's row (its planning, then the
// move: this page's and another page's), and where each line ends.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from '../web/control/proto/inflight.js';
import { cmd } from '../web/control/proto/cmd.js';
import { beforeEach } from 'node:test';

install();
useVerbRows(); // the page's rows: Go is built from its row (cmd.run), as the page sends it
beforeEach(() => inflight.clear()); // each test is a fresh page
const { movePanel } = await import('../web/control/move.js');

function card({ up = true } = {}) {
  const sent = [], checks = [];
  const p = movePanel({ reason: laneFor(),  running: () => up, go: (target, speed) => cmd.run((m) => sent.push([m.target, m.speed]), 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0],
    check: () => checks.push(1) });
  const [job, status, info] = p.notes;
  const go = p.tail[1];
  return { p, sent, checks, go, status: () => status.textContent, info: () => info.textContent, tone: () => status.className,
    job: () => (job.hidden ? '' : job.textContent) };
}
const PLAN = { T: 1.25, Tmin: 0.5, binding: { kind: 'speed', leg: 2 } };
const click = (b) => b.dispatchEvent(new Event('click'));

test('Go checks the target first when it has no verdict, and goes when the verdict is clear', () => {
  const c = card();
  click(c.go);
  assert.equal(c.status(), 'checking the target…');
  assert.equal(c.checks.length, 1);
  assert.equal(c.sent.length, 0);
  c.p.verdict('clear'); // the check came back
  assert.equal(c.status(), '');
  assert.match(c.job(), /^planning · \d+\.\d s$/); // sent: planning until the host answers, its time
  assert.deepEqual(c.sent, [[[1, 2, 3, 0, 0, 0], 0.6]]); // the speed slider's 60 %
  click(c.go); // a verdict stands: no new check
  assert.equal(c.checks.length, 1);
  assert.equal(c.sent.length, 1, 'a second Go while this one plans is not sent again (proto/inflight.js)');
});

test('a collision or an unreachable target is no Go; not connected is said, not sent', () => {
  const c = card();
  c.p.verdict('collides');
  click(c.go);
  assert.match(c.status(), /collides/);
  c.p.verdict('unreachable');
  click(c.go);
  assert.match(c.status(), /unreachable/);
  assert.equal(c.sent.length, 0);
  const off = card({ up: false });
  off.p.verdict('clear');
  click(off.go);
  assert.equal(off.status(), 'not connected to the host');
  assert.equal(off.sent.length, 0);
});

test('verdict(null) while Go waits for it: that Go is gone and the line stops saying it waits', () => {
  const c = card();
  click(c.go);
  assert.equal(c.status(), 'checking the target…');
  c.p.verdict(null); // the target moved under the check
  assert.equal(c.status(), '');
  c.p.verdict('clear'); // a verdict arriving later is not the Go that was dropped
  assert.equal(c.sent.length, 0);
  c.p.progress({ progress: 0.5 }, null); // another page's move: shown, and a null verdict does not wipe it
  c.p.verdict(null);
  assert.equal(c.job(), 'moving 50 %');
});

test('this page\'s Go: planned, moving N %, then arrived (a move shorter than a frame is arrived too)', () => {
  const c = card();
  c.p.planned(PLAN);
  assert.equal(c.job(), 'moving 0 %');
  assert.match(c.info(), /T 1250 ms \(fastest 500 ms, speed limit, leg 2\)/);
  c.p.progress({ progress: 0.25 }, null);
  assert.equal(c.job(), 'moving 25 %');
  c.p.progress(null, null);
  assert.equal(c.status(), 'arrived');
  assert.equal(c.job(), ''); // the row is the job's while it runs only
  assert.match(c.tone(), /ok/);
  c.p.progress(null, null); // frames after: nothing more to say
  assert.equal(c.status(), 'arrived');
  c.p.planned({ ...PLAN, binding: null }); // a move already there
  assert.match(c.info(), /already there/);
  c.p.progress(null, null);
  assert.equal(c.status(), 'arrived');
});

test('another page\'s move is shown while it moves and leaves the line empty when it ends, never "arrived"', () => {
  const c = card();
  c.p.progress({ progress: 0.1 }, null);
  assert.equal(c.job(), 'moving 10 %');
  c.p.progress({ progress: 0.9 }, null);
  c.p.progress(null, null);
  assert.equal(c.status(), '');
  assert.equal(c.job(), '');
  c.p.progress(null, null);
  assert.equal(c.status(), '');
  // after this page's own arrival a later move is another page's again
  c.p.planned(PLAN);
  c.p.progress(null, null);
  assert.equal(c.status(), 'arrived');
  c.p.progress({ progress: 0.5 }, null);
  c.p.progress(null, null);
  assert.equal(c.status(), '');
});

test('a move being certified and planned is shown by stage, and its end does not read as an arrival', () => {
  const c = card();
  click(c.go);
  c.p.verdict('clear');
  c.p.progress(null, { percent: 40, stage: 'walking' });
  assert.match(c.job(), /^planning · walking · 40 % · \d+\.\d s$/);
  c.p.progress(null, { stage: 'the worker is building' }); // not started: why, the bar with no measure
  assert.match(c.job(), /^planning · the worker is building · \d+\.\d s$/);
  c.p.progress(null, null); // certified: the plan has not come yet, still this Go's planning
  assert.match(c.job(), /^planning · \d+\.\d s$/);
  c.p.failed('the move leaves the motion space'); // refused: the row goes, the line says why
  assert.equal(c.job(), '');
  assert.equal(c.status(), 'the move leaves the motion space');
  c.p.progress(null, null);
  assert.equal(c.status(), 'the move leaves the motion space'); // not an arrival
  const other = card(); // another page's Go being planned: shown, with no time of this page's
  other.p.progress(null, { percent: 10, stage: 'certifying the way' });
  assert.equal(other.job(), 'planning · certifying the way · 10 %');
  other.p.progress(null, null);
  assert.equal(other.job(), '');
});

test('a Go refused, a mode change: the line and the plan are cleared', () => {
  const c = card();
  click(c.go);
  c.p.failed('still moving: Go again once it has settled');
  assert.equal(c.status(), 'still moving: Go again once it has settled');
  assert.match(c.tone(), /bad/);
  c.p.planned(PLAN);
  c.p.cancel();
  assert.equal(c.status(), '');
  assert.equal(c.info(), '');
  c.p.progress(null, null); // after the cancel the plan is gone: no "arrived" for a move of the mode left
  assert.equal(c.status(), '');
});

test('Go before the sliders\' latest pose is decided waits for it and goes to it, not to the target before it', () => {
  let ready = false, target = [0, 0, 0, 0, 0, 0];
  const sent = [], checks = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t, speed) => sent.push([t, speed]), getTarget: () => target,
    check: () => checks.push(1), decided: () => ready });
  p.verdict('clear'); // the old target's verdict
  click(p.tail[1]); // the sliders were just set: the host has not answered yet
  assert.equal(sent.length, 0);
  assert.equal(p.notes[1].textContent, 'checking the target…');
  p.decision(); // a decision on an older input: still not the latest
  assert.equal(sent.length, 0);
  target = [1, 2, 3, 0, 0, 0];
  p.verdict(null); // the target changed (web/control/inspect.js onPose: clear)
  ready = true;
  p.decision();
  assert.equal(checks.length, 1); // the new target is checked first
  p.verdict('clear');
  assert.deepEqual(sent, [[[1, 2, 3, 0, 0, 0], 0.6]]);
});

test('Escape drops a Go waiting for the sliders\' decision', () => {
  let ready = false;
  const sent = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t) => sent.push(t), getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {}, decided: () => ready });
  p.verdict('clear');
  click(p.tail[1]);
  p.escape();
  ready = true;
  p.decision();
  assert.equal(sent.length, 0);
  assert.equal(p.notes[1].textContent, '');
});

// the speed's tooltip is the retitle the panel sets on the kit slider: present on the range at build, and it stays (with the readout
// following) through a drag, so the drag does not clear the tooltip the page gives it
test('the speed slider carries its tooltip (retitle) from the start and through a drag; the readout follows the drag', () => {
  const p = movePanel({ reason: laneFor(),  running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {} });
  const range = p.tail[0].querySelector('input'), out = p.tail[0].querySelector('output');
  const tip = 'speed: the share of the fastest move the drives allow';
  assert.equal(range.getAttribute('title'), tip);
  range.value = '30';
  range.dispatchEvent(new Event('input'));
  assert.equal(range.getAttribute('title'), tip, 'the drag keeps the tooltip');
  assert.equal(out.textContent, '30 %');
});
