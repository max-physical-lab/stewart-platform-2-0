// Shared bootstrap for both pages: load model + catalog + rig (+ optional
// joint limits and servo model) and assemble viewer, parts, kinematics,
// collision and simulation. Adds no input handlers: index.html (the agent's
// read-only page) and control.html (the user's interactive page) each wire
// their own operation on top, and each tab owns its scene.
import { createViewer } from './viewer.js';
import { organize } from './parts.js';
import { attachRig } from './rig.js';
import { attachCollision } from './collide/view.js';
import { attachSim } from './sim/view.js';

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status} (run \`npm run build\`?)`);
  return r.json();
}

// Joint ranges and the servo model are optional: without joint ranges adjacent
// bodies are mesh-checked (exact, slower); without the servo model there is
// no simulation.
async function optionalJson(url) {
  const r = await fetch(url);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

// container: where the canvas goes; status: element the simulation playback
// writes its readout into (null: none, the page shows playback itself);
// coalesce: one render per animation frame (viewer.js; the interactive page).
export async function boot(container, status, { coalesce = false } = {}) {
  const v = createViewer(container, { coalesce });
  const [catalog, rig, limits, servo, meshes] = await Promise.all([
    json('./assets/catalog.json'), json('./assets/rig.json'),
    optionalJson('./assets/joint_limits.json'), optionalJson('./assets/servo.json'),
    v.load('./assets/model.glb')]);
  const parts = organize(v, meshes, catalog);
  v.stage.adopt(parts.root); // shadows, reflections, pedestal fitted to the model
  const kin = attachRig(v, parts.byId, rig);
  const collision = attachCollision(v, parts, rig, catalog, kin, limits);
  const sim = servo && rig.gearbox
    ? attachSim(v, parts.byId, catalog, rig, kin, servo.params, status) : null;
  const simulate = (scenario, opts) => {
    if (!sim) throw new Error('simulation needs assets/servo.json (mech.servo_fit) and the gearbox build');
    return sim.run(scenario, opts);
  };
  return { v, parts, kin, collision, sim, simulate, catalog, rig, servo: servo?.params ?? null };
}
