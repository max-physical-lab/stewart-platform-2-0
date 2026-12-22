// This machine's bootstrap for the pages: hwc's boot (model + catalog + rig JSON, viewer, parts, the robot's
// kinematics: hwc/web/shared/boot.js) plus what is this machine's: its handle on the drawn robot (rig.js: setPose asks the
// host's IK), collision inspection and simulated runs (both asked of the host: inspect.js, simview.js). Adds
// no input handlers: agent.html (the agent's read-only page) and web/control.html
// (the user's interactive page) each wire their own operation on top, and
// each tab owns its scene. `progress` hears its stages as they happen (the
// control page's startup bar, web/control/startup.js): download (the files'
// bytes, fetchbytes.js), parse, scene.
// The robot's id and hash are the host's (GET /api/robot, host/server.py: rig JSON read as an hwc.robot/1 document, what its
// hello and its runs carry); hwc's own robotHash reads provenance JSON, which twin/build.py does not stamp one into.
import { boot as hwcBoot } from 'hwc/shared/boot.js';
import { attachRig } from './rig.js';
import { unveilOnFirstPose } from './unveil.js';
import { attachInspect } from './inspect.js';
import { attachSim } from './simview.js';
import { getJson } from './fetch.js';

// The interactive pages (control, replay) draw the display model (display GLB: the render model with each part simplified
// within the bound of twin/displayterms.py, 0.3 % of its extent, baked once at `npm run assets` (twin/display.py); #488). Before, each page
// simplified the whole model at load (1.0–1.3 s on the main thread, a CDN fetch of the simplifier). The agent page loads the model as
// built: its captures stay exact.
const DISPLAY_MODEL = 'model_display.glb';

// container: where the canvas goes; status: element the simulation playback
// writes its readout into (null: none, the page shows playback itself);
// coalesce: one render per animation frame (viewer.js; the interactive page); display: draw the display model (above) rather than
// the model as built.
export async function boot(container, status, { coalesce = false, display = false, progress = undefined } = {}) {
  const robot = await getJson('./api/robot'); // {id, robot_hash}
  const files = { robot: 'rig.json', ...(display ? { model: DISPLAY_MODEL } : {}) };
  const ctx = await hwcBoot(container, status, { coalesce, progress, files, ground: 'pedestal', robotId: robot.id,
    attach: (drawn, { v }) => attachRig(unveilOnFirstPose(drawn, v.renderer.domElement)),
    extend: ({ v, parts, kin }) => {
      const collision = attachInspect(v, parts, kin);
      const sim = attachSim(v, kin, status); // runs on the host (host/session/simulate.py)
      return { collision, sim, simulate: (scenario, opts) => sim.run(scenario, opts) };
    } });
  return { ...ctx, rig: ctx.raw, robotHash: robot.robot_hash }; // the replay page warns on a run of another build (hwc/web/replay/run.js)
}
