// TargetController (web/control/state/targetController.js): the table of state × event → the decisions and the calls, each row one
// transition rule of the STATE DIAGRAM in the file's header. A mutation of a rule turns its row red.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createTargetController } from '../web/control/state/targetController.js';

// a controller with recording fx: paused is the simulation's (settable)
function rig({ paused = false } = {}) {
  const calls = [];
  const fx = {
    streamTo: (p) => calls.push(['streamTo', p]),
    paused: () => fx.isPaused,
    retell: () => calls.push(['retell']),
    ask: () => calls.push(['ask']),
    isPaused: paused,
  };
  const t = createTargetController(fx);
  t.hello(7); // this page's id: the leader leads from here
  return { t, fx, calls };
}

const P1 = [0, 0, 30, 0, 0, 0], P2 = [5, 0, 30, 0, 0, 0];
const host = (mode, target, targetBy = null, extra = {}) => ({ mode, target, targetBy, targetJoints: null, ...extra });

test('stream, running: streamed once, this page leads afterwards', () => {
  const { t, calls } = rig();
  assert.equal(t.stream(P1), true);
  assert.deepEqual(calls, [['streamTo', P1]]);
  assert.equal(t.lead.leads(null), true, 'the page leads after it sent');
});

test('stream, paused: nothing sent, false, the page does not lead', () => {
  const { t, fx, calls } = rig({ paused: true });
  assert.equal(t.stream(P1), false);
  assert.deepEqual(calls, []);
  assert.equal(t.lead.leads(null), false);
  fx.isPaused = false;
  assert.equal(t.stream(P1), true);
});

test('a Go this page sent: it leads (sentOwn) and nothing is streamed', () => {
  const { t, calls } = rig();
  t.sentOwn();
  assert.deepEqual(calls, []);
  assert.equal(t.lead.leads(null), true);
});

test('a slider mode entered: its first frame in that mode adopts the host\'s target; the next frame adopts nothing', () => {
  const { t } = rig();
  t.enter('move');
  assert.deepEqual(t.frame(host('move', P1), { mode: 'move', on: true, current: P2 }).adopt, P1);
  assert.equal(t.frame(host('move', P1), { mode: 'move', on: true, current: P1 }).adopt, null);
});

test('a frame from before the host took the mode adopts nothing', () => {
  const { t } = rig();
  t.enter('stream');
  assert.equal(t.frame(host('balance', P1), { mode: 'stream', on: true, current: P2 }).adopt, null);
  assert.deepEqual(t.frame(host('stream', P1), { mode: 'stream', on: true, current: P2 }).adopt, P1);
});

test('another page sets a target while the sliders are the user\'s: the target is adopted each time it changes', () => {
  const { t } = rig();
  t.enter('stream');
  t.frame(host('stream', P1), { mode: 'stream', on: true, current: P1 }); // the first frame in the mode
  assert.deepEqual(t.frame(host('stream', P2, 3), { mode: 'stream', on: true, current: P1 }).adopt, P2);
});

test('this page leads (its own target): nothing of the host\'s is adopted', () => {
  const { t } = rig();
  t.enter('move');
  t.frame(host('move', P1), { mode: 'move', on: true, current: P1 });
  t.stream(P2); // this page sent one: it leads
  assert.equal(t.frame(host('move', P1, 7), { mode: 'move', on: true, current: P2 }).adopt, null);
});

test('the machine is off: no adoption', () => {
  const { t } = rig();
  t.enter('move');
  assert.equal(t.frame(host('move', P1), { mode: 'move', on: false, current: P2 }).adopt, null);
});

test('a non-slider mode: the ghost draws the host\'s target (and its joints); no slider adopts', () => {
  const { t } = rig();
  t.drop();
  const d = t.frame({ mode: 'balance', target: P1, targetBy: null, targetJoints: [[1]] }, { mode: 'balance', on: true, current: P2 });
  assert.deepEqual(d.ghost, [P1, [[1]]]);
  assert.equal(d.adopt, null);
});

test('a slider mode: the ghost is the sliders\' (null), not the host\'s target', () => {
  const { t } = rig();
  t.enter('stream');
  assert.equal(t.frame(host('stream', P1), { mode: 'stream', on: true, current: P1 }).ghost, null);
});

test('a resume in Stream: a page that leads tells its target again; a held ask is made once', () => {
  const { t, calls } = rig();
  t.wanted.mark();
  t.resumed('stream');
  assert.deepEqual(calls, [['retell'], ['ask']]);
  t.resumed('stream');
  assert.deepEqual(calls, [['retell'], ['ask'], ['retell']], 'no ask held: only the retell');
});

test('a resume outside Stream: a held ask is made (Move), nothing is told', () => {
  const { t, calls } = rig();
  t.wanted.mark();
  t.resumed('move');
  assert.deepEqual(calls, [['ask']]);
  t.resumed('move');
  assert.deepEqual(calls, [['ask']]);
});

test('a resume with nothing held and no Stream: nothing', () => {
  const { t, calls } = rig();
  t.resumed('idle');
  assert.deepEqual(calls, []);
});

test('a non-slider mode entered: its first frame adopts nothing (the host\'s target is the ghost\'s)', () => {
  const { t } = rig();
  t.enter('balance');
  assert.equal(t.frame(host('balance', P1), { mode: 'balance', on: true, current: P2 }).adopt, null);
});
