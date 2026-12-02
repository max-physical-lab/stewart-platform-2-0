// The shadow twin on the control page (web/control/compare/shadow.js, window.js): a page without a
// shadow builds nothing; the ghost is placed at the shadow's pose and joints, fades while it lags, and goes when it is off, paused
// or lost; the Compare window's words and its sample of the feed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows } from './control_rows.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)
useVerbRows(); // the page's rows: its commands are built from them

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };  // (the time chart sizes itself with one)
const { byLeg, shadowTwin, LAG_FADE } = await import('../web/control/compare/shadow.js');
const { JOINTS_PER_LEG, POSE_DOF, LEGS } = await import('../web/control/common.js');
const { stateWords, summary, compareWindow } = await import('../web/control/compare/window.js');

const q36 = Array.from({ length: 36 }, (_, k) => k / 100);
const block = (over = {}) => ({ state: 'tracking', why: null, t: 1, lag_s: 0.02, hidden: { pose: [1, 2, 3, 0, 0, 0] }, q: q36,
  res: { now: [0.01, 0.02, 0, 0, 0, 0.03], rms: 0.02, max: 0.05, bias: 0.001, delay_ms: 12.5, n: 120, pose: [0.1, 0.2] },
  anchor: { age_s: 0.8 }, cost: { coverage: 0.9, rt: 2 }, unmodeled: null, ...over });

function fakes() {
  const log = [];
  const ghost = { visible: (on) => log.push(['visible', on]), place: (p, j) => log.push(['place', p, j]),
    alpha: (a) => log.push(['alpha', a]) };
  const builds = [];
  const build = (app, opts) => { builds.push(opts); return ghost; };
  const cmp = { configure: (on) => log.push(['configure', on]), frame: (f) => log.push(['frame', f?.shadow?.state ?? null]),
    sample: () => ({ shadowRms: 1.5, cmdLagRms: 0.3 }) };
  return { log, builds, build, win: () => cmp, ghost };
}

test('a page without a shadow builds no ghost and hides its window', () => {
  const f = fakes();
  const twin = shadowTwin({}, {}, { send() {}, feed: {}, build: f.build, win: f.win });
  twin.hello({ shadow: null });
  twin.frame({ shadow: null });
  assert.equal(f.builds.length, 0);
  assert.deepEqual(f.log, [['configure', false], ['frame', null]]);
});

test('a page with a shadow builds the amber ghost once, and places it at the shadow\'s pose and joints', () => {
  const f = fakes();
  const twin = shadowTwin({}, {}, { send() {}, feed: {}, build: f.build, win: f.win });
  twin.hello({ shadow: { on: true } });
  twin.hello({ shadow: { on: true } });
  assert.equal(f.builds.length, 1);
  assert.equal(f.builds[0].token, '--stage-simghost');
  assert.equal(f.builds[0].opacity, 0.22);
  twin.frame({ shadow: block() });
  const place = f.log.find((x) => x[0] === 'place');
  assert.deepEqual(place[1], [1, 2, 3, 0, 0, 0]);
  assert.equal(place[2].length, 6);
  assert.deepEqual(place[2][1], q36.slice(6, 12));  // leg 1: its six joints
});

test('the ghost fades while the shadow lags past LAG_FADE, and goes when it is off, paused or lost', () => {
  const f = fakes();
  const twin = shadowTwin({}, {}, { send() {}, feed: {}, build: f.build, win: f.win });
  twin.hello({ shadow: { on: true } });
  twin.frame({ shadow: block({ lag_s: LAG_FADE + 0.05 }) });
  assert.ok(f.log.some((x) => x[0] === 'alpha' && x[1] === 0.08));
  for (const state of ['off', 'paused', 'lost']) {
    f.log.length = 0;
    twin.frame({ shadow: block({ state }) });
    assert.ok(f.log.some((x) => x[0] === 'visible' && x[1] === false), state);
  }
});

test('the joint and pose counts: six legs of six joints, a six-DoF pose', () => {
  assert.equal(JOINTS_PER_LEG * LEGS.length, 36);
  assert.equal(POSE_DOF, 6);
});

test('byLeg splits 36 joints into six legs of six', () => {
  const legs = byLeg(q36);
  assert.equal(legs.length, 6);
  assert.deepEqual(legs[5], q36.slice(30));
});

test('the state words and tones: tracking is ok, drift alarms, uncal says UNCAL, no block is OFF', () => {
  assert.deepEqual(stateWords({ state: 'tracking' }), { text: 'TRACKING', tone: 'ok' });
  assert.deepEqual(stateWords({ state: 'drift' }), { text: 'DRIFT', tone: 'alarm' });
  assert.equal(stateWords({ state: 'uncal' }).text, 'UNCAL');
  assert.deepEqual(stateWords(null), { text: 'OFF', tone: 'muted' });
});

test('the window\'s summary is in degrees and milliseconds; the feed sample is the residual in degrees', () => {
  const s = summary(block());
  assert.ok(Math.abs(s.rms - 0.02 * 180 / Math.PI) < 1e-12);
  assert.equal(s.delay, 12.5);
  const desk = { add: () => ({ show() {}, root: {}, body: {} }) };
  const win = compareWindow(desk, { send() {}, feed: { push() {}, add() {} } });  // (the chart subscribes to the feed)
  const got = win.sample({ shadow: block(), host: { qTarget: [1, 1, 1, 1, 1, 1], q: [1, 1, 1, 1, 1, 0.9] } });
  assert.ok(Math.abs(got.shadowRms - 0.02 * 180 / Math.PI) < 1e-12);
  assert.ok(Math.abs(got.cmdLagRms - (0.1 * 180 / Math.PI) / Math.sqrt(6)) < 1e-9);  // one leg 0.1 rad off: its rms over six
  assert.equal(win.sample({ shadow: null, host: null }).shadowRms, null);
});

test('Both (?view=both): the twin is the shadow, never faded, and a hello with the shadow off turns it on', () => {
  const f = fakes(), sent = [];
  const twin = shadowTwin({}, {}, { send: (m) => sent.push(m), feed: {}, build: f.build, win: f.win, twin: { ghost: f.ghost } });
  twin.hello({ shadow: { on: false } });
  assert.equal(f.builds.length, 0, 'the Both view brings its own machine');
  assert.deepEqual(sent.map(noAsk), [{ type: 'shadow', action: 'on' }]);
  twin.hello({ shadow: { on: true } });
  assert.equal(sent.length, 1, 'on already: nothing sent');
  f.log.length = 0;
  twin.frame({ shadow: block({ lag_s: 10 * LAG_FADE }) });
  assert.ok(!f.log.some(([k]) => k === 'alpha'), 'a lagging shadow is still a whole machine');
  assert.deepEqual(f.log.filter(([k]) => k === 'place')[0][1], [1, 2, 3, 0, 0, 0]);
  const shown = () => f.log.filter(([k]) => k === 'visible').at(-1);
  f.log.length = 0;
  twin.frame({ shadow: block({ state: 'off', hidden: { pose: [4, 5, 6, 0, 0, 0] } }) });  // the verdict's off (the real machine is off)
  assert.deepEqual([shown(), f.log.find(([k]) => k === 'place')[1]], [['visible', true], [4, 5, 6, 0, 0, 0]], 'still a machine, drawn');
  f.log.length = 0;
  twin.frame({ shadow: { state: 'paused', why: 'the tick overran its period', t: null } });
  assert.deepEqual([shown(), f.log.some(([k]) => k === 'place')], [['visible', true], false], 'paused: where it last was');
  twin.frame({ shadow: null });
  assert.deepEqual(shown(), ['visible', false], 'the shadow off: no machine');
});

test('Both: a twin never placed is not shown while the shadow is paused', () => {
  const f = fakes();
  const twin = shadowTwin({}, {}, { send() {}, feed: {}, build: f.build, win: f.win, twin: { ghost: f.ghost } });
  twin.frame({ shadow: { state: 'paused', why: 'the tick overran its period', t: null } });
  assert.deepEqual(f.log.filter(([k]) => k === 'visible').at(-1), ['visible', false]);
});
