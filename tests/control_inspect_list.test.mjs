// The collision list's findings (web/control/inspect.js): each one is a kit button, so the keyboard reaches it (a press turns the
// camera to it) and its look-at title is the kit's. A list row that only took a click was not a control anyone could use without a mouse.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
const { inspectPanel } = await import('../web/control/inspect.js');

// A THREE and a scene that accept any call: the heat map is not what this test is about.
const anything = () => new Proxy(function () {}, { get: (_t, k) => (k === Symbol.toPrimitive ? () => 0 : anything()), set: () => true, apply: () => anything(), construct: () => anything() });

test('a collision finding is a kit button in the list: a press turns the camera to it, and its title says so', async () => {
  const focused = [];
  const report = async () => ({ ok: true, minClearance: -0.5, near: [],
    collisions: [{ kind: 'pair', a: 'legs/leg_1/rod', b: 'legs/leg_2/rod', at: [1, 2, 3] }] });
  const app = { v: anything(), catalog: { parts: [] }, parts: anything(), rig: { legs: [{}, {}] }, collision: { report } };
  const [, buttonsRow, , , list] = inspectPanel(app, () => ({}), { focus: (at) => focused.push(at) }).collide;
  buttonsRow.querySelectorAll("*").find((n) => n.tagName === 'BUTTON' && n.textContent === 'Check now').dispatchEvent(new Event('click'));
  for (let i = 0; i < 10; i++) await null; // the report resolves in microtasks: no timer
  const rows = [...list.querySelectorAll("*")].filter((n) => n.tagName === 'LI');
  const items = [...list.querySelectorAll("*")].filter((n) => n.tagName === 'BUTTON');
  assert.equal(rows.length, 1, 'one finding, one row');
  assert.equal(items.length, 1, 'the finding is a button');
  assert.equal(items[0].textContent, 'L1 rod ↔ L2 rod');
  assert.equal(items[0].getAttribute('title'), 'L1 rod ↔ L2 rod · look at it');
  assert.ok(!rows[0].onclick, 'the row takes no click of its own');
  items[0].dispatchEvent(new Event('click'));
  assert.deepEqual(focused, [[1, 2, 3]], 'the press turns the camera to the finding');
});
