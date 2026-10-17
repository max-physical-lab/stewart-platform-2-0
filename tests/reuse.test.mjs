// The certify level's facts the certificate rests on (design/method/
// certify.mjs), on the built twin's meshes: a screen ray that never bisected
// (rays.mjs `refined`) is the certify ray exactly, so the evaluator reuses
// it; a refined one lands at the certify level in [s_S, hi_S), hi_S its
// bisection's last violated s (<= s_S + STEP/2^refine_S; an empty bisection,
// s_S > hi_S, lands on s_S);
// and the per-pose stiffness's minimum is the stiffness of the pose set.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { reachPoses } from '../design/fullmodel.mjs';
import { openCache } from '../design/method/cache.mjs';
import { makeEvaluator } from '../design/method/evaluator.mjs';
import { builtParams } from '../design/method/ops.mjs';
import { makePool } from '../design/method/pool.mjs';
import { STEP } from '../design/method/rays.mjs';
import { normalize } from '../design/method/spec.mjs';

const rig = JSON.parse(readFileSync(new URL('../web/assets/rig.json', import.meta.url)));

test('unrefined screen rays are the certify rays; refined ones bracket them', async () => {
  const built = builtParams(rig), dir = mkdtempSync(join(tmpdir(), 'reuse-')), pool = await makePool(2);
  try {
    const spec = normalize({ name: 'reuse', design: { free: { r: { lo: 117.5, hi: 117.5, step: 1 } }, boundary: { beta: { lo: 8.9, hi: 8.9, step: 0.1 } } },
      fidelity: { screen: { dirs: 2, seed: 11, refine: 3 }, certify: { dirs: 4, seed: 11, refine: 6 } } }, built);
    const make = (name) => makeEvaluator({ pool, cache: openCache(name, pathToFileURL(`${dir}/`)), spec, built, legs: rig.legs.length });
    const a = make('fresh'), b = make('reused');
    const d = { ...built, beta: 8 }; // below its boundary (8.9): the yoke clamps stop some rays (bisected)
    const fresh = await a.coverage(d, 'certify');
    const screen = await b.coverage(d, 'screen'), cert = await b.coverage(d, 'certify');
    const nS = spec.fidelity.screen.dirs + 12, unrefined = screen.rays.filter((r) => r.refined === false).length;
    assert.ok(unrefined > 0 && unrefined < nS, `${unrefined} of ${nS} screen rays unrefined (both kinds present)`);
    assert.equal(b.rayCount().reused.certify, unrefined);
    assert.equal(b.rayCount().run.certify, fresh.rays.length - unrefined);
    assert.deepEqual(cert.rays, fresh.rays, 'reuse changes no certify ray');
    const ds = STEP / 2 ** spec.fidelity.screen.refine;
    screen.rays.forEach((r, i) => {
      const c = fresh.rays[i];
      assert.deepEqual(c.dir, r.dir);
      if (r.refined && r.hi < r.s) assert.equal(c.s, r.s, `ray ${i}: an empty bisection`);
      else if (r.refined) assert.ok(c.s >= r.s && c.s < r.hi && r.hi <= r.s + ds * (1 + 1e-9), `ray ${i}: certify ${c.s} vs screen [${r.s}, ${r.hi})`);
      else assert.equal(c.s, r.s);
    });
    const poses = reachPoses(fresh.rays, spec.task.half), each = await a.stiffEach(d, poses), all = await a.score(d, 'certify');
    assert.equal(Math.min(...each.filter(Boolean).map((x) => x.stiffT)), all.stiff.stiffT);
    assert.equal(Math.min(...each.filter(Boolean).map((x) => x.stiffR)), all.stiff.stiffR);
  } finally {
    await pool.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
