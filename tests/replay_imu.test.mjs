// The replay page's plate IMU (web/replay/imu.js, web/replay/plot.js, web/replay/kinds.js): a run carrying meta.streams.imu (host/served/tape_export.py) draws its two
// strips on the run's own time axis for any kind, a run without the series draws none, and the playhead moves them. imuModel is the pure
// part the strips are drawn from; the canvas is a recorder (node has no canvas), so the labels, the moves and the strokes are what is checked.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './dom.mjs';

install();

// a 2-D context that records what is drawn: the texts, the moves, the strokes (one log per canvas)
const logs = new Map();
function recorder() {
  const log = { texts: [], moves: [], strokes: 0 };
  const g = new Proxy({}, {
    get(_, k) {
      if (k === 'fillText') return (s) => log.texts.push(String(s));
      if (k === 'moveTo') return (x, y) => log.moves.push([x, y]);
      if (k === 'stroke') return () => { log.strokes++; };
      return () => {};
    },
    set: () => true,
  });
  return { g, log };
}
HTMLCanvasElement.prototype.getContext = function getContext() {
  const r = recorder();
  logs.set(this, r.log);
  return r.g;
};
// a size of 600 px as soon as observed; frames are queued and run by flush(), so a draw never starts inside another
const frames = [];
globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb; } observe() { this.cb([{ contentRect: { width: 600, height: 150 } }]); } disconnect() {} };
globalThis.MutationObserver ??= class { observe() {} disconnect() {} };  // (the theme's observer: happy-dom has none in its globals)
globalThis.requestAnimationFrame = (f) => frames.push(f);
globalThis.cancelAnimationFrame = () => {};
const flush = () => { for (const f of frames.splice(0)) f(0); };

const { imuModel, BINS } = await import('../web/replay/imu.js');
const { runPlot } = await import('../web/replay/plot.js');
const { loadRun, frameRun } = await import('../web/replay/kinds.js');
const ui = await import('../web/control/ui.js');

const DEG = 180 / Math.PI;
const ctx = { v: { render() {} }, rig: {} };

// a script run of 3 s: the IMU at 0, 0.5, 1.5 and 3 s; the specific force 1.078 g in z at 1.5 s (its nice top is 2 g); the rate 0.5 rad/s in x at 0 s
const streams = { imu: { t: [0, 0.5, 1.5, 3], f: [[0, 0, 1], [0, 0, 1], [0, 0, 1.078], [0, 0, 1]], w: [[0.5, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]] } };
const scriptRun = { label: 'a tape', t: [0, 1, 2, 3], q: [], meta: { kind: 'script', ended: 'done', streams } };

function parts(extra = {}) {
  const box = ui.el('div', {});
  return {
    ghost: { place() {}, visible() {} }, plot: { root: { hidden: false }, load() {}, at() {}, loadImu() {} }, showEst: { get: () => true },
    word: ui.el('div', {}), say: ui.el('div', {}), now: ui.el('div', {}), facts: ui.el('div', {}), right: box,
    state: {}, makeBall: () => ({ showEstimate() {}, set() {}, estimate() {}, dispose() {} }), ...extra,
  };
}

test('the series is two strips, specific force in g and body rate in °/s, three axes each, on the run\'s own time axis', () => {
  const m = imuModel(scriptRun);
  assert.equal(m.T1, 3);
  assert.deepEqual(m.strips.map((s) => [s.key, s.unit]), [['accel', 'g'], ['gyro', '°/s']]);
  assert.deepEqual(m.strips.map((s) => s.top), [2, 50]);  // nice(1.078) = 2 g; nice(0.5 rad/s = 28.6 °/s) = 50 °/s
  assert.ok(m.strips.every((s) => s.axes.length === 3));
});

test('a sample sits in its time bin: the bin of 1.5 s of 3 s is the middle one, and the gyro is in °/s', () => {
  const m = imuModel(scriptRun);
  const mid = Math.floor(0.5 * BINS);
  assert.equal(m.strips[0].axes[2].n[mid], 1);
  assert.ok(Math.abs(m.strips[0].axes[2].mean[mid] - 1.078) < 1e-12);
  assert.ok(Math.abs(m.strips[1].axes[0].mean[0] - 0.5 * DEG) < 1e-12);  // bin 0: 0 s
  assert.equal(m.strips[1].axes[0].n[Math.floor(0.75 * BINS)], 0);  // 2.25 s: no sample there, so no mean (NaN) and no bar
  assert.ok(Number.isNaN(m.strips[1].axes[0].mean[Math.floor(0.75 * BINS)]));
});

test('a still plate scales its strips to the floors: 1 g and 10 °/s', () => {
  const still = { t: [0, 1], meta: { streams: { imu: { t: [0, 1], f: [[0, 0, 1], [0, 0, 1]], w: [[0, 0, 0], [0, 0, 0]] } } } };
  assert.deepEqual(imuModel(still).strips.map((s) => s.top), [1, 10]);
});

test('a run with no series, or an empty one, has no strips', () => {
  assert.equal(imuModel({ t: [0, 1], meta: { kind: 'script' } }), null);
  assert.equal(imuModel({ t: [0, 1], meta: { streams: { imu: { t: [], f: [], w: [] } } } }), null);
  assert.equal(imuModel({ t: [0], meta: { streams: { imu: { t: [0], f: [[0, 0, 1]], w: [[0, 0, 0]] } } } }), null);  // a zero-length run
});

test('the plate IMU is loaded for every kind that carries the series, and the playhead moves on every frame', () => {
  const simMeta = { metrics: { settle: null, max_r: 3, peak_tilt: 1, hop: 0.1, lost: false }, plate_top: 1, frames: [], target: [0, 0],
    settle_mm: 5, ball: { kind: 'sphere', radius: 1 } };
  const simExtra = { truth: [[0, 0], [0, 0], [0, 0], [0, 0]], est: [[0, 0], [0, 0], [0, 0], [0, 0]], setpoint: [0, 0, 0, 0, 0, 0], setpoint_joints: [] };
  for (const [kind, meta, extra] of [['script', {}, {}], ['session', { events: [] }, {}], ['tape-legs', {}, {}], ['sim-ball', simMeta, simExtra]]) {
    const p = parts();
    const loaded = [];
    p.plot.loadImu = (run) => loaded.push(run);
    const run = { ...scriptRun, extra, meta: { ...scriptRun.meta, kind, ...meta } };
    loadRun(run, ctx, p);
    assert.equal(loaded[0], run, kind);
  }
  const p = parts();
  const seen = [];
  p.plot.at = (t) => seen.push(t);
  frameRun({ t: 1.25, ended: false, extra: { setpoint: [0, 0, 0, 0, 0, 0], setpoint_joints: [] } }, scriptRun, p);
  assert.deepEqual(seen, [1.25]);
});

test('drawn: the strips are labelled with their units and axes, the playhead is drawn at the frame\'s time, and a run without the series hides them', () => {
  const p = runPlot({ onSeek: () => {} });
  const plotParts = parts({ plot: p, right: ui.el('div', {}) });
  loadRun(scriptRun, ctx, plotParts);
  flush();
  assert.equal(p.imuRoot.hidden, false);
  let log = logs.get(p.imuRoot);
  assert.ok(log.texts.includes('specific force, g'), log.texts.join(' | '));
  assert.ok(log.texts.includes('body rate, °/s'), log.texts.join(' | '));
  assert.ok(log.texts.includes('+2') && log.texts.includes('+50'), log.texts.join(' | '));
  assert.ok(log.strokes > 0);
  frameRun({ t: 1.5, ended: false, extra: { setpoint: [0, 0, 0, 0, 0, 0], setpoint_joints: [] } }, scriptRun, plotParts);
  flush();
  log = logs.get(p.imuRoot);
  const cursor = log.moves.at(-1);  // the playhead is the last line drawn: x = L + (t / T1)·(w − L − R) at 1.5 s of 3 s
  assert.deepEqual(cursor, [30 + 0.5 * (600 - 36), 14]);
  loadRun({ label: 'no imu', t: [0, 1], meta: { kind: 'script', ended: 'done' } }, ctx, plotParts);
  assert.equal(p.imuRoot.hidden, true);
});

test('dispose unwatches the theme on both canvases: every observer disconnected, every matchMedia listener removed (#1702)', () => {
  const observers = [], media = [], sizings = [];
  const prev = { MO: globalThis.MutationObserver, MM: globalThis.matchMedia, RO: globalThis.ResizeObserver };
  globalThis.MutationObserver = class { constructor() { this.disconnected = 0; observers.push(this); } observe() {} disconnect() { this.disconnected++; } };
  globalThis.matchMedia = () => {
    const m = { added: [], removed: [], addEventListener(t, fn) { this.added.push([t, fn]); }, removeEventListener(t, fn) { this.removed.push([t, fn]); } };
    media.push(m);
    return m;
  };
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb; this.disconnected = 0; sizings.push(this); } observe() { this.cb([{ contentRect: { width: 600, height: 150 } }]); } disconnect() { this.disconnected++; } };
  try {
    const p = runPlot({ onSeek: () => {} }); // the ball plot and its IMU strips: one theme watcher each
    assert.deepEqual([observers.length, media.length, sizings.length], [2, 2, 2]);
    p.dispose();
    assert.ok(observers.every((o) => o.disconnected === 1), 'both theme observers disconnected');
    assert.ok(media.every((m) => m.removed.length === 1 && m.removed[0][0] === 'change' && m.added.some(([t, fn]) => t === 'change' && fn === m.removed[0][1])),
      'both matchMedia listeners removed (the one that was added)');
    assert.ok(sizings.every((o) => o.disconnected === 1), 'both sizing observers disconnected');
  } finally {
    globalThis.MutationObserver = prev.MO;
    globalThis.matchMedia = prev.MM;
    globalThis.ResizeObserver = prev.RO;
  }
});
