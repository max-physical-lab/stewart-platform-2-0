// User page entry (control.html): the same twin as the agent page, operated by
// hand — orbit/pan/zoom camera, pose sliders. Its own tab, its own scene: what
// the user does here never touches the agent's page (index.html, window.twin).
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { boot } from '../boot.js';
import { inspectPanel } from './inspect.js';
import { posePanel } from './pose.js';
import { simPanel } from './simpanel.js';
import { button, buttons, el, heading } from './ui.js';

const panel = document.getElementById('panel');
const loading = document.getElementById('loading');

// Camera presets: [az, el, dist] as viewer.view (az from +X toward +Y, deg; mm).
const VIEWS = { iso: [-60, 25, 900], front: [-90, 0, 900], side: [0, 0, 900], top: [-90, 89.9, 900] };

function cameraControls(v) {
  const controls = new OrbitControls(v.camera, v.renderer.domElement);
  controls.target = v.target; // shared with v.view(), so presets and dragging agree
  controls.saveState(); // reset() returns to this target, not the constructor's origin
  const home = v.target.clone(); // presets also undo panning
  controls.addEventListener('change', v.render); // render on demand, no loop
  controls.update();
  const preset = (name) => { v.view(...VIEWS[name], home.toArray()); controls.update(); };
  return el('section', {}, heading('Camera'),
    buttons(...Object.keys(VIEWS).map((name) => button(name, () => preset(name)))));
}

// Keep the model centered in the area the panel leaves free: shift the
// projection center left by half the panel (wide windows only; on a phone the
// panel covers the width anyway); in portrait, zoom out to keep the width.
function centerBesidePanel(v) {
  const fit = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const covered = panel.classList.contains('collapsed') || w < 700 ? 0 : panel.offsetWidth + 12;
    v.camera.setViewOffset(w, h, covered / 2, 0, w, h);
    v.camera.zoom = Math.min(1, (1.4 * w) / h); // portrait (phone): widen so the base fits across
    v.camera.updateProjectionMatrix();
    v.render();
  };
  window.addEventListener('resize', fit); // after the viewer's own resize handler
  fit();
  return fit;
}

async function main() {
  const readout = el('pre', { class: 'readout' });
  const app = await boot(document.body, readout);
  loading.remove();
  let inspect = null, sim = null; // wired below; the pose panel calls into them
  const pose = posePanel(app, {
    onPose: () => { sim?.stop(); inspect?.onPose(); },
    onSettle: () => inspect?.onSettle(),
  });
  inspect = inspectPanel(app, pose.pose, { beforeCheck: () => sim?.stop() });
  sim = simPanel(app, readout, { onStart: inspect.clear, onStop: () => pose.apply() });
  panel.append(pose.root, cameraControls(app.v), inspect.root, sim.root);
  const fit = centerBesidePanel(app.v);
  document.getElementById('collapse').addEventListener('click', (e) => {
    const collapsed = panel.classList.toggle('collapsed');
    e.currentTarget.textContent = collapsed ? '+' : '–';
    fit();
  });
  if (window.innerWidth < 700) document.getElementById('collapse').click(); // phone: model first
  pose.set([0, 0, 0, 0, 0, 0]);
}

main().catch((e) => {
  loading.textContent = `ERROR: ${e.message}`;
  throw e;
});
