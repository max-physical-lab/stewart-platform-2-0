// The Recorder's playback (web/control/playback/): the host's frames play through the page's own bus (its view steps) with only the source swapped, the gate
// locks everything but a stop and the data verbs while one plays (the one place: gate.js), a seek refills the charts' history, and leaving puts the page back.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { install } from './dom.mjs';

install();
globalThis.requestAnimationFrame = () => 1; // (the player's clock: no tick comes here, a test seeks)
globalThis.cancelAnimationFrame = () => {};
const { makePlayback, replaying } = await import('../web/control/playback/index.js');
const { history, clock, runOf, loadFrames } = await import('../web/control/playback/frames.js');
const { WINDOWS, WINDOW_IDS } = await import('../web/control/window/registry.js');
const { makeBus } = await import('../web/control/bus.js');
const { createPageState } = await import('../web/control/state/pageState.js');
const { createGate, WHY } = await import('../web/control/gate/gate.js');

const doc = (n = 61) => ({ schema: 'sp2.playframes/1', name: 'r1', title: 'wobble', kind: 'emu', T: (n - 1) / 30, hz: 30,
  frames: Array.from({ length: n }, (_, i) => ({ t: i / 30, q: [i], base: { pose: [0, 0, i, 0, 0, 0] } })) });

function rig(load = async () => doc()) {
  const bus = makeBus(), shown = [], live = [], hooks = [], said = [];
  bus.add('kin', { frame: [90, (f) => shown.push(f.t)], view: true });
  bus.add('power', { frame: [10, (f) => live.push(f.t)] });
  const store = createPageState(), feed = { clears: 0, span: () => 5, clear() { this.clears += 1; } };
  const pb = makePlayback({ bus, store, feed, origin: () => '', say: (t) => said.push(t), hooks: { enter: () => hooks.push('enter'), exit: () => hooks.push('exit') }, load });
  return { bus, shown, live, hooks, said, store, feed, pb };
}

test('entering plays the run through the view steps only: the gate locks, the live frames skip the view steps, the page is told', async () => {
  const r = rig();
  assert.equal(await r.pb.enter('r1'), true);
  assert.equal(r.store.get().playback, 'r1');
  assert.deepEqual(r.hooks, ['enter']);
  assert.deepEqual(r.shown, [0], 'the first frame is drawn at once, by the bus\'s view steps');
  r.bus.frame({ t: 99 });
  assert.deepEqual(r.live, [99], 'a live frame still follows the host (the power)');
  assert.deepEqual(r.shown, [0], 'and does not draw the plate while a recording plays');
  assert.equal(r.pb.bar.root.hidden, false);
  assert.equal(r.pb.playing(), 'r1');
  assert.ok([...r.pb.bar.root.querySelectorAll('button')].some((b) => b.textContent === 'Pause'), 'a press of Play plays');
  assert.equal(r.pb.bar.root.querySelector('.pb-name').textContent, 'wobble', 'by its title, not its file');
});

test('a seek refills the history before it and draws the frame there; speeds and jumps stay inside the run', async () => {
  const r = rig();
  await r.pb.enter('r1');
  r.shown.length = 0;
  r.pb.bar.root.querySelector('input[type=range]').value = '1';
  r.pb.bar.root.querySelector('input[type=range]').dispatchEvent(new Event('input'));
  assert.equal(r.feed.clears, 2, 'cleared on entering and on the seek');
  assert.ok(r.shown.length > 1 && r.shown.at(-1) === 1, 'the history before 1.0 s, then the frame itself');
  assert.ok(r.shown.every((t) => t <= 1 && t >= 1 - 5), 'only what the charts\' span holds');
  const jump = [...r.pb.bar.root.querySelectorAll('button')].find((b) => b.textContent === '+5 s');
  jump.dispatchEvent(new Event('click'));
  assert.equal(r.shown.at(-1), doc().T, 'a jump past the end stops at the end');
});

test('the gate leaves a stop and the data verbs open and locks every other row while a recording plays', () => {
  const rows = { move: { lease: 'lease', power: 'on' }, 'power.stop': { lease: 'free', pausedOk: true, stop: true, power: 'any' }, 'runs.list': { lease: 'free', pausedOk: true, data: true, power: 'any' },
    'sim.undisturb': { lease: 'free', pausedOk: true, power: 'any' } };
  const g = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, playback: 'r1', row: (t, a) => rows[a ? `${t}.${a}` : t] ?? null }));
  assert.equal(g.why('move'), WHY.playback);
  assert.equal(g.why('sim.undisturb'), WHY.playback, 'free, any state: still a command of the machine, not data');
  assert.equal(g.why('power.stop'), null, 'a stop is never locked');
  assert.equal(g.why('runs.list'), null, 'a data verb stays open');
  const idle = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, playback: null, row: () => rows.move }));
  assert.equal(idle.why('move'), null, 'no recording: no lock');
});

test('leaving puts the page back: the live frames draw again, the lock lifts, the hooks run; a run the host refuses is said and nothing changes', async () => {
  const r = rig();
  await r.pb.enter('r1');
  r.pb.exit();
  assert.equal(r.store.get().playback, null);
  assert.deepEqual(r.hooks, ['enter', 'exit']);
  assert.equal(r.pb.bar.root.hidden, true);
  r.bus.frame({ t: 7 });
  assert.deepEqual(r.shown.at(-1), 7, 'a live frame draws the plate again');
  const refused = rig(async () => { throw new Error('run "x" was recorded on the real machine: this hub is emu'); });
  assert.equal(await refused.pb.enter('x'), false);
  assert.equal(refused.said[0], "Couldn't open the recording", 'the host\'s reason stays off the page');
  assert.equal(refused.store.get().playback, null);
});

test('of two recordings asked for quickly the last one plays, whichever is read first; one still being read does not open after Exit', async () => {
  const open = {};
  const r = rig((_o, name) => new Promise((ok) => { open[name] = () => ok({ ...doc(), name }); }));
  const a = r.pb.enter('a'), b = r.pb.enter('b');
  open.b();
  assert.equal(await b, true);
  open.a();
  assert.equal(await a, false);
  assert.equal(r.pb.playing(), 'b');
  const c = r.pb.enter('c');
  r.pb.exit();
  open.c();
  assert.equal(await c, false);
  assert.equal(r.pb.playing(), null);
});

test('the frames: the history is the span before a sample thinned to a few, the clock reads m:ss.s, the player\'s run is one sample per frame', async () => {
  const d = doc(200);
  const h = history(d, 150, 5, 20);
  assert.ok(h.length <= 20 && h.length > 1 && h[0].t >= d.frames[150].t - 5 && h.at(-1).t < d.frames[150].t);
  assert.equal(clock(75.25), '1:15.3');
  assert.equal(runOf(d).t.length, 200);
  globalThis.fetch = async () => ({ ok: false, status: 409, json: async () => ({ error: 'wrong_kind', message: 'wrong kind' }) }); // playframe sends both: the code and the sentence
  await assert.rejects(loadFrames('', 'x'), /wrong kind/);
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ schema: 'sp2.playframes/1', frames: [] }) });
  await assert.rejects(loadFrames('', 'x'), /not a recording/);
});

test('while a recording plays the page is its own: only the windows that draw it stay, and the Machine window of a machine that may hold power', () => {
  assert.deepEqual(WINDOW_IDS.filter((id) => WINDOWS[id].layout?.recorded), ['drives', 'tracking', 'time']);
  const at = (playback, power) => replaying({ playback, power });
  assert.deepEqual([at(null, 'on'), at('run', 'off')], [null, 'alone']);
  for (const p of ['on', 'fault', 'stopped', 'enabling', 'unknown', 'clearing']) assert.equal(at('run', p), 'powered', p);
  const css = readFileSync(new URL('../web/look/playback.css', import.meta.url), 'utf8');
  assert.match(css, /body\[data-replaying\] :is\([^{]*\.win:not\(\[data-recorded\], #win-power\)\)/, 'the Machine window is not among what always steps aside');
  assert.match(css, /body\[data-replaying="alone"\] #win-power \{/);
});
