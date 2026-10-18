// The control page agreeing with the host (web/control/sync.js): the sliders'
// target adopted from the host, so a mode change moves nothing by itself.
import assert from 'node:assert/strict';
import test from 'node:test';
import { adopter } from '../web/control/sync.js';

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

test("another page's target is adopted; this page's own, or nobody's, is not", () => {
  const a = adopter(), there = [5, 0, 30, 0, 0, 0];
  assert.deepEqual(a.see(host('stream', there, 7), false), there); // page 7 set it
  assert.equal(a.see(host('stream', there, 3), true), null); // this page leads
  assert.equal(a.see(host('move', there, null), false), null); // nobody's: Move's sliders are the user's until Go
});

test('a mode refused or left before its first frame adopts nothing', () => {
  const a = adopter();
  a.enter('move');
  a.drop();
  assert.equal(a.see(host('move', HOME), false), null);
});
