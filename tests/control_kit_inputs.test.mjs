import { laneFor } from './control_lane.mjs';
// The control page's inputs on the kit (web/control/move.js speed, web/control/panels/legs.js numbers) on tests/dom.mjs (happy-dom): the speed is a kit
// slider on its 5 % grid with a percentage readout that follows a drag; the legs' typed values are kept as typed (the host checks
// them, not the box), and the bounds from hello reach the boxes.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { movePanel } = await import('../web/control/move.js');
const { legsPanel } = await import('../web/control/panels/legs.js');
const { posePanel } = await import('../web/control/pose.js');

test('the move speed is the kit slider: a 5 % grid from 5 to 100, its readout a percentage that follows the drag', () => {
  const p = movePanel({ reason: laneFor(),  running: () => true, go: () => {}, getTarget: () => [0, 0, 0, 0, 0, 0], check: () => {} });
  const range = p.tail[0].querySelector('input'), out = p.tail[0].querySelector('output');
  assert.equal(range.getAttribute('step'), '5');
  assert.equal(range.getAttribute('min'), '5');
  assert.equal(range.getAttribute('max'), '100');
  assert.equal(out.textContent, '60 %');
  range.value = '75';
  range.dispatchEvent(new Event('input'));
  assert.equal(out.textContent, '75 %');
});

test('the legs\' typed values are kept as typed, past the bounds too; hello sets the bounds the boxes show', () => {
  const sent = [];
  let body = null;
  const desk = { add: (o) => { body = o.body; return { show() {} }; } };
  const panel = legsPanel(desk, (m) => sent.push(m));
  const root = body[0];
  const [to, peak] = root.querySelectorAll('input');
  assert.equal(to.value, '40');
  assert.equal(peak.value, '7');
  panel.hello({ moveLimits: { thetaDeg: [-30, 60], peakMaxDegS: 20 } });
  assert.equal(to.getAttribute('min'), '-30');
  assert.equal(to.getAttribute('max'), '60');
  assert.equal(peak.getAttribute('max'), '20');
  to.value = '120';
  to.dispatchEvent(new Event('change'));
  root.querySelectorAll('button')[0].dispatchEvent(new Event('click')); // arrive
  assert.equal(sent.length, 1);
  assert.equal(sent[0].to, 120, 'the typed value, past the bound, is sent as typed');
});

test('Rest and the six sliders are locked with the reason as their title; unlocked, their own titles come back', () => {
  const p = posePanel({ reason: laneFor(),  home: [0, 0, 0, 0, 0, 0], extent: [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]], host: () => new Promise(() => {}) });
  const rest = p.root.querySelectorAll('button')[0];
  const range = p.root.querySelectorAll('input')[0];
  const own = rest.getAttribute('title');
  p.lock('Power is off');
  assert.equal(rest.getAttribute('aria-disabled'), 'true');
  assert.equal(rest.getAttribute('title'), 'Power is off', 'the lock\'s reason is the title');
  assert.equal(range.disabled, true);
  assert.equal(range.getAttribute('title'), 'Power is off');
  p.lock(null);
  assert.equal(rest.getAttribute('aria-disabled'), null);
  assert.equal(rest.getAttribute('title'), own, 'unlocked: the own title is back');
  assert.ok(!range.disabled);
});

// Rest while locked: the title is the lock's reason; a streaming change in that lock keeps the reason, and unlocking shows the
// streaming-aware title (the own title the streaming change set), not the one from before it
test('Rest: toggling streaming while locked keeps the lock reason as the title; unlocked, the streaming-aware title shows', () => {
  const p = posePanel({ reason: laneFor(),  home: [0, 0, 0, 0, 0, 0], extent: [[-10, -5, -5, -5, -5, -5], [10, 5, 5, 5, 5, 5]], host: () => new Promise(() => {}) });
  const rest = p.root.querySelectorAll('button')[0];
  const idle = 'Rest: sets the target to the rest pose', live = 'Rest: moves the machine to its rest pose (Stream: live)';
  assert.equal(rest.getAttribute('title'), idle);
  p.lock('Power is off');
  assert.equal(rest.getAttribute('title'), 'Power is off');
  p.streaming(true);
  assert.equal(rest.getAttribute('title'), 'Power is off', 'locked: the reason stays the title while streaming changes');
  assert.equal(rest.getAttribute('aria-disabled'), 'true');
  p.lock(null);
  assert.equal(rest.getAttribute('aria-disabled'), null);
  assert.equal(rest.getAttribute('title'), live, 'unlocked: the streaming-aware title');
  p.streaming(false);
  assert.equal(rest.getAttribute('title'), idle);
});
