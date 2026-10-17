// CLI for the Python tests: the JS sim's mass model (web/sim/params.js
// mechModel) on the built twin, as JSON on stdout.
//   node tests/mech_model.mjs
// legs[i][k] = {m kg} of kin body k (rig.bodies order), platform {m kg},
// driveInertia (kg·m² at the crank), efficiency, ratio.
import { mechModel } from '../web/sim/params.js';
import { loadScene } from '../design/scene.mjs';

const scene = await loadScene();
const mech = mechModel(scene, scene.rig);
console.log(JSON.stringify({
  bodies: scene.rig.bodies,
  legs: mech.legs.map((leg) => leg.map((b) => ({ m: b.m }))),
  platform: { m: mech.platform.m },
  driveInertia: mech.driveInertia, efficiency: mech.efficiency, ratio: mech.ratio,
  rotorInertia: mech.rotorInertia,
}));
