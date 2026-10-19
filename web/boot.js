// Shared bootstrap for the pages: load model + catalog + rig (+ the optional
// motion space) and assemble viewer, parts, kinematics, collision inspection
// and simulated runs (both asked of the host: inspect.js, simview.js). Adds
// no input handlers: index.html (the agent's read-only page) and control.html
// (the user's interactive page) each wire their own operation on top, and
// each tab owns its scene. `progress` hears its stages as they happen (the
// control page's startup bar, control/startup.js): download (the files'
// bytes, fetchbytes.js), parse, scene.
import { createViewer } from './viewer.js';
import { organize } from './parts.js';
import { attachRig } from './rig.js';
import { attachInspect } from './inspect.js';
import { attachSim } from './simview.js';
import { fetchBytes, makeTally, parseJson } from './fetchbytes.js';

// [url, optional]: without the motion space the crank charts have no limits
/** @type {[string, boolean?][]} */
const FILES = [['./assets/catalog.json'], ['./assets/rig.json'], ['./assets/motion_space.json', true],
  ['./assets/model.glb']];
const SILENT = { begin(..._a) {}, bytes(..._a) {}, end(..._a) {} };

// container: where the canvas goes; status: element the simulation playback
// writes its readout into (null: none, the page shows playback itself);
// coalesce: one render per animation frame (viewer.js; the interactive page).
export async function boot(container, status, { coalesce = false, progress = SILENT } = {}) {
  const v = createViewer(container, { coalesce });
  progress.begin('download');
  const tally = makeTally(FILES.map(([url]) => url.split('/').pop()), (loaded, total, done, waiting) =>
    progress.bytes('download', loaded, total,
      `${done}/${FILES.length} files${waiting.length ? ` · waiting for ${waiting.join(', ')}` : ''}`));
  const [cat, rigBytes, spaceBytes, glb] = await Promise.all(FILES.map(([url, optional], i) =>
    fetchBytes(url, tally.part(i), { optional }).then((b) => { tally.end(i); return b; })));
  progress.end('download');
  progress.begin('parse');
  const meshes = await v.load(glb.buffer);
  const [catalog, rig, space] = [cat, rigBytes, spaceBytes].map(parseJson);
  progress.end('parse', `${meshes.size} meshes`);
  progress.begin('scene');
  const parts = organize(v, meshes, catalog);
  v.stage.adopt(parts.root); // shadows, reflections, pedestal fitted to the model
  const kin = attachRig(v, parts.byId, rig);
  const collision = attachInspect(v, parts, kin);
  const sim = attachSim(v, kin, status); // runs on the host (host/simulate.py)
  const simulate = (scenario, opts) => sim.run(scenario, opts);
  progress.end('scene');
  // crankLimits: each crank's range in the motion space (deg per leg, motion_space.json crank), null without one
  return { v, parts, kin, collision, sim, simulate, catalog, rig,
    crankLimits: space?.crank ?? null };
}
