// The Disturb card's arithmetic (web/control/disturb/model.js): the size as a percentage of the host's limit, the command a
// preset sends, an arrow's length and the verdict.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { arrowLength, command, loadsActing, mark, resultLine, sized, sizeRange, verdict } from '../web/control/disturb/model.js';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

// the host's limits (host/world/recipes.py LIMITS: per shape, then target) and its mass top (MASS_MAX)
const LIMITS = { tap: { force: 20, torque: 2, base: 2 }, push: { force: 300, torque: 30, base: 50 } };
LIMITS.wind = LIMITS.push;
LIMITS.sine = LIMITS.push;
const MASS_MAX = 10;

test('the size range: a tap is an impulse, a weight a mass, the others their unit; the top is the host limit', () => {
  const tap = sizeRange({ shape: 'tap', on: 'force' }, LIMITS, MASS_MAX);
  assert.deepEqual([tap.unit, tap.label, tap.top], ['N·s', 'impulse', 20]);
  assert.equal(sizeRange({ shape: 'push', on: 'torque' }, LIMITS).unit, 'N·m');
  assert.equal(sizeRange({ shape: 'wind', on: 'force' }, LIMITS).label, 'gusts rms');
  assert.equal(sizeRange({ shape: 'sine', on: 'base' }, LIMITS).unit, 'm/s²');
  const w = sizeRange({ mass: 0.2 }, LIMITS, MASS_MAX);
  assert.deepEqual([w.key, w.unit, w.max], ['mass', 'kg', 10]);
  assert.equal(sizeRange({ shape: 'sine', on: 'force' }, {}), null); // no limit from the host: no range
});

test('the cap percentage sizes the preset: 0 % nothing, 100 % the host top', () => {
  const r = sizeRange({ shape: 'push', on: 'force' }, LIMITS);
  assert.deepEqual([sized(r, 100), sized(r, 25), sized(r, 0)], [300, 75, 0]);
});

test('the command carries only what the card changed', () => {
  const k = { shape: 'push', on: 'force', size: 4, at: [0, 0], dir: [1, 0, 0] };
  assert.deepEqual(command('push', k, {}), { type: 'sim', action: 'disturb', kind: 'push' });
  assert.deepEqual(command('push', k, { size: 4, at: [30, 5], hold: undefined }),
    { type: 'sim', action: 'disturb', kind: 'push', at: [30, 5] });
});

test('arrows: 20 mm at nothing, 140 at the top, monotone, held past it', () => {
  assert.equal(arrowLength(0, 30), 20);
  assert.equal(arrowLength(30, 30), 140);
  assert.equal(arrowLength(-90, 30), 140);
  assert.ok(arrowLength(1, 30) < arrowLength(2, 30));
});

test('the verdict says what the host measured', () => {
  const m = { done: true, survived: false, peakMm: 1.23456, peakDeg: 0.5, settle: null, load: 1.02, saturated: true,
    ball: 'fell', fault: '0x9D', inSpace: false };
  const v = verdict(m);
  for (const s of ['peak 1.235 mm', 'torque 102 % (saturated)', 'ball fell', 'trip: 0x9D', 'left the space']) assert.ok(v.includes(s), s);
  assert.ok(!v.includes('settled'));
  assert.ok(verdict({ ...m, ball: 'none', settle: 0.25, fault: null, inSpace: true }).includes('settled 0.25 s'));
  assert.equal(verdict(null), '');
  assert.deepEqual([mark(m), mark({ ...m, survived: true }), mark({ done: false })], ['✗', '✓', '…']);
  const unk = { ...m, survived: null, inSpace: null, fault: null, ball: 'none' }; // the space check never answered
  assert.equal(mark(unk), '?');
  assert.ok(verdict(unk).includes('space unknown'));
});

test('the result line: a series reads its T, a ball push its hold, a ball tap its label', () => {
  const m = { done: true, survived: true, peakMm: 1.234, settle: 0.5 };
  const push = resultLine({ shape: 'push', on: 'ball', T: null, hold: 1.5, label: 'Push', metrics: m });
  assert.deepEqual(push, { text: '✓ 1.5 s · peak 1.23 mm · settled 0.5 s', tone: 'ok' });
  const tap = resultLine({ shape: 'tap', on: 'ball', T: null, label: 'Hammer tap', metrics: { ...m, survived: false, settle: null } });
  assert.deepEqual(tap, { text: '✗ Hammer tap · peak 1.23 mm · not settled', tone: 'bad' });
  const series = resultLine({ shape: 'push', on: 'force', T: 2.2, hold: 1.5, label: 'Push', metrics: m });
  assert.equal(series.text, '✓ 2.2 s · peak 1.23 mm · settled 0.5 s');
});

// a verdict with a value the host did not send: the dash in its place, never NaN or a throw
test('the verdict with a missing peak shows the dash in its place', () => {
  const v = verdict({ done: true, survived: true, peakDeg: NaN, load: 0.5, settle: null, ball: 'none', fault: null, inSpace: true });
  assert.ok(v.startsWith('peak – mm –°'), v);
  assert.doesNotMatch(v, /NaN|undefined/);
});

// Phase 6 review: End loads' lock reads the host's `acting` (every event, the weight), never the frame's newest list: a Hold that
// still acts is cut from the list after eight later events, and its End loads must stay pressable
test('loadsActing: the host\'s flag, not the frame\'s list (a listed live event alone says nothing)', () => {
  assert.equal(loadsActing({ events: [{ live: true }], weight: null, acting: false }), false);
  assert.equal(loadsActing({ events: [], weight: null, acting: true }), true);
  assert.equal(loadsActing({ events: [], weight: { mass: 0.2 }, acting: false }), false, 'a weight comes with acting from the host');
  assert.equal(loadsActing(null), false);
});
