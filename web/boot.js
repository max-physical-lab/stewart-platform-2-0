// Shared bootstrap for the pages: load model + catalog + rig (+ the optional
// motion space) and assemble viewer, parts, kinematics, collision inspection
// and simulated runs (both asked of the host: inspect.js, simview.js). Adds
// no input handlers: index.html (the agent's read-only page) and control.html
// (the user's interactive page) each wire their own operation on top, and
// each tab owns its scene.
import { createViewer } from './viewer.js';
import { organize } from './parts.js';
import { attachRig } from './rig.js';
import { attachInspect } from './inspect.js';
import { attachSim } from './simview.js';

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status} (run \`npm run build\`?)`);
  return r.json();
}

// The motion space is optional: without it the crank charts have no limits.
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
  const [catalog, rig, space, meshes] = await Promise.all([
    json('./assets/catalog.json'), json('./assets/rig.json'), optionalJson('./assets/motion_space.json'),
    v.load('./assets/model.glb')]);
  const parts = organize(v, meshes, catalog);
  v.stage.adopt(parts.root); // shadows, reflections, pedestal fitted to the model
  const kin = attachRig(v, parts.byId, rig);
  const collision = attachInspect(v, parts, kin);
  const sim = attachSim(v, kin, status); // runs on the host (host/simulate.py)
  const simulate = (scenario, opts) => sim.run(scenario, opts);
  // crankLimits: each crank's range in the motion space (deg per leg, motion_space.json crank), null without one
  return { v, parts, kin, collision, sim, simulate, catalog, rig,
    crankLimits: space?.crank ?? null };
}
