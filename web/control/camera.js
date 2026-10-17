// Camera of the user's control page: orbit/pan/zoom (OrbitControls, render
// on change, no loop), preset views, focusing a point (a collision), and
// keeping the model centered between the docks that float over the canvas.
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { button, buttons, card } from './ui.js';

// Presets: [az, el, dist] as viewer.view (az from +X toward +Y, deg; mm).
const VIEWS = { iso: [-60, 25, 900], front: [-90, 0, 900], side: [0, 0, 900], top: [-90, 89.9, 900] };
const FOCUS = 380; // mm: how close focus() brings the camera

export function cameraCard(v) {
  const controls = new OrbitControls(v.camera, v.renderer.domElement);
  controls.target = v.target; // shared with v.view(), so presets and dragging agree
  controls.saveState(); // reset() returns to this target, not the constructor's origin
  const home = v.target.clone(); // presets also undo panning
  controls.addEventListener('change', v.render);
  controls.update();
  const preset = (name) => { v.view(...VIEWS[name], home.toArray()); controls.update(); };
  // Look at a point (mm) from the current direction, at most `dist` away.
  function focus(p, dist = FOCUS) {
    const dir = v.camera.position.clone().sub(v.target);
    const d = Math.min(dir.length(), dist);
    v.target.set(...p);
    v.camera.position.copy(v.target).addScaledVector(dir.normalize(), d);
    controls.update();
  }
  return { root: card('Camera', buttons(...Object.keys(VIEWS).map((name) => button(name, () => preset(name))))), focus };
}

// Shift the projection center by half the difference of what the left and
// right docks cover, and up by half the bottom dock (wide windows, open and
// non-empty docks only); in
// portrait, zoom out to keep the width. Returns fit() to call after layout changes.
export function centerBetweenDocks(v, left, right, bottom) {
  const fit = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const covers = (d, size) => (w < 640 || !d.childElementCount || d.classList.contains('collapsed')
      || getComputedStyle(d).display === 'none' ? 0 : size(d) + 12);
    const shift = (covers(left, (d) => d.offsetWidth) - covers(right, (d) => d.offsetWidth)) / 2;
    v.camera.setViewOffset(w, h, -shift, covers(bottom, (d) => d.offsetHeight) / 2, w, h);
    v.camera.zoom = Math.min(1, (1.4 * w) / h); // portrait (phone): widen so the base fits across
    v.camera.updateProjectionMatrix();
    v.render();
  };
  window.addEventListener('resize', fit); // after the viewer's own resize handler
  // a dock growing or shrinking (cards, the timeline row); an observer runs
  // after this frame's animation callbacks: draw now
  const docks = new ResizeObserver(() => { fit(); v.flush(); });
  for (const d of [left, right, bottom]) docks.observe(d);
  fit();
  return fit;
}
