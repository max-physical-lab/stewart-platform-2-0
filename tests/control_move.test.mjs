import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The Move card's lines (web/control/move.js) on happy-dom: Go and what it waits for, the plan, the job's row (its planning, then the
// move: this page's and another page's), and where each line ends.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { inflight } from 'hwc/control/proto/inflight.js';
import { cmd } from 'hwc/control/proto/cmd.js';
import { beforeEach } from 'node:test';

install();
useVerbRows(); // the page's rows: Go is built from its row (cmd.run), as the page sends it
beforeEach(() => inflight.clear()); // each test is a fresh page
const { movePanel } = await import('hwc/control/move.js');

function card({ up = true } = {}) {
  const sent = [], asked = [], line = { words: '', tone: '' };
  const p = movePanel({ reason: laneFor(), look: (job) => asked.push(job), tell: (text, tone) => Object.assign(line, { words: text, tone }), running: () => up, go: (target, speed) => cmd.run((m) => sent.push([m.target, m.speed]), 'move', null, { target, speed }),
    getTarget: () => [1, 2, 3, 0, 0, 0] });
  const [job, status, info] = p.notes;
  const go = p.tail[1];
  return { p, sent, asked, line, go, status: () => status.textContent, info: () => info.textContent, tone: () => status.className,
    job: () => (job.hidden ? '' : job.textContent) };
}
const PLAN = { T: 1.25, Tmin: 0.5, binding: { kind: 'speed', leg: 2 }, job: 'boot-7' };
const click = (b) => b.dispatchEvent(new Event('click'));

test('Go sends the target at once: whether the way is clear is the host\'s to say, and its refusal is on the line', () => {
  const c = card();
  click(c.go);
  assert.equal(c.status(), '');
  assert.match(c.job(), /^Planning$/); // sent: planning until the host answers
  assert.deepEqual(c.sent, [[[1, 2, 3, 0, 0, 0], 0.6]]); // the speed slider's 60 %
  click(c.go);
  assert.equal(c.sent.length, 1, 'a second Go while this one plans is not sent again (proto/inflight.js)');
  c.p.failed('Out of reach');
  assert.equal(c.status(), 'Out of reach');
  assert.equal(c.job(), '');
});

test('not connected is said, not sent', () => {
  const off = card({ up: false });
  click(off.go);
  assert.equal(off.status(), 'Not connected');
  assert.equal(off.sent.length, 0);
});

test('this page\'s Go: planned, moving N %, then its record is asked for and said (a move shorter than a frame too)', () => {
  const c = card();
  c.p.planned(PLAN);
  assert.equal(c.job(), 'Moving 0 %');
  assert.equal(c.info(), 'Takes 1.3 s');
  c.p.progress({ progress: 0.25 }, null);
  assert.equal(c.job(), 'Moving 25 %');
  assert.equal(c.asked.length, 0, 'not while it moves');
  c.p.progress(null, null);
  assert.equal(c.job(), ''); // the row is the job's while it runs only
  assert.equal(c.asked.length, 1);
  assert.equal(c.line.words, '', 'nothing is said before the record answers');
  c.p.record({ job: 'boot-7', status: 'ended', outcome: 'done' });
  assert.deepEqual(c.line, { words: 'Last move arrived', tone: 'ok' });
  c.p.progress(null, null); // frames after: nothing more to ask
  assert.equal(c.asked.length, 1);
  c.p.planned({ ...PLAN, binding: null, job: 'boot-8' }); // a move already there
  assert.match(c.info(), /Already there/);
  c.p.progress(null, null);
  assert.equal(c.asked.length, 2);
});

test('another page\'s move is shown while it moves and nothing is asked or said when it ends', () => {
  const c = card();
  c.p.progress({ progress: 0.1 }, null);
  assert.equal(c.job(), 'Moving 10 %');
  c.p.progress({ progress: 0.9 }, null);
  c.p.progress(null, null);
  assert.equal(c.job(), '');
  assert.deepEqual([c.status(), c.line.words, c.asked.length], ['', '', 0]);
});

test('a hub that gives no job id is said to be unable to say how the move ends', () => {
  const c = card();
  c.p.planned({ ...PLAN, job: undefined });
  c.p.progress(null, null);
  assert.deepEqual(c.line, { words: 'This hub cannot say how a move ends', tone: 'warn' });
  assert.equal(c.asked.length, 0);
});

test('a move being certified and planned is shown by stage, and its end does not read as an arrival', () => {
  const c = card();
  click(c.go);
  c.p.progress(null, { percent: 40, stage: 'walking' });
  assert.match(c.job(), /^Planning 40 %$/);
  c.p.progress(null, { stage: 'the worker is building' }); // not started: why, the bar with no measure
  assert.match(c.job(), /^Planning$/);
  c.p.progress(null, null); // certified: the plan has not come yet, still this Go's planning
  assert.match(c.job(), /^Planning$/);
  c.p.failed('the move leaves the motion space'); // refused: the row goes, the line says why
  assert.equal(c.job(), '');
  assert.equal(c.status(), 'the move leaves the motion space');
  c.p.progress(null, null);
  assert.equal(c.status(), 'the move leaves the motion space'); // not an arrival
  const other = card(); // another page's Go being planned: shown, with no time of this page's
  other.p.progress(null, { percent: 10, stage: 'certifying the way' });
  assert.equal(other.job(), 'Planning 10 %');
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
  c.p.progress(null, null); // the mode left, the Go is still this page's: its record is asked for
  assert.equal(c.asked.length, 1);
});

test('Go before the sliders\' latest pose is decided waits for it and goes to it, not to the target before it', () => {
  let ready = false, target = [0, 0, 0, 0, 0, 0];
  const sent = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t, speed) => sent.push([t, speed]), getTarget: () => target,
    decided: () => ready });
  click(p.tail[1]); // the sliders were just set: the host has not answered yet
  assert.equal(sent.length, 0);
  assert.equal(p.notes[1].textContent, 'Checking…');
  p.decision(); // a decision on an older input: still not the latest
  assert.equal(sent.length, 0);
  target = [1, 2, 3, 0, 0, 0];
  ready = true;
  p.decision();
  assert.deepEqual(sent, [[[1, 2, 3, 0, 0, 0], 0.6]]);
});

test('Escape drops a Go waiting for the sliders\' decision', () => {
  let ready = false;
  const sent = [];
  const p = movePanel({ reason: laneFor(),  running: () => true, go: (t) => sent.push(t), getTarget: () => [0, 0, 0, 0, 0, 0], decided: () => ready });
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
  const p = movePanel({ reason: laneFor(),  running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0] });
  const range = p.tail[0].querySelector('input'), out = p.tail[0].querySelector('output');
  const tip = 'Speed: 100 % is the fastest the motors allow';
  assert.equal(range.getAttribute('title'), tip);
  range.value = '30';
  range.dispatchEvent(new Event('input'));
  assert.equal(range.getAttribute('title'), tip, 'the drag keeps the tooltip');
  assert.equal(out.textContent, '30 %');
});
