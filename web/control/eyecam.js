// Live camera window of the user's page: what the camera under the cover
// (rig.json `camera`, twin/camera.py) sees, redrawn whenever the model moves.
// A pinhole at the spec FOV on the 4:3 sensor; the acrylic's refraction is
// not rendered (rig.json camera.home_plate_top has its effect). Only the
// machine itself is in the shot, and what it would see on it (a ball:
// userData.inShot): no ghost, heat map, pedestal or pick glow; over it, the
// host's detection of the ball (mark).
//
// A floating dark panel (look/kinds.css .floating: a grip in its title, a
// higher lift than the docked ones): drag it by its title, collapse it to
// the title, widen it from its corner, try another lens with the FOV slider
// (across the spec's axis, e.g. diagonal; "spec" goes back to the lens). Where it is, its
// width, FOV and whether it is open are remembered in this browser (a
// convenience: it works without).
//
// One WebGL context: the view is rendered into the corner of the main canvas
// just before the main view (viewer.addPass), copied out with drawImage while
// the drawing buffer is still valid, then the main view clears over it. The
// pass may be the draw that refreshes the shadow map, without what it hides:
// fine while nothing outside the model casts a shadow (ghost, heat: none).
import { el, settled, shut } from './ui.js';

const KEY = 'stewart.eyecam';
const MARGIN = 8; // px: the panel stays this far inside the window
const FOV_RANGE = [30, 150]; // deg across the spec's axis: a pinhole past ~150 is all stretched corners
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function recall() {
  try { return JSON.parse(localStorage.getItem(KEY)) ?? {}; } catch { return {}; }
}
function remember(state) {
  try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* private window: forget */ }
}

export function eyeCam(app) {
  const { v, rig, parts } = app, { THREE, renderer, scene } = v;
  const cam = rig.camera;
  const [rw, rh] = cam.resolution;
  // the lens is specified across one axis of the sensor; three wants the vertical FOV
  const span = { diagonal: Math.hypot(rw / rh, 1), horizontal: rw / rh, vertical: 1 }[cam.fov_axis];
  if (!span) throw new Error(`rig.json camera.fov_axis '${cam.fov_axis}': expected diagonal, horizontal or vertical`);
  const vfov = (deg) => (360 / Math.PI) * Math.atan(Math.tan((deg * Math.PI) / 360) / span);
  const eye = new THREE.PerspectiveCamera(cam.fov_v_deg, rw / rh, 0.5, 5000);
  eye.position.set(...cam.position);
  eye.up.set(...cam.up);
  eye.lookAt(...cam.position.map((p, i) => p + cam.dir[i]));
  eye.updateMatrixWorld();

  const canvas = el('canvas', { style: `aspect-ratio: ${rw} / ${rh}` });
  const ctx = canvas.getContext('2d', { alpha: false });
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' }, '–');
  const title = el('h2', { title: 'drag to move' }, el('span', {}, 'Camera ', el('small', {}, cam.model)),
    el('span', { class: 'grip', 'aria-hidden': 'true' }), toggle);
  const fov = el('input', { type: 'range', min: FOV_RANGE[0], max: FOV_RANGE[1], step: 1,
    title: `field of view across the sensor ${cam.fov_axis} (lens spec ${cam.fov_deg}°)` });
  const fovOut = el('output');
  const spec = el('button', { class: 'btn', title: `back to the lens spec, ${cam.fov_deg}°` }, 'spec');
  const view = el('div', { class: 'eyecam-view', title: 'drag the corner to resize' }, canvas,
    el('label', { class: 'eyecam-fov' }, el('span', {}, `FOV ${cam.fov_axis.slice(0, 4)}`), fov, fovOut, spec),
    el('p', {}, `${rw}×${rh} · lens ${cam.fov_deg}° ${cam.fov_axis} · pinhole, no refraction`));
  // folds both ways to its title (look/components.css .fold.x); the view keeps its size meanwhile
  const body = el('div', { class: 'fold x' }, el('div', {}, view));
  const root = el('section', { class: 'panel eyecam floating' }, title, body);
  document.body.append(root);

  // a phone: collapsed, at the bottom left (the docks fill the top; place() keeps it inside)
  const phone = window.innerWidth <= 640; // look/components.css
  const state = { x: phone ? 12 : 288, y: phone ? window.innerHeight : 56, w: 320, open: !phone, fov: cam.fov_deg,
    ...recall() };
  view.style.width = `${state.w}px`;
  const place = () => { // inside the window, also after it shrank
    state.x = Math.max(MARGIN, Math.min(state.x, window.innerWidth - root.offsetWidth - MARGIN));
    state.y = Math.max(MARGIN, Math.min(state.y, window.innerHeight - root.offsetHeight - MARGIN));
    root.style.left = `${state.x}px`;
    root.style.top = `${state.y}px`;
  };

  let dirty = true, sky, ink, font; // the theme's: the picture's sky, the mark's color and font
  const theme = () => {
    sky = token('--stage-sky') || '#e6e7e3';
    ink = token('--sky') || '#7cc3ee';
    font = token('--font-mono') || 'monospace';
  };
  theme();
  const redraw = () => { dirty = true; v.render(); };
  v.stage.watchTheme(() => { theme(); redraw(); });
  function open(on) {
    state.open = on;
    shut(body, !on);
    toggle.textContent = on ? '–' : '+';
    remember(state);
    if (on) redraw(); // drawn before it unfolds
  }
  toggle.addEventListener('click', () => open(!state.open));
  new ResizeObserver(place).observe(root); // kept inside the window as it unfolds

  function setFov(deg) {
    const d = Number.isFinite(deg) ? Math.min(FOV_RANGE[1], Math.max(FOV_RANGE[0], deg)) : cam.fov_deg;
    state.fov = d;
    eye.fov = vfov(d);
    eye.updateProjectionMatrix();
    fov.value = d;
    fovOut.textContent = `${d}°`;
    fovOut.className = d === cam.fov_deg ? '' : 'hot'; // not the lens we have
    spec.disabled = d === cam.fov_deg;
    remember(state);
    redraw();
  }
  fov.addEventListener('input', () => setFov(+fov.value));
  spec.addEventListener('click', () => setFov(cam.fov_deg));

  // drag by the title (not its button); pointer capture keeps the drag when the pointer outruns the panel
  let grab = null; // one pointer drags; a second finger is ignored
  title.addEventListener('pointerdown', (e) => {
    if (grab || e.button !== 0 || e.target.closest('button')) return;
    grab = { id: e.pointerId, dx: e.clientX - state.x, dy: e.clientY - state.y };
    title.setPointerCapture(e.pointerId);
    root.classList.add('dragging');
  });
  title.addEventListener('pointermove', (e) => {
    if (grab?.id !== e.pointerId) return;
    state.x = e.clientX - grab.dx;
    state.y = e.clientY - grab.dy;
    place();
  });
  const drop = (e) => {
    if (grab?.id !== e.pointerId) return;
    grab = null;
    root.classList.remove('dragging');
    remember(state);
  };
  title.addEventListener('pointerup', drop);
  title.addEventListener('pointercancel', drop);

  // The canvas holds device pixels at its CSS width. Resizing a canvas
  // clears it, so only on a real change, and drawn at once: an observer runs
  // after this frame's draw, and a cleared canvas would be painted black.
  function fit() {
    const w = view.clientWidth, dpr = renderer.getPixelRatio();
    if (!w) return;
    const cw = Math.round(w * dpr), ch = Math.round((w * dpr * rh) / rw);
    if (cw !== canvas.width || ch !== canvas.height) {
      canvas.width = cw;
      canvas.height = ch;
      dirty = true;
    }
    place();
    v.render();
    v.flush();
  }
  new ResizeObserver(() => {
    // the user's width (the corner handle writes it); a narrow window only clamps it (CSS max-width)
    const w = parseFloat(view.style.width);
    if (w && w !== state.w) { state.w = w; remember(state); }
    fit();
  }).observe(view);
  window.addEventListener('resize', fit); // DPR (zoom, another screen) and the window's edges

  // Inside every main draw. The camera is fixed to the frame, so its picture
  // only changes when the model moved (the shadow map's dirty flag says so:
  // look/stage.js moved()), the window or the theme changed, or it opened.
  const vp = new THREE.Vector4(), sc = new THREE.Vector4(), px = new THREE.Vector4();
  const clear = new THREE.Color(), black = new THREE.Color(0);
  const glowing = []; // a picked part's emissive (pick.js): a UI highlight, not in the shot
  v.addPass(() => {
    const buf = renderer.domElement, dpr = renderer.getPixelRatio();
    // a window with no pixels (a hidden tab or pane): nothing to copy from, draw when it has some
    if (!state.open || !canvas.width || !buf.width || !buf.height || !(dirty || renderer.shadowMap.needsUpdate)) return;
    dirty = false;
    const w = Math.min(canvas.width, buf.width), h = Math.min(canvas.height, buf.height);
    const hidden = scene.children.filter((o) => o.visible && o !== parts.root && !o.isLight && !o.userData.inShot);
    for (const o of hidden) o.visible = false;
    parts.root.traverse((m) => {
      if (m.isMesh && m.material.emissive && !m.material.emissive.equals(black)) {
        glowing.push([m.material, m.material.emissiveIntensity]);
        m.material.emissiveIntensity = 0;
      }
    });
    renderer.getClearColor(clear);
    const alpha = renderer.getClearAlpha(), scissored = renderer.getScissorTest();
    renderer.getViewport(vp);
    renderer.getScissor(sc);
    // a fractional DPR floors the viewport to a pixel less: copy what was drawn
    renderer.setViewport(0, 0, (w + 0.5) / dpr, (h + 0.5) / dpr);
    renderer.getCurrentViewport(px);
    renderer.setScissor(0, 0, (w + 0.5) / dpr, (h + 0.5) / dpr);
    renderer.setScissorTest(true);
    renderer.setClearColor(sky, 1);
    try {
      renderer.render(scene, eye);
      ctx.drawImage(buf, 0, buf.height - px.w, px.z, px.w, 0, 0, canvas.width, canvas.height);
      drawMark();
    } finally {
      for (const o of hidden) o.visible = true;
      for (const [mat, k] of glowing.splice(0)) mat.emissiveIntensity = k;
      renderer.setViewport(vp);
      renderer.setScissor(sc);
      renderer.setScissorTest(scissored);
      renderer.setClearColor(clear, alpha);
    }
  });

  // The host's detection (Balance mode): the pixel of the last frame it got,
  // on the real lens (rig.json fov_v_deg) and through the acrylic, drawn
  // along its ray, so it lands right whatever FOV this window shows; the
  // picture is a pinhole without refraction, so the two differ by the slabs'
  // shift (< ~1 mm on the plate). seen: [u, v] px | null (not seen) |
  // undefined (no overlay).
  let seen;
  const f = rh / 2 / Math.tan((cam.fov_v_deg * Math.PI) / 360); // the lens, px
  const right = new THREE.Vector3(...cam.right), up = new THREE.Vector3(...cam.up);
  const ray = new THREE.Vector3();
  function drawMark() {
    if (seen === undefined) return;
    const s = canvas.width / 320; // sizes as at the default width
    ctx.font = `${11 * s}px ${font}`;
    ctx.fillStyle = ctx.strokeStyle = ink;
    ctx.lineWidth = 1.5 * s;
    if (seen === null) { ctx.fillText('ball not seen', 8 * s, 16 * s); return; }
    ray.set(...cam.dir).addScaledVector(right, (seen[0] - rw / 2) / f).addScaledVector(up, -(seen[1] - rh / 2) / f);
    const p = ray.add(eye.position).project(eye); // NDC
    const x = ((p.x + 1) / 2) * canvas.width, y = ((1 - p.y) / 2) * canvas.height, r = 9 * s;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 2 * Math.PI);
    for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      ctx.moveTo(x + dx * r * 0.5, y + dy * r * 0.5);
      ctx.lineTo(x + dx * r * 1.6, y + dy * r * 1.6);
    }
    ctx.stroke();
  }

  setFov(+state.fov);
  settled(() => open(state.open)); // the remembered state, without its animation
  return {
    root, open, setFov,
    mark(m) {
      if (m === seen || (m && seen && m[0] === seen[0] && m[1] === seen[1])) return;
      seen = m;
      redraw();
    },
  };
}
