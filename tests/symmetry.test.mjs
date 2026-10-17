// The machine's symmetry (web/motion/symmetry.js): the images of a pose are
// poses of the machine, with the cranks permuted (run `npm run assets` first).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeLimits } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { ERR } from '../web/motion/error.js';
import { makeSpace } from '../web/motion/space.js';
import { crankAt, symmetries } from '../web/motion/symmetry.js';
import { loadScene } from '../design/scene.mjs';

const { rig, catalog } = await loadScene();
const G = symmetries(rig);
const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))), rig, { catalog });
let s = 5;
const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647) * 2 - 1;
const pose = () => [40 * rnd(), 40 * rnd(), 10 + 20 * rnd(), 10 * rnd(), 10 * rnd(), 25 * rnd()];

test('six symmetries: 3-fold rotations and their mirrors, each a permutation of the legs', () => {
  assert.deepEqual(G.map((g) => g.leg.join('')), ['012345', '234501', '450123', '105432', '321054', '543210']);
  assert.deepEqual(G.map((g) => g.crank), [1, 1, 1, -1, -1, -1]);
});

test('a pose\'s image has the cranks permuted (mirror: reversed), to the solver\'s precision', () => {
  const P = makePlatform(rig);
  let n = 0;
  for (let k = 0; k < 40; k++) {
    const p = pose();
    P.reset();
    const a = P.solve(p);
    if (!a.ok) continue;
    for (const g of G) {
      P.reset();
      const b = P.solve(g.pose(p));
      assert.ok(b.ok, `${g.name} of [${p}]`);
      for (let i = 0; i < 6; i++) assert.ok(Math.abs(b.crankDeg[i] - crankAt(g, a.crankDeg, i)) < 1e-6, `${g.name} leg ${i}`);
      n++;
    }
  }
  assert.ok(n >= 100);
});

test('the kinematic space (IK, joint and partner tables, the error\'s slack) is invariant', () => {
  const S = makeSpace({ rig, limits, err: ERR }), P = S.platform();
  let feasible = 0;
  for (let k = 0; k < 150; k++) {
    const p = pose().map((x, i) => (i < 3 ? 2 : 3) * x);
    P.reset();
    const here = S.check(P, p).stop === null;
    feasible += here;
    for (const g of G) {
      P.reset();
      assert.equal(S.check(P, g.pose(p)).stop === null, here, `${g.name} of [${p}]`);
    }
  }
  assert.ok(feasible > 20 && feasible < 140, `${feasible} of 150 feasible: the poses should straddle the boundary`);
});
