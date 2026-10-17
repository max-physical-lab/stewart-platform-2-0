// User page entry (control.html): the same twin as the agent page, operated by
// hand — orbit/pan/zoom camera, pose sliders. Its own tab, its own scene: what
// the user does here never touches the agent's page (index.html, window.twin).
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { boot } from '../boot.js';
import { posePanel } from './pose.js';
import { button, buttons, el, heading } from './ui.js';

const panel = document.getElementById('panel');
const loading = document.getElementById('loading');

// Camera presets: [az, el, dist] as viewer.view (az from +X toward +Y, deg; mm).
const VIEWS = { iso: [-60, 25, 900], front: [-90, 0, 900], side: [0, 0, 900], top: [-90, 89.9, 900] };

function cameraControls(v) {
  const controls = new OrbitControls(v.camera, v.renderer.domElement);
  controls.target = v.target; // shared with v.view(), so presets and dragging agree
  controls.addEventListener('change', v.render); // render on demand, no loop
  controls.update();
  const preset = (name) => { v.view(...VIEWS[name]); controls.update(); };
  return el('section', {}, heading('Camera'),
    buttons(...Object.keys(VIEWS).map((name) => button(name, () => preset(name)))));
}

// Keep the model centered in the area the panel leaves free: shift the
// projection center left by half the panel (wide windows only; on a phone the
// panel covers the width anyway).
function centerBesidePanel(v) {
  const fit = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const covered = panel.classList.contains('collapsed') || w < 700 ? 0 : panel.offsetWidth + 12;
    v.camera.setViewOffset(w, h, covered / 2, 0, w, h);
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
  const pose = posePanel(app, { onPose: () => {}, onSettle: () => {} });
  panel.append(pose.root, cameraControls(app.v));
  const fit = centerBesidePanel(app.v);
  document.getElementById('collapse').addEventListener('click', (e) => {
    const collapsed = panel.classList.toggle('collapsed');
    e.target.textContent = collapsed ? '+' : '–';
    fit();
  });
  pose.set([0, 0, 0, 0, 0, 0]);
}

main().catch((e) => {
  loading.textContent = `ERROR: ${e.message}`;
  throw e;
});
