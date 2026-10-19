// Agent page entry: expose window.twin for the operator. The page is
// read-only by design: no input handlers; drive it via window.twin.* or URL
// params (?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>&collide=1
// &sim=<scenario>&playback=0.25&eye). await twin.setPose(pose) has the host solve
// the pose (no IK in the page) and draws it; await twin.inspect(pose) has the host check
// collisions there (inspect.js, space/ in Python) and highlights them;
// twin.simulate(script) has the host run it on the simulated machine
// (simview.js, host/simulate.py) and plays it back. The user's interactive page is
// control.html (control/), a separate tab with its own scene. twin.eye()
// (or &eye) looks through the camera under the cover; twin.view() leaves it.
import { boot } from './shared/boot.js';

const status = document.getElementById('status');

async function main() {
  const { v, parts, kin, collision, sim, simulate, catalog, rig } = await boot(document.body, status);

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

  const eye = () => v.eye(rig.camera);
  /** @type {any} */ (window).twin = { ...v, ...parts, catalog, rig, kin, setPose, inspect, eye,
    inspectJoint: collision.inspectJoint, clearCollision: collision.clear, simulate,
    stopSim: () => sim?.stop(), simFrame: (res, t) => sim?.frame(res, t), ready: false };

  const q = new URLSearchParams(location.search);
  const pose = q.get('pose') ? q.get('pose').split(',').map(Number) : [0, 0, 0, 0, 0, 0];
  const failed = (e) => { status.textContent += `\nERROR: ${e.message}`; };
  await (q.get('collide') ? inspect(pose) : setPose(pose)).catch(failed);
  if (q.get('iso')) parts.isolate(q.get('iso'));
  if (q.get('view')) v.view(...q.get('view').split(',').map(Number));
  if (q.get('sim')) simulate(q.get('sim'), { playback: +(q.get('playback') ?? 0.25), loop: true }).catch(() => {}); // simview.js shows why
  if (q.has('eye')) eye();
  /** @type {any} */ (window).twin.ready = true; // the URL's view is set up (a ?sim= run plays on: the host may still be computing it)
}

main().catch((e) => {
  status.textContent = `ERROR: ${e.message}`;
  throw e;
});
