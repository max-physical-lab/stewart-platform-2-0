// Simulated runs on the agent page (web/shared/simview.js: attachSim): the host is asked once per run
// (its ask injected here), the returned frames play on the twin, a run superseded while its ask is out
// never plays, stop settles a playing run, and a failed ask says why on the status and rejects to its caller.
import assert from 'node:assert/strict';
import test from 'node:test';
import { attachSim } from '../web/shared/simview.js';

let rafCb = null;
const cancelled = [];
globalThis.requestAnimationFrame = (cb) => { rafCb = cb; return 7; };
globalThis.cancelAnimationFrame = (id) => { cancelled.push(id); rafCb = null; };

const frameAt = (t, x) => ({ t, pose: [x, 0, 0, 0, 0, 0], setpoint: [0, 0, 0, 0, 0, 0], joints: [[x]], load: [0.5], qd: null });
const resOf = (name, frames) => ({ name, ms: 12, fps: 10, ratio: 1, frames });

function rig(ask) {
  const placed = [];
  let flushes = 0;
  const status = { textContent: '' };
  const sim = attachSim({ flush: () => { flushes++; } }, { place: (pose, joints) => placed.push([pose, joints]) }, status, ask);
  return { sim, placed, status, flushes: () => flushes };
}

test('run asks the host once for the scenario and plays what it returns', async () => {
  const asked = [];
  const { sim, placed, status } = rig(async (ep, body) => { asked.push([ep, body]); return resOf('sweep', [frameAt(0, 3)]); });
  const res = await sim.run('sweep');
  assert.deepEqual(asked, [['simulate', { scenario: 'sweep' }]]);
  assert.equal(res.name, 'sweep');
  assert.deepEqual(placed, [[[3, 0, 0, 0, 0, 0], [[3]]]]);
  assert.match(status.textContent, /sim sweep {2}t 0\.000 s {3}\(run on the host in 12 ms\)/);
});

test('a run superseded while its ask is out is not played', async () => {
  let releaseA = null;
  const { sim, placed } = rig((ep, body) => (body.scenario === 'a'
    ? new Promise((r) => { releaseA = () => r(resOf('a', [frameAt(0, 1)])); })
    : Promise.resolve(resOf('b', [frameAt(0, 2)]))));
  const pa = sim.run('a');
  const pb = sim.run('b');
  await pb;
  releaseA();
  await pa;
  assert.deepEqual(placed.map(([pose]) => pose[0]), [2], "only b's frame was drawn: a's late answer played nothing");
});

test('stop settles a playing run and cancels its pending frame', async () => {
  cancelled.length = 0;
  const { sim, placed } = rig(async () => resOf('long', [frameAt(0, 0), frameAt(1, 1)]));
  const p = sim.run('long');
  await new Promise((r) => setTimeout(r, 0)); // the ask answered, the first frame drawn
  assert.equal(placed.length, 1, 'the first frame is drawn at once');
  assert.ok(rafCb, 'the next frame is pending');
  sim.stop();
  await p;
  assert.ok(cancelled.includes(7), 'the pending frame (raf 7) was cancelled');
  assert.equal(placed.length, 1, 'no further frame is drawn after stop');
});

test('a failed ask writes the status and rejects to the caller', async () => {
  const { sim, placed, status } = rig(async () => { throw new Error('no such scenario'); });
  await assert.rejects(sim.run('bad'), /no such scenario/);
  assert.match(status.textContent, /sim bad: no such scenario/);
  assert.equal(placed.length, 0);
});

test('agent-setup ?sim= writes a rejected simulate to the status, not swallowed', async () => {
  const { startAgent } = await import('hwc/agent.js');
  const { agentSetup } = await import('../web/shared/agent-setup.js');
  globalThis.window = globalThis;
  globalThis.location = { search: '?sim=nope' };
  globalThis.document = { body: {}, getElementById: () => null }; // startAgent passes document.body to its boot
  delete globalThis.twin;
  const status = { textContent: 'status' };
  const boot = async () => ({ v: {}, parts: {}, kin: { setPose: async () => ({ ok: true }) }, drawn: {}, robot: { joints: [], kin: { base: { kind: 'none' } } },
    raw: {}, catalog: {}, rig: {}, collision: { forget() {}, inspect: async () => ({}), hello: async () => ({}), inspectJoint: async () => ({}) }, sim: null,
    simulate: async () => { throw new Error('no such scenario'); } });
  await startAgent({ status, home: false, boot, setup: agentSetup(status) });
  await new Promise((r) => setTimeout(r, 0)); // the simulate call's catch runs after setup returns
  assert.match(status.textContent, /sim nope: no such scenario/);
});

test('frame(res, t) shows the nearest frame', async () => {
  const { sim, placed } = rig(async () => resOf('s', [frameAt(0, 0), frameAt(0.5, 5), frameAt(1, 9)]));
  const f = sim.frame(resOf('s', [frameAt(0, 0), frameAt(0.5, 5), frameAt(1, 9)]), 0.51);
  assert.equal(f.t, 0.5);
  assert.deepEqual(placed.map(([pose]) => pose[0]), [5]);
});
