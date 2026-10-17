// CLI for the Python tests: web/sim/dynamics.js M, g, h at given poses, as JSON.
//   node tests/dyn_model.mjs '[[pose, qd|null], …]'
// Each pose is solved from home (fresh platform). SI, crank coordinates.
import { makePlatform } from '../web/kin/platform.js';
import { makeDynamics } from '../web/sim/dynamics.js';
import { mechModel } from '../web/sim/params.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const mech = mechModel(scene, scene.rig);
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(cases.map(([pose, qd]) => {
  const P = makePlatform(scene.rig);
  P.solve(pose);
  const { M, g, h, Jq } = makeDynamics(P, mech).model(pose, qd);
  return { M, g, h, Jq };
})));
