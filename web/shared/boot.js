// This machine's bootstrap for the pages: hwc's boot (model + catalog + rig JSON, viewer, parts, the robot's
// kinematics: hwc/web/shared/boot.js) plus what is this machine's: its handle on the drawn robot (rig.js: setPose asks the
// host's IK), collision inspection and simulated runs (both asked of the host: inspect.js, simview.js). Adds
// no input handlers: agent.html (the agent's read-only page) and control.html
// (the user's interactive page) each wire their own operation on top, and
// each tab owns its scene. `progress` hears its stages as they happen (the
// control page's startup bar, web/control/startup.js): download (the files'
// bytes, fetchbytes.js), parse, scene.
// The robot's id and hash are the host's (GET /api/robot, host/server.py: rig JSON read as an hwc.robot/1 document, what its
// hello and its runs carry); hwc's own robotHash reads provenance JSON, which twin/build.py does not stamp one into.
import { boot as hwcBoot } from 'hwc/shared/boot.js';
import { attachRig } from './rig.js';
import { attachInspect } from './inspect.js';
import { attachSim } from './simview.js';

// The interactive pages (control, monitor, replay) draw the model at this bound: each part's geometry simplified within 0.3 % of its
// extent (0.07 mm on a 22 mm bearing; hwc/web/shared/simplify.js). The model is tessellated for fabrication (1.3 M triangles; the bearings
// alone 0.7 M), so the as-built draw is the cost they avoid. The agent page passes no bound: its captures stay exact.
export const SIMPLIFY = 0.003;

// container: where the canvas goes; status: element the simulation playback
// writes its readout into (null: none, the page shows playback itself);
// coalesce: one render per animation frame (viewer.js; the interactive page); simplify: the parts' geometry within this bound
// (relative to each part's extent) with fewer triangles (hwc/web/shared/simplify.js; 0: as built).
export async function boot(container, status, { coalesce = false, simplify = 0, progress = undefined } = {}) {
  const robot = await (await fetch('./api/robot')).json(); // {id, robot_hash}
  const ctx = await hwcBoot(container, status, { coalesce, simplify, progress, files: { robot: 'rig.json' }, ground: 'pedestal', robotId: robot.id,
    attach: (drawn) => attachRig(drawn),
    extend: ({ v, parts, kin }) => {
      const collision = attachInspect(v, parts, kin);
      const sim = attachSim(v, kin, status); // runs on the host (host/session/simulate.py)
      return { collision, sim, simulate: (scenario, opts) => sim.run(scenario, opts) };
    } });
  return { ...ctx, rig: ctx.raw, robotHash: robot.robot_hash }; // the replay page warns on a run of another build (hwc/web/replay/run.js)
}
