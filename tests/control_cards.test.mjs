import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The Script and Power cards' lines on happy-dom (web/control/scriptcard.js, power.js): what a frame leaves of a
// run that is not this page's, and how long a refusal's words last.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed, POWER_RIG } from './control_rows.mjs';
import { cmd } from 'hwc/control/proto/cmd.js';
import { inflight } from 'hwc/control/proto/inflight.js';
import { beforeEach } from 'node:test';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them
beforeEach(() => inflight.clear()); // each test is a fresh page

install();
const { scriptCard } = await import('../web/control/scriptcard.js');
const { powerCard } = await import('hwc/control/power.js');
const { createGate, WHY } = await import('hwc/control/gate/gate.js');
const { rowOf } = await import('hwc/control/verbmsg.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const button = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const frame = (script) => confirmed({ host: { script } });
const running = (name, elapsed, T = 5) => ({ name, elapsed, T });

const taped = (script, name = 'sway-1') => confirmed({ host: { script, recording: script && { name, kind: 'script', t: 1 } } });
const loopOn = (c) => { c.root.querySelectorAll('input').find((i) => i.getAttribute('type') === 'checkbox').checked = true; };
const shown = (c, label) => { const b = button(c.root, label); return !!b && !b.hidden; };

test('a run this page asked says how it ended, as it ends, and Watch comes once its recording is written; a loop runs it again at its end, and only if it finished', () => {
  const sent = [], watched = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor(), (n) => watched.push(n));
  c.routines([{ name: 'sway', duration_us: 5e6 }, { name: 'fast', duration_us: 2e6 }]);
  loopOn(c);
  assert.equal(shown(c, 'Watch'), false, 'nothing to watch before a run');
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'script', name: 'routine', routine: 'sway' }]);
  c.frame(taped(running('routine', -1))); // on its way home
  c.frame(taped(running('routine', 5))); // at its end: the host still judges it
  c.frame(taped(null));
  assert.equal(sent.length, 1, 'over, but not known how it ended: not run again yet');
  c.ended({ type: 'ended', name: 'someone-else', ended: 'done' });
  assert.equal(sent.length, 1, 'another recording is not this run\'s');
  c.ended({ type: 'ended', name: 'sway-1', ended: 'done' });
  assert.equal(sent.length, 2, 'finished: again');
  assert.doesNotMatch(c.root.textContent, /Finished/, 'the next pass runs: the last one\'s word goes');
  c.frame(taped(running('routine', 2), 'sway-2'));
  c.frame(taped(null));
  c.ended({ type: 'ended', name: 'sway-2', ended: 'off its path by 3.2 mm, first 1.1 s in' });
  assert.equal(sent.length, 2, 'off its path: the loop ends');
  assert.match(c.root.textContent, /Off its path by 3\.2 mm/);
  c.recorded('sway-1');
  assert.equal(shown(c, 'Watch'), false, 'its own recording is still being written');
  c.recorded('sway-2');
  button(c.root, 'Watch').dispatchEvent(new Event('click'));
  assert.deepEqual(watched, ['sway-2']);
});

test('a run that is stopped is not looped, and still says so with Watch; one with no recording of its own is not looped and says why', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  loopOn(c);
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  c.frame(taped(running('routine', 1)));
  button(c.root, 'Stop').dispatchEvent(new Event('click'));
  c.frame(taped(null));
  c.cancel(); // the host's mode moved on
  c.ended({ type: 'ended', name: 'sway-1', ended: 'done' }); // (it ended as the Stop was pressed)
  assert.equal(sent.map(noAsk).filter((m) => m.type === 'script').length, 1, 'nothing follows a Stop');
  c.recorded('sway-1');
  assert.equal(shown(c, 'Watch'), true);
  inflight.clear();
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  assert.equal(shown(c, 'Watch'), false, 'a new run: the last one\'s result goes');
  c.frame(frame(running('routine', 1))); // a session recording holds the tap
  c.frame(frame(null));
  assert.match(c.root.textContent, /Not repeated: a recording is on/);
});

test('a Stop between two passes of a loop ends the loop, and the pass that ended is told', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  loopOn(c);
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  c.frame(taped(running('routine', 1)));
  c.frame(taped(null)); // over, how it ended not told yet
  button(c.root, 'Stop').dispatchEvent(new Event('click'));
  assert.equal(sent.at(-1).type, 'stopScript', 'a Stop always goes to the host');
  c.ended({ type: 'ended', name: 'sway-1', ended: 'done' });
  assert.match(c.root.textContent, /Finished/);
  c.recorded('sway-1');
  assert.equal(shown(c, 'Watch'), true);
  assert.equal(sent.filter((m) => m.type === 'script').length, 1, 'no further pass');
});

test('a Run this page stopped while the host still judged it says Stopped; one the host refuses says so', () => {
  const c = scriptCard(() => {}, undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  button(c.root, 'Stop').dispatchEvent(new Event('click'));
  c.failed('Couldn\'t run it');
  assert.match(c.root.textContent, /Stopped/);
  assert.doesNotMatch(c.root.textContent, /Couldn't/);
  inflight.clear();
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  c.failed('Couldn\'t run it');
  assert.match(c.root.textContent, /Couldn't run it/);
});

test('a line lost during a looped run: how it ended is still told, and nothing runs again by itself', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  loopOn(c);
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  c.frame(taped(running('routine', 1)));
  c.forget(); // the line went down
  c.forget(); // the hello after it
  c.ended({ type: 'ended', name: 'sway-1', ended: 'done' });
  assert.match(c.root.textContent, /Finished/);
  c.recorded('sway-1');
  assert.equal(shown(c, 'Watch'), true);
  assert.equal(sent.length, 1);
});

/** a looping card, and `pass(name)`: the pass just asked runs, recorded as `name`, and finishes */
function looping() {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  loopOn(c);
  c.frame(taped(null)); // nothing runs: a run left by an earlier test is not taken for this one's
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  const pass = (name) => {
    c.frame(taped(running('routine', 1), name));
    c.frame(taped(null));
    c.ended({ type: 'ended', name, ended: 'done' });
  };
  return { c, pass, runs: () => sent.filter((m) => m.type === 'script').length };
}

test('a loop waits when its recordings are written more slowly than it runs, and goes on as one is written, or cannot be', () => {
  for (const settle of ['recorded', 'unwritten']) {
    const { c, pass, runs } = looping();
    pass('sway-1');
    pass('sway-2');
    assert.equal(runs(), 3, 'two being written: the next pass runs');
    pass('sway-3');
    assert.equal(runs(), 3, 'three being written: it waits');
    c[settle]('someone-else');
    assert.equal(runs(), 3);
    c[settle]('sway-1');
    assert.equal(runs(), 4);
    inflight.clear();
  }
});

test('a Stop, a mode change or a lost line ends a loop that waits for a recording', () => {
  for (const end of [(c) => button(c.root, 'Stop').dispatchEvent(new Event('click')), (c) => c.cancel(), (c) => c.forget()]) {
    const { c, pass, runs } = looping();
    ['sway-1', 'sway-2', 'sway-3'].forEach(pass);
    end(c);
    c.recorded('sway-1');
    assert.equal(runs(), 3);
    inflight.clear();
  }
});

test('the script loop stops with the gate\'s reason, and sends no Run, while the gate holds the Run (paused)', () => {
  const facts = { up: true, paused: false, state: 'on', lead: null, readiness: null };
  const gate = createGate(() => ({ ...facts, off: facts.state !== 'on', row: rowOf }));
  const sent = [];
  const c = scriptCard((m) => sent.push(m), gate, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  loopOn(c);
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  c.frame(taped(running('routine', 1)));
  facts.paused = true;
  c.ended({ name: 'sway-1', ended: 'done' }); // finished: the loop would run it again
  assert.equal(sent.length, 1, 'the loop sends nothing while paused');
  assert.ok([c.root, ...c.root.querySelectorAll('*')].some((n) => n.textContent === WHY.paused), 'the reason is shown');
});

test('a script run by another page is not looped by this one', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }]);
  c.root.querySelectorAll('input').find((i) => i.getAttribute('type') === 'checkbox').checked = true;
  c.frame(frame(running('routine', 1)));
  c.frame(frame(running('routine', 6)));
  assert.equal(sent.length, 0);
});

const POWER = (state, extra = {}) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, clearable: false, ...extra });
const live = (power, can = null) => ({ host: { power }, power_can: can });
const said = (root) => root.querySelectorAll('p').filter((p) => p.className.startsWith('note')).pop(); // the card's last line: its status (the gate's line comes before it)

test('the Power card\'s refusal stays while the state stays, and goes when the state moves on', () => {
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { ...POWER_RIG });
  c.frame(live(POWER('stopped')));
  c.failed('not while the pose is unknown: no encoder reads yet');
  assert.match(said(c.root).textContent, /not while the pose is unknown/);
  c.frame(live(POWER('stopped'))); // the same state again
  assert.match(said(c.root).textContent, /not while the pose is unknown/);
  c.frame(live(POWER('enabling')));
  assert.equal(said(c.root).textContent, '');
  button(c.root, 'E-stop').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'power', action: 'stop' }]);
});

test('a refusal on the Power card is not overwritten when the gate\'s reason changes: the lock has its own line', () => {
  const c = powerCard(desk, (m) => m, { ...POWER_RIG });
  c.frame(live(POWER('stopped')));
  c.failed('not while the pose is unknown: no encoder reads yet');
  c.gate(null, 'Power is stopped: Release first'); // the line shows the Release reason (held)
  assert.match(said(c.root).textContent, /not while the pose is unknown/, 'the refusal stays on the status line');
  const lines = c.root.querySelectorAll('p').filter((p) => p.className.startsWith('note')).map((p) => p.textContent);
  assert.ok(lines.includes('Power is stopped: Release first'), 'the gate reason is on its own line');
});

test('pauseControl: the button asks for the opposite of what is shown, frames and hello set the state, Resume asks to go on', async () => {
  document.addEventListener ??= () => {};
  document.body ??= document.createElement('body');
  const { pauseControl } = await import('hwc/control/pause.js');
  const asks = [];
  const c = pauseControl((on) => cmd.run((m) => asks.push(m.on), 'sim', 'pause', { on }));
  c.hello({ paused: false });
  assert.equal(c.paused(), false);
  c.button.dispatchEvent(new Event('click'));
  assert.deepEqual(asks, [true]);
  assert.equal(c.paused(), true); // pausing: a target sent now would be refused
  c.frame(confirmed({ paused: true, t: 1.5 }));
  assert.equal(c.badge.hidden, false);
  c.button.dispatchEvent(new Event('click'));
  assert.deepEqual(asks, [true, false]); // paused: the button resumes
  c.hello(null);
  assert.equal(c.button.hidden, true); // a real machine: nothing to pause
});
