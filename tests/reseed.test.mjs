// Reseeding the extents search (web/motion/extreme.js, reseed.js; run `npm run assets` first):
// a seed is climbed on, and a result a better one replaced still counts.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { ERR } from '../web/motion/error.js';
import { extreme } from '../web/motion/extreme.js';
import { reseed } from '../web/motion/reseed.js';
import { makeSpace } from '../web/motion/space.js';
import { crankAt, symmetries } from '../web/motion/symmetry.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const { rig, catalog } = scene;
const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))), rig, { catalog });

test('a seed whose walk ends clean is climbed on from there (not returned as it is)', () => {
  const machine = makeSpace({ rig, collider: makeCollider(scene), limits, err: ERR });
  const seed = [[0, 0, 0, 0, 0, 0], [0, -20, 0, 0, 0, 0]]; // −y: a short, feasible walk
  const r = extreme(machine, { kind: 'axis', index: 1, sign: -1 }, seed);
  assert.ok(r.pose[1] < -100, `ended at y ${r.pose[1]}, the seed's end is −20`);
  assert.deepEqual(r.path[0], seed[0]);
});

test('reseed returns the results a better one replaced, and every seeded one', async () => {
  const at = (pose) => ({ pose, crankDeg: [0, 0, 0, 0, 0, 0], path: [[0, 0, 0, 0, 0, 0], pose], stop: null });
  const minusY = { objective: { kind: 'axis', index: 1, sign: -1 }, ...at([0, -10, 0, 0, 0, 0]) };
  const plusX = { objective: { kind: 'axis', index: 0, sign: 1 }, ...at([50, 0, 0, 0, 0, 0]) };
  const calls = [];
  const run = async ({ objective, seed }) => {
    calls.push([objective, seed]);
    return { ...at([0, -60, 0, 0, 0, 0]), value: -60, ms: 0 };
  };
  const all = await reseed([minusY, plusX], [], { symmetries: symmetries(rig), crankAt, run, seeds: 1, rounds: 1 });
  assert.ok(calls.some(([o]) => o.index === 1 && o.sign === -1), 'the images of +x reach farther for −y than −10');
  assert.ok(all.includes(minusY), 'the replaced −y result is still there');
  assert.ok(all.includes(plusX));
  assert.ok(all.some((r) => r.pose[1] === -60), 'and the seeded one');
  assert.ok(all.length >= 3);
});
