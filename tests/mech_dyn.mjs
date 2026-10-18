// CLI for tests/test_mech_dynamics.py: web/sim's mass model and dynamics on the
// built twin, as JSON (mech/model.py, mech/dynamics.py port them).
//   node tests/mech_dyn.mjs '{"cases": [[pose, qd|null], …], "J0": g·cm²|null, "fill": 0–1|null}'
// Each pose is solved from home (fresh platform). SI, crank coordinates.
import { makePlatform } from '../web/kin/platform.js';
import { makeDynamics } from '../web/sim/dynamics.js';
import { ASSUMED, mechModel, PRINT } from '../web/sim/params.js';
import { loadScene } from '../design/scene.mjs';

const { cases, J0 = null, fill = null } = JSON.parse(process.argv[2]);
const scene = await loadScene();
const mech = mechModel(scene, scene.rig, { ...ASSUMED,
  rotorInertia: J0 === null ? ASSUMED.rotorInertia : J0 * 1e-7,
  density: { ...ASSUMED.density, matte: fill === null ? ASSUMED.density.matte : PRINT.density * fill } });
const body = (b) => ({ m: b.m, c: b.c, I: b.I });
console.log(JSON.stringify({
  mech: { legs: mech.legs.map((l) => l.map(body)), platform: body(mech.platform), ratio: mech.ratio,
    efficiency: mech.efficiency, rotorInertia: mech.rotorInertia, driveInertia: mech.driveInertia, groups: mech.groups },
  cases: cases.map(([pose, qd]) => {
    const P = makePlatform(scene.rig);
    P.solve(pose);
    const dyn = makeDynamics(P, mech);
    const { M, g, h, Jq, Jx, Mx, gx } = dyn.model(pose, qd);
    const q = dyn.crankQ(pose), guess = pose.map((x, k) => x + (k < 3 ? 0.3 : 0.2));
    return { M, g, h, Jq, Jx, Mx, gx, potential: dyn.potential(pose), q, fk: dyn.fk(q, guess), fkChord: dyn.fk(q, guess, Jq) };
  }),
}));
