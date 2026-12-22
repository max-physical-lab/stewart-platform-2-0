import { laneFor } from './control_lane.mjs';
// The Script and Power cards' lines on happy-dom (web/control/scriptcard.js, power.js): what a frame leaves of a
// run that is not this page's, and how long a refusal's words last.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { cmd } from '../web/control/proto/cmd.js';
import { inflight } from '../web/control/proto/inflight.js';
import { beforeEach } from 'node:test';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them
beforeEach(() => inflight.clear()); // each test is a fresh page

install();
const { scriptCard } = await import('../web/control/scriptcard.js');
const { powerCard } = await import('../web/control/power.js');

const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const button = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const frame = (script) => confirmed({ host: { script } });
const running = (name, elapsed, T = 5) => ({ name, elapsed, T });

test('Run: the loop runs this page\'s run again once it has ended (past T + LOOP_REST), not before', () => {
  const sent = [];
  const c = scriptCard((m) => sent.push(m), undefined, laneFor());
  c.routines([{ name: 'sway', duration_us: 5e6 }, { name: 'fast', duration_us: 2e6 }]);
  c.root.querySelectorAll('input').find((i) => i.getAttribute('type') === 'checkbox').checked = true; // loop
  button(c.root, 'Run').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(noAsk), [{ type: 'script', name: 'routine', routine: 'sway' }]);
  c.frame(frame(running('routine', 0.2))); // this one is running
  c.frame(frame(running('routine', 5.2))); // ended, the rest elapsed: looped
  assert.equal(sent.length, 1);
  c.frame(frame(running('routine', 5.6)));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'script', name: 'routine', routine: 'sway' });
  assert.equal(sent.length, 2);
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
  const c = powerCard(desk, (m) => sent.push(m));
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
  const c = powerCard(desk, (m) => m);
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
  const { pauseControl } = await import('../web/control/pause.js');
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
