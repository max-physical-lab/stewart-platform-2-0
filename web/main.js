// Entry: load model + catalog + rig, expose window.twin for the operator.
// The page is read-only by design: no input handlers; drive it via
// window.twin.* or URL params (?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>
// &collide=1&sim=<scenario>&playback=0.25). twin.inspect(pose) runs the collision
// check and highlights it; twin.simulate(scenario) runs the motor-to-platform
// simulation (web/sim) and plays it back.
import { createViewer } from './viewer.js';
import { organize } from './parts.js';
import { attachRig } from './rig.js';
import { attachCollision } from './collide/view.js';
import { attachSim } from './sim/view.js';

const status = document.getElementById('status');

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status} (run \`npm run build\`?)`);
  return r.json();
}

// Joint ranges are optional: without them adjacent bodies are mesh-checked
// (exact, slower) and the status line says so.
async function optionalJson(url) {
  const r = await fetch(url);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

async function main() {
  const v = createViewer(document.body);
  const [catalog, rig, limits, servo, meshes] = await Promise.all([
    json('./assets/catalog.json'), json('./assets/rig.json'),
    optionalJson('./assets/joint_limits.json'), optionalJson('./assets/servo.json'),
    v.load('./assets/model.glb')]);
  const parts = organize(v, meshes, catalog);
  const kin = attachRig(v, parts.byId, rig);
  const collision = attachCollision(v, parts, rig, catalog, kin, limits);
  const sim = servo && rig.gearbox
    ? attachSim(v, parts.byId, catalog, rig, kin, servo.params, status) : null;
  const simulate = (scenario, opts) => {
    if (!sim) throw new Error('simulation needs assets/servo.json (mech.servo_fit) and the gearbox build');
    return sim.run(scenario, opts);
  };

  function setPose(pose) {
    if (!Array.isArray(pose) || pose.length !== 6 || !pose.every(Number.isFinite)) {
      throw new Error(`pose must be 6 finite numbers [x,y,z,roll,pitch,yaw], got ${pose}`);
    }
    const out = kin.setPose(pose);
    const fmt = (a) => a.map((x) => x.toFixed(1).padStart(6)).join('');
    status.textContent = `pose ${fmt(pose)}   ${out.ok ? 'ok' : `UNREACHABLE legs ${out.failed}`}\n`
      + `crank°${fmt(out.crankDeg)}`;
    return out;
  }

  function inspect(pose, opts) {
    setPose(pose);
    const rep = collision.inspect(pose, opts);
    if (rep.ok) {
      status.textContent += `\ncollisions ${rep.collisions.length}   min clearance `
        + `${rep.minClearance === Infinity ? '>margin' : `${rep.minClearance.toFixed(2)} mm`}`
        + (collision.limits ? '' : `   (${collision.stale ? 'stale' : 'no'} joint_limits.json: joints mesh-checked; \`npm run limits\`)`);
    }
    return rep;
  }

  window.twin = { ...v, ...parts, catalog, rig, kin, setPose, inspect,
    inspectJoint: collision.inspectJoint, clearCollision: collision.clear, simulate,
    stopSim: () => sim?.stop(), simFrame: (res, t) => sim?.frame(res, t), ready: true };

  const q = new URLSearchParams(location.search);
  const pose = q.get('pose') ? q.get('pose').split(',').map(Number) : [0, 0, 0, 0, 0, 0];
  if (q.get('collide')) inspect(pose); else setPose(pose);
  if (q.get('iso')) parts.isolate(q.get('iso'));
  if (q.get('view')) v.view(...q.get('view').split(',').map(Number));
  if (q.get('sim')) simulate(q.get('sim'), { playback: +(q.get('playback') ?? 0.25), loop: true });
}

main().catch((e) => {
  status.textContent = `ERROR: ${e.message}`;
  throw e;
});
