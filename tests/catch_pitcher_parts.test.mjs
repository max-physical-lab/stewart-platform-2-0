// The Pitcher's pure parts (web/control/catch/readouts.js, launch.js, envelope.js), tested directly: the words the read-outs show for a
// host's preview, which launch slider shows for a shot, and which throw the die makes. The card (pitcher.js) only places them.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readoutWords } from '../web/control/catch/readouts.js';
import { firstValue, launchVisibility } from '../web/control/catch/launch.js';
import { rollPlan } from '../web/control/catch/envelope.js';

const landed = { t: 0.8, v: [3000, 4000, 0], onPlate: true };

test('read-outs: release speed in m/s, flight time in s, impact is the landing speed, where it lands', () => {
  const w = readoutWords({ speed: 8000, verified: true, landing: landed });
  assert.equal(w.speed, '8.0 m/s');
  assert.equal(w.time, '0.80 s');
  assert.equal(w.impact, '5.0 m/s'); // hypot(3000, 4000) = 5000 mm/s
  assert.equal(w.where, 'on the plate');
});

test('read-outs: a landing off the plate says so; no landing says it never comes down, with dashes', () => {
  assert.equal(readoutWords({ speed: 1000, verified: true, landing: { ...landed, onPlate: false } }).where, 'misses the plate');
  const none = readoutWords({ speed: 1000, verified: true, landing: null });
  assert.deepEqual([none.time, none.impact, none.where], ['–', '–', 'never comes down']);
});

test('badge: a verified throw is good and says Balance can catch it; an unverified one is warn and says Balance may miss it', () => {
  const good = readoutWords({ speed: 0, verified: true, landing: null });
  assert.deepEqual([good.tone, good.badge], ['good', 'Balance can catch this']);
  const warn = readoutWords({ speed: 0, verified: false, landing: null });
  assert.deepEqual([warn.tone, warn.badge], ['warn', 'Balance may miss this']);
});

test('launch: only the shot\'s own mode shows and takes its value', () => {
  const v = launchVisibility({ by: 'speed', value: 8 }, ['rest', 'speed', 'apex']);
  assert.deepEqual(v.map((x) => x.hidden), [true, false, true]);
  assert.deepEqual(v.map((x) => x.write), [false, true, false]);
});

test('launch: a terminal value hides every slider and writes none (the host\'s own value)', () => {
  const v = launchVisibility({ by: 'speed', value: 'terminal' }, ['rest', 'speed']);
  assert.deepEqual(v.map((x) => x.hidden), [true, true]);
  assert.deepEqual(v.map((x) => x.write), [false, false]);
});

test('roll: a verified envelope with its drops is rolled by the host, even without a launch table', () => {
  assert.deepEqual(rollPlan({ pool: 'verified', envelope: { r_mm: 40 }, launch: null }), { how: 'host' });
  assert.deepEqual(rollPlan({ pool: 'verified', envelope: { r_mm: 40 }, launch: {} }), { how: 'host' });
});

test('roll: verified with no drop set draws from drops1; a named envelope draws from itself; no launch table rolls nothing', () => {
  assert.deepEqual(rollPlan({ pool: 'verified', envelope: null, launch: {} }), { how: 'random', envelope: 'drops1' });
  assert.deepEqual(rollPlan({ pool: 'drops20', envelope: null, launch: {} }), { how: 'random', envelope: 'drops20' });
  assert.deepEqual(rollPlan({ pool: 'drops20', envelope: { r_mm: 40 }, launch: null }), { how: 'none' });
});

test('first value: a mode starts at its own value for the shot\'s height', () => {
  assert.equal(firstValue('apex', 500), 1500);
  assert.equal(firstValue('speed', 500), 8);
  assert.equal(firstValue('elevation', 1200), -20);
  assert.equal(firstValue('elevation', 800), 15);
  assert.equal(firstValue('time', 800), 0.8);
  assert.equal(firstValue('rest', 800), 0);
});
