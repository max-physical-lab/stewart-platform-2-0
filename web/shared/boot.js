// This machine's bootstrap for the pages: hwc's boot (model + catalog + rig JSON, viewer, parts, the robot's
// kinematics: hwc/web/shared/boot.js) plus what is this machine's: its handle on the drawn robot (rig.js: setPose asks the
// host's IK), collision inspection (asked of the host: inspect.js). Adds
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
import { getJson } from 'hwc/shared/fetch.js';

// container: where the canvas goes; status: hwc's boot takes it (null: none);
// coalesce: one render per animation frame (viewer.js; the interactive page); display: draw the display model, its preview first
// (hwc's boot; made by twin/display.py) rather than the model as built. The agent page does not: its captures stay exact.
export async function boot(container, status, { coalesce = false, display = false, progress = undefined } = {}) {
  const robot = await getJson('./api/robot'); // {id, robot_hash}
  const files = { robot: 'rig.json' };
  const ctx = await hwcBoot(container, status, { coalesce, progress, files, display, ground: 'pedestal', robotId: robot.id,
    attach: (drawn, { v }) => attachRig(unveilOnFirstPose(drawn, v.renderer.domElement)),
    extend: ({ v, parts, kin }) => ({ collision: attachInspect(v, parts, kin) }) });
  return { ...ctx, rig: ctx.raw, robotHash: robot.robot_hash }; // the replay page warns on a run of another build (hwc/web/replay/run.js)
}
