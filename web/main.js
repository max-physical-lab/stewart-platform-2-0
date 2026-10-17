// Entry: load model + catalog + rig, expose window.twin for the operator.
// The page is read-only by design: no input handlers; drive it via
// window.twin.* or URL params (?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>&eye).
// twin.eye() looks through the camera under the cover; twin.view() leaves it.
import { createViewer } from './viewer.js';
import { organize } from './parts.js';
import { attachRig } from './rig.js';

const status = document.getElementById('status');

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status} (run \`npm run build\`?)`);
  return r.json();
}

async function main() {
  const v = createViewer(document.body);
  const [catalog, rig, meshes] = await Promise.all([
    json('./assets/catalog.json'), json('./assets/rig.json'), v.load('./assets/model.glb')]);
  const parts = organize(v, meshes, catalog);
  const kin = attachRig(v, parts.byId, rig);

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

  const eye = () => v.eye(rig.camera);
  window.twin = { ...v, ...parts, catalog, rig, kin, setPose, eye, ready: true };

  const q = new URLSearchParams(location.search);
  setPose(q.get('pose') ? q.get('pose').split(',').map(Number) : [0, 0, 0, 0, 0, 0]);
  if (q.get('iso')) parts.isolate(q.get('iso'));
  if (q.get('view')) v.view(...q.get('view').split(',').map(Number));
  if (q.has('eye')) eye();
}

main().catch((e) => {
  status.textContent = `ERROR: ${e.message}`;
  throw e;
});
