// Agent page entry: hwc's agent page (hwc/agent.js: window.twin, ?view=&iso=&eye, read-only, no input handlers)
// plus this machine's way to a pose: URL params ?pose=x,y,z,r,p,y&collide=1&sim=<scenario>&playback=0.25.
// await twin.setPose(pose) has the host solve the pose (no IK in the page) and draws it;
// await twin.inspect(pose) has the host check collisions there (inspect.js, space/ in Python) and highlights them;
// twin.simulate(script) has the host run it on the simulated machine (simview.js, host/simulate.py) and plays it
// back. The user's interactive page is control.html (control/), a separate tab with its own scene. twin.eye()
// (or &eye) looks through the camera under the cover; twin.view() leaves it.
import { numsFromParam, startAgent } from 'hwc/agent.js';
import { boot } from './shared/boot.js';

const status = document.getElementById('status');

startAgent({
  status,
  home: false, // the host places the first picture (setPose), not the joints at zero
  boot, // this machine's bootstrap (shared/boot.js)
  async setup({ kin, collision, sim, simulate, rig }) {
    // The host solves the pose (kin.setPose: /api/place, its branch tracked from
    // the last), the model is drawn there: await twin.setPose(pose).
    let asked = 0; // bumped by every setPose: an answer for an older pose does not write the status
    async function setPose(pose) {
      if (!Array.isArray(pose) || pose.length !== 6 || !pose.every(Number.isFinite)) {
        throw new Error(`pose must be 6 finite numbers [x,y,z,roll,pitch,yaw], got ${pose}`);
      }
      collision.forget(); // an inspection still out is of the pose before: not drawn,
      const my = ++asked; // nor written to the status
      const out = await kin.setPose(pose);
      const fmt = (a) => (a ? a.map((x) => x.toFixed(1).padStart(6)).join('') : '   —');
      if (my === asked && !out.stale) { // stale: overtaken by a drawn frame (a ?sim= playback)
        status.textContent = `pose ${fmt(pose)}   ${out.ok ? 'ok' : `UNREACHABLE: ${out.why}`}\n`
          + `crank°${fmt(out.crankDeg)}`;
      }
      return out;
    }

    async function inspect(pose, opts) {
      const pending = setPose(pose), my = asked; // this pose's: a setPose meanwhile makes it moot
      const out = await pending;
      if (my !== asked || out.stale) return { ok: false, stale: true }; // the model is at another pose now
      if (!out.ok) return { ok: false, unreachable: out.failed };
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

    const p = new URLSearchParams(location.search);
    let pose = null; // a typo in ?pose= is an error and moves nothing: never read as 0 (numsFromParam)
    try { pose = p.get('pose') ? numsFromParam(p.get('pose'), 'pose') : [0, 0, 0, 0, 0, 0]; } catch (e) { status.textContent += `\nERROR: ${e.message}`; }
    if (pose) await (p.get('collide') ? inspect(pose) : setPose(pose)).catch((e) => { status.textContent += `\nERROR: ${e.message}`; });
    if (p.get('sim')) simulate(p.get('sim'), { playback: +(p.get('playback') ?? 0.25), loop: true }).catch(() => {}); // simview.js shows why
  },
}).catch((e) => {
  status.textContent = `ERROR: ${e.message}`;
  throw e;
});
