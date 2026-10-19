// The control page agreeing with the host (web/control/sync.js): the sliders'
// target adopted from the host, so a mode change moves nothing by itself.
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { adopter, streamed } from '../web/control/sync.js';

const HOME = [0, 0, 30, 0, 0, 0]; // a rest pose off pose 0, as motion_space.json's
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

test("onPose streams the user's target changes in Stream only: never the host's own, never a drag's (sent)", () => {
  assert.equal(streamed('stream', { adopted: false, sent: false }), true);
  assert.equal(streamed('stream', { adopted: true, sent: false }), false);
  assert.equal(streamed('stream', { adopted: false, sent: true }), false); // the drag streamed it itself
  assert.equal(streamed('move', { adopted: false, sent: false }), false);
});

test('the plate drag streams every pointer pose itself: no Stream send gated on follow()/set() standing', () => {
  // follow's target changes are sent: onPose never streams them (above), so a drag that streams only when
  // follow(p) is not ok would stop streaming sure poses. The contract: stream(p) unconditionally in Stream.
  const main = readFileSync(new URL('../web/control/main.js', import.meta.url), 'utf8');
  assert.doesNotMatch(main, /(follow|set)\([^)]*\)\.ok/, 'a Stream send gated on follow()/set() .ok');
  assert.match(main, /if \(streamed\(mode, how\)\) stream\(p\)/); // onPose goes through streamed()
});

test('a drag made while paused is sent on Resume, once, led or not', async () => {
  const { paused } = await import('../web/control/sync.js');
  const p = paused();
  assert.equal(p.take(), false); // nothing wanted: Resume sends only what a leading page had
  p.mark();
  p.mark();
  assert.equal(p.take(), true);
  assert.equal(p.take(), false);
});
