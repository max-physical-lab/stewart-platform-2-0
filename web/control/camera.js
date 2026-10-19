// Camera of the user's pages (control.html, replay.html): orbit/pan/zoom
// (OrbitControls, render on change, no loop), turning to a view (look:
// eased, the view cube's, viewcube.js), home, focusing a point (a
// collision), and keeping the model centered between the docks that float
// over the canvas (none: null, the control page's desk of windows).
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

// Home: [az, el, dist] as viewer.view (az from +X toward +Y, deg; mm), about the first target.
const HOME = [-60, 25, 900];
const FOCUS = 380; // mm: how close focus() brings the camera
const TURN = 320; // ms a turn takes (none with reduced motion)
const DEG = 180 / Math.PI;
const shortest = (from, to) => ((((to - from) % 360) + 540) % 360) - 180; // deg, the short way round
const ease = (k) => (k < 0.5 ? 4 * k ** 3 : 1 - (-2 * k + 2) ** 3 / 2); // cubic in-out
const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function orbit(v) {
  const controls = new OrbitControls(v.camera, v.renderer.domElement);
  controls.target = v.target; // shared with v.view(), so turns and dragging agree
  const home = v.target.clone(); // home also undoes panning
  controls.addEventListener('change', v.render);
  controls.update();

  // where the camera looks from: az, el (deg) and dist about the target
  function now() {
    const d = v.camera.position.clone().sub(v.target), r = d.length();
    return { az: Math.atan2(d.y, d.x) * DEG, el: Math.asin(d.z / r) * DEG, dist: r };
  }
  const put = (az, el, dist, at) => { v.view(az, el, dist, at); controls.update(); };
  let turning = 0, toward = null; // toward: the view {az, el} a turn under way ends at
  const stop = () => { cancelAnimationFrame(turning); toward = null; }; // a turn under way ends where it is
  controls.addEventListener('start', stop); // a hand on the view wins
  // Turn to (az, el) deg, the short way round; dist and at (mm) default to
  // where they are. now: at once (a drag on the cube).
  function look(az, el, { dist = undefined, at = undefined, now: atOnce = false } = {}) {
    stop();
    const a = { ...now(), at: v.target.clone() };
    const b = { az: a.az + shortest(a.az, az), el, dist: dist ?? a.dist, at: at ? v.target.clone().set(...at) : a.at };
    if (atOnce || still()) { put(b.az, b.el, b.dist, b.at.toArray()); return; }
    toward = { az: b.az, el: b.el };
    const t0 = performance.now();
    const step = (t) => {
      const k = Math.min(1, (t - t0) / TURN), e = ease(k);
      put(a.az + (b.az - a.az) * e, a.el + (b.el - a.el) * e, a.dist + (b.dist - a.dist) * e,
        a.at.clone().lerp(b.at, e).toArray());
      v.flush(); // in this frame, with the cube (a render() asked for in a frame waits for the next)
      if (k < 1) turning = requestAnimationFrame(step);
      else toward = null;
    };
    turning = requestAnimationFrame(step);
  }
  // Look at a point (mm) from the current direction, at most `dist` away.
  function focus(p, dist = FOCUS) {
    stop();
    const dir = v.camera.position.clone().sub(v.target);
    const d = Math.min(dir.length(), dist);
    v.target.set(...p);
    v.camera.position.copy(v.target).addScaledVector(dir.normalize(), d);
    controls.update();
  }
  // where the view is going: the end of a turn under way, else where it is (the next key's step starts there)
  const aim = () => toward ?? now();
  return { controls, now, aim, turning: () => toward !== null, look, focus, stop, home: () => look(HOME[0], HOME[1], { dist: HOME[2], at: home.toArray() }) };
}

// Shift the projection center by half the difference of what the left and
// right docks cover, and up by half the bottom dock (wide windows, shown
// docks only); in portrait, zoom out to keep the width. Only the window's
// layout moves the view: the docks' footprints are fixed by the stylesheet
// (widths; the pose strip keeps one height), so folding a dock or a panel
// growing never does.
export function centerBetweenDocks(v, left, right, bottom) {
  const fit = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const covers = (d, size) => (!d || w <= 640 || !d.childElementCount
      || getComputedStyle(d).display === 'none' ? 0 : size(d) + 12);
    const shift = (covers(left, (d) => d.offsetWidth) - covers(right, (d) => d.offsetWidth)) / 2;
    v.camera.setViewOffset(w, h, -shift, covers(bottom, (d) => d.offsetHeight) / 2, w, h);
    v.camera.zoom = Math.min(1, (1.4 * w) / h); // portrait (phone): widen so the base fits across
    v.camera.updateProjectionMatrix();
    v.render();
  };
  window.addEventListener('resize', fit); // after the viewer's own resize handler
  document.fonts.ready.then(fit); // the strip's height is in its font
  fit();
}

// The control page's view, centered in the part of the screen its windows
// leave free: cover() -> {top, bottom, left, right} px covered (a phone:
// win/phone.js), or null (the desk's windows float over a centered view).
// The projection center moves to that part's center, and the zoom fits the
// machine to it (portrait: to its width). -> refit(), for when it changes.
export function frameIn(v, cover) {
  const fit = () => {
    const w = window.innerWidth, h = window.innerHeight;
    const c = cover() ?? { top: 0, bottom: 0, left: 0, right: 0 };
    const rw = Math.max(1, w - c.left - c.right), rh = Math.max(1, h - c.top - c.bottom);
    const dx = (c.right - c.left) / 2, dy = (c.bottom - c.top) / 2;
    v.camera.setViewOffset(w, h, dx, dy, w, h);
    v.camera.zoom = Math.min(1, rh / h, (1.4 * rw) / h);
    v.camera.updateProjectionMatrix();
    v.render();
  };
  window.addEventListener('resize', fit); // after the viewer's own resize handler
  fit();
  return fit;
}
