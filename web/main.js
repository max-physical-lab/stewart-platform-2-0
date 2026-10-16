// Entry: load model + inventory + rig, expose window.twin for the operator.
// The page is read-only by design: no input handlers; drive it via
// window.twin.* or URL params (?pose=x,y,z,r,p,y&view=az,el,dist&hl=<id prefix>).
import { createViewer } from './viewer.js';
import { attachRig } from './rig.js';

const status = document.getElementById('status');
const v = createViewer(document.body);
const json = async (u) => (await fetch(u)).json();
const [inv, rig] = await Promise.all([json('./assets/inventory.json'), json('./assets/rig.json')]);
await v.load('./assets/model.glb');
const r = attachRig(v, rig);

const byId = new Map(inv.parts.map((p) => [p.id, p]));
// Select ids by a predicate over inventory rows, or by id prefix.
const select = (q) => inv.parts
  .filter(typeof q === 'function' ? q : (p) => p.id.startsWith(q))
  .map((p) => p.id);
const name = (id) => rig.names[id];

function setPose(pose) {
  const out = r.setPose(pose);
  const fmt = (a) => a.map((x) => x.toFixed(1).padStart(6)).join('');
  status.textContent = `pose ${fmt(pose)}   ${out.ok ? 'ok' : `UNREACHABLE legs ${out.failed}`}\n`
    + `crank°${fmt(out.crankDeg)}`;
  return out;
}

window.twin = { ...v, inv, rig, byId, select, name, setPose, kin: r, ready: true };

const q = new URLSearchParams(location.search);
setPose(q.get('pose') ? q.get('pose').split(',').map(Number) : [0, 0, 0, 0, 0, 0]);
if (q.get('hl')) v.highlight(select(q.get('hl')), { isolate: q.get('iso') === '1' });
if (q.get('view')) v.view(...q.get('view').split(',').map(Number));
