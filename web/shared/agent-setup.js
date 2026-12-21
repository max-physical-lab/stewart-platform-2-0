// The agent page's setup (web/main.js passes it to hwc's startAgent): the host places the first picture from ?pose=, and the
// page's twin gets its operations. A malformed ?pose= throws here, so startAgent sets twin.error and leaves twin.ready unset.
import { numRow } from './format.js';
import { poseParam } from './pose-param.js';

export function agentSetup(status) {
  return async function setup({ kin, collision, sim, simulate, rig }, params) {
    // The host solves the pose (kin.setPose: /api/place, its branch tracked from
    // the last), the model is drawn there: await twin.setPose(pose).
    let asked = 0; // bumped by every setPose: an answer for an older pose does not write the status
    async function setPose(pose) {
      // the literal 6 stays: this agent page reads no control module (rule 6), so it cannot import POSE_DOF; the pose has six DoF
      if (!Array.isArray(pose) || pose.length !== 6 || !pose.every(Number.isFinite)) {
        throw new Error(`pose must be 6 finite numbers [x,y,z,roll,pitch,yaw], got ${pose}`);
      }
      collision.forget(); // an inspection still out is of the pose before: not drawn,
      const my = ++asked; // nor written to the status
      const out = await kin.setPose(pose);
      if (my === asked && !out.stale) { // stale: overtaken by a drawn frame (a ?sim= playback)
        status.textContent = `pose ${numRow(pose, 1, 6)}   ${out.ok ? 'ok' : `UNREACHABLE: ${out.why}`}\n`
          + `crank°${numRow(out.crankDeg, 1, 6)}`;
      }
      return out;
    }

    async function inspect(pose, opts) {
      const pending = setPose(pose), my = asked; // this pose's: a setPose meanwhile makes it moot
      const out = await pending;
      if (my !== asked || out.stale)
        return { ok: false, stale: true }; // the model is at another pose now
      if (!out.ok)
        return { ok: false, unreachable: out.failed };
      const [rep, info] = await Promise.all([collision.inspect(pose, opts), collision.hello()]);
      if (rep.ok && my === asked) {
        status.textContent += `\ncollisions ${rep.collisions.length}   min clearance `
          + `${rep.minClearance === Infinity ? '>margin' : `${rep.minClearance.toFixed(2)} mm`}`
          + (info.limits ? '' : `   (${info.stale ? 'stale' : 'no'} joint_limits.json: joints mesh-checked; \`npm run limits\`)`);
      }
      return rep;
    }

    const twin = /** @type {any} */ (window).twin;
    Object.assign(twin, { rig, kin, setPose, inspect, inspectJoint: collision.inspectJoint, clearCollision: collision.clear,
      simulate, stopSim: () => sim?.stop(), simFrame: (res, t) => sim?.frame(res, t) });

    const pose = poseParam(params.get('pose')); // a typo throws: nothing moves, and startAgent reports it (twin.error)
    await (params.get('collide') ? inspect(pose) : setPose(pose)).catch((e) => {
      status.textContent += `\nERROR: ${e.message}`;
    });
    if (params.get('sim'))
      simulate(params.get('sim'), { playback: +(params.get('playback') ?? 0.25), loop: true }).catch((e) => {
        status.textContent = `sim ${params.get('sim')}: ${e.message}`; // simview writes it too when its run is current; this says it when it is not
      });
  };
}
