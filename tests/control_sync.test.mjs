// The control page agreeing with the host (web/control/sync.js): the sliders'
// target adopted from the host, so a mode change moves nothing by itself.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { adopter, goalOf, machine } from '../web/control/sync.js';
import { HOME } from './home_pose.mjs';

const host = (mode, target, targetBy = null) => ({ mode, target, targetBy });

test('entering a slider mode takes the host target from its first frame in that mode, once', () => {
  const a = adopter();
  a.enter('stream');
  assert.equal(a.see(host('balance', HOME), false), null); // a frame from before the host took the mode
  assert.deepEqual(a.see(host('stream', HOME), false), HOME); // where it holds: home after Balance, not pose 0
  assert.equal(a.see(host('stream', HOME), false), null); // once: the user's sliders are theirs again
});

test("a stream's way into the motion space: the target is where the way in ends", () => {
  const a = adopter();
  a.enter('stream');
  assert.deepEqual(a.see(host('stream', HOME), false), HOME); // host.target = the entry plan's end, not the setpoint
});

test('a target this page sent since it entered is not overwritten; one it set long ago is', () => {
  const a = adopter(), drag = [0, 0, 35, 0, 0, 0], go = [0, 0, 40, 0, 0, 0];
  a.enter('stream');
  a.sent(); // a drag before the host's first stream frame
  assert.equal(a.see(host('stream', drag, 3), true), null);
  a.enter('move'); // this page's Go long ago (targetBy is still its own): entering adopts where the host is going
  assert.deepEqual(a.see(host('move', go, 3), true), go);
});

test("another page's target is adopted each time it sets one; this page's own, or nobody's, is not", () => {
  const a = adopter(), there = [5, 0, 30, 0, 0, 0], further = [9, 0, 30, 0, 0, 0];
  assert.deepEqual(a.see(host('stream', there, 7), false), there); // page 7 set it
  assert.deepEqual(a.see(host('stream', further, 7), false), further); // and again: its drag, frame by frame
  assert.equal(a.see(host('stream', further, 3), true), null); // this page leads
  assert.equal(a.see(host('move', HOME, null), false), null); // nobody's: Move's sliders are the user's until Go
});

test("another page's target set while this page still led is taken once it no longer leads", () => {
  const a = adopter(), mine = [0, 0, 35, 0, 0, 0], theirs = [0, 0, 25, 0, 0, 0];
  assert.equal(a.see(host('stream', mine, 3), true), null);
  assert.equal(a.see(host('stream', theirs, 7), true), null); // within this page's lead window
  assert.deepEqual(a.see(host('stream', theirs, 7), false), theirs); // the window over: where the host is going
});

test('an old target of another page (or of this page before it reconnected) never pins the sliders', () => {
  const a = adopter(), old = [5, 0, 30, 0, 0, 0];
  a.enter('move');
  assert.deepEqual(a.see(host('move', old, 7), false), old); // entering Move: where the host is going
  for (let i = 0; i < 3; i++) assert.equal(a.see(host('move', old, 7), false), null); // the user drags: kept
  assert.deepEqual(a.see(host('move', HOME, 8), false), HOME); // page 8 Goes: a new target, adopted
});

test('a mode refused or left before its first frame adopts nothing', () => {
  const a = adopter();
  a.enter('move');
  a.drop();
  assert.equal(a.see(host('move', HOME), false), null);
});

test('a ranges ask made while paused is asked on Resume, once', async () => {
  const { paused } = await import('../web/control/sync.js');
  const p = paused();
  assert.equal(p.take(), false); // nothing asked meanwhile: nothing to ask again
  p.mark();
  p.mark();
  assert.equal(p.take(), true);
  assert.equal(p.take(), false);
});

test('the plate drag streams every pointer pose itself, before follow(): no Stream send gated on follow()/set() standing', () => {
  // follow(p, sent) marks the drag's own sends: target.js streams them no more, so a drag that streams only when
  // follow(p) is ok would stop streaming sure poses. The contract: stream(p) first, its `sent` passed to follow.
  const main = readFileSync(new URL('../web/control/page.js', import.meta.url), 'utf8');
  assert.doesNotMatch(main, /(follow|set)\([^)]*\)\.ok/, 'a Stream send gated on follow()/set() .ok');
  assert.match(main, /pose\.follow\(p, modeOf\(\) === 'stream' && stream\(p\)\)/); // onDrag: streamed, then followed
});

test('machine: a new one is another kind of ball or a clock gone back (or a restart said so), not a reconnect or a frame on', () => {
  const m = machine();
  const sim = (kind, t) => ({ t, sim: { kind } }); // a frame: t at the top level
  assert.equal(m.see(sim('golf', 10)), false); // the first frame
  assert.equal(m.see(sim('golf', 10.02)), false);
  assert.equal(m.see(sim('golf', 10.02)), false); // a paused session repeats its still
  assert.equal(m.see(sim('pingpong', 10.04)), true); // another ball: a new machine
  assert.equal(m.see(sim('pingpong', 10.06)), false);
  assert.equal(m.see(sim('pingpong', 0.02)), true); // a reset or a restart: time went back
  m.restarted();
  assert.equal(m.see(sim('pingpong', 0.04)), true); // announced: the next frame is the new machine's
  assert.equal(m.see(sim('pingpong', 0.06)), false);
  m.forget(); // a hello: a new session, or the same one again
  assert.equal(m.see(sim('golf', 0.01)), false);
});

test('the goal is where the machine was sent, by whoever: the sliders only in Stream, a move\'s end while one runs, else where it holds', () => {
  const HOLD = [0, 0, -30, 0, 0, 0], SENT = [0, 0, -80, 0, 0, 0], DRAFT = [5, 0, 0, 0, 0, 0];
  const at = (mode, h = {}) => goalOf({ ...host(mode, HOLD), move: null, ...h }, mode, DRAFT);
  assert.deepEqual(at('move'), HOLD, 'a draft not sent is not a goal');
  assert.deepEqual(at('move', { move: { progress: 0.1, T: 2, to: SENT } }), SENT, 'a Park or a calibration while the page is in Move');
  assert.deepEqual(at('idle', { move: { progress: 0.1, T: 2, to: SENT } }), SENT);
  assert.deepEqual([at('stream'), at('idle'), at('balance')], [DRAFT, HOLD, HOLD]);
  assert.deepEqual(at('stream', { playback: true }), HOLD, 'a recording says its own');
});
