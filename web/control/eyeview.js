// What the camera under the cover (rig.json `camera`, twin/camera.py) sees,
// redrawn whenever the model moves: the picture of the user's pages' camera
// windows (the replay page's floating one, replay/eyecam.js; the control page's
// Camera panel, panels/camera.js). A pinhole at the spec FOV on the 4:3
// sensor; the acrylic's refraction is not rendered (rig.json
// camera.home_plate_top has its effect). Only the machine itself is in the
// shot, and what it would see on it (a ball: userData.inShot): no ghost,
// heat map, pedestal or pick glow; over it, the host's detection (mark).
//
// One WebGL context: the view is rendered into the corner of the main canvas
// just before the main view (viewer.addPass), copied out with drawImage while
// the drawing buffer is still valid, then the main view clears over it. The
// pass may be the draw that refreshes the shadow map, without what it hides:
// fine while nothing outside the model casts a shadow (ghost, heat: none).
import { el } from './ui.js';

const SHOT_MS = 29; // a moving model is shot at most this often: every other frame at 60 Hz
export const FOV_RANGE = [30, 150]; // deg across the spec's axis: a pinhole past ~150 is all stretched corners
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// -> {canvas, fov (the FOV row: label, slider, value, spec), setFov(deg),
//     show(on) (drawn only while shown), fit() (after its box changed), mark(px)}
// onFov(deg): the FOV chosen (to remember it).
export function eyeView(app, { onFov = (..._a) => {} } = {}) {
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
  const slider = el('input', { type: 'range', min: FOV_RANGE[0], max: FOV_RANGE[1], step: 1,
    title: `field of view across the sensor ${cam.fov_axis} (lens spec ${cam.fov_deg}°)` });
  const out = el('output');
  const spec = el('button', { class: 'btn', title: `back to the lens spec, ${cam.fov_deg}°` }, 'spec');
  const fov = el('label', { class: 'eyecam-fov' }, el('span', {}, `FOV ${cam.fov_axis.slice(0, 4)}`), slider, out, spec);

  // dirty: draw at the next main draw (shown, resized, theme, FOV); stale: the
  // mark changed, or the last shot was over a shadow map not yet redrawn
  let dirty = true, stale = false, on = true, sky, ink, font; // the theme's: the picture's sky, the mark's color and font
  const theme = () => {
    sky = token('--stage-sky') || '#e6e7e3';
    ink = token('--sky') || '#7cc3ee';
    font = token('--font-mono') || 'monospace';
  };
  theme();
  const redraw = () => { dirty = true; v.render(); };
  v.stage.watchTheme(() => { theme(); redraw(); });

  function setFov(deg) {
    const d = Number.isFinite(deg) ? Math.min(FOV_RANGE[1], Math.max(FOV_RANGE[0], deg)) : cam.fov_deg;
    eye.fov = vfov(d);
    eye.updateProjectionMatrix();
    slider.value = d;
    out.textContent = `${d}°`;
    out.className = d === cam.fov_deg ? '' : 'hot'; // not the lens we have
    spec.disabled = d === cam.fov_deg;
    onFov(d);
    redraw();
  }
  slider.addEventListener('input', () => setFov(+slider.value));
  spec.addEventListener('click', () => setFov(cam.fov_deg));

  // The canvas holds device pixels at its CSS width. Resizing a canvas
  // clears it, so only on a real change, and drawn at once: an observer runs
  // after this frame's draw, and a cleared canvas would be painted black.
  function fit() {
    const w = canvas.clientWidth, dpr = renderer.getPixelRatio();
    if (!w) return;
    const cw = Math.round(w * dpr), ch = Math.round((w * dpr * rh) / rw);
    if (cw !== canvas.width || ch !== canvas.height) {
      canvas.width = cw;
      canvas.height = ch;
      dirty = true;
    }
    v.render();
    v.flush();
  }
  new ResizeObserver(fit).observe(canvas);
  window.addEventListener('resize', fit); // DPR (zoom, another screen)

  // Inside every main draw. The camera is fixed to the frame, so its picture
  // only changes when the model moved (look/stage.js version()), the mark
  // did, the window or the theme changed, or it opened. A moving model is
  // shot at most every SHOT_MS, and not in a draw that also redraws the
  // shadow map (the two share out the frames); a held-back shot asks for a
  // later draw, so the last pose is always shown, with its shadow.
  const vp = new THREE.Vector4(), sc = new THREE.Vector4(), px = new THREE.Vector4();
  const clear = new THREE.Color(), black = new THREE.Color(0);
  const glowing = []; // a picked part's emissive (pick.js): a UI highlight, not in the shot
  let shot = -1, last = -Infinity; // the model's version in the last shot, and when
  v.addPass(() => {
    const buf = renderer.domElement, dpr = renderer.getPixelRatio();
    // a window with no pixels (a hidden tab or pane): nothing to copy from, draw when it has some
    if (!on || !canvas.width || !buf.width || !buf.height) return;
    const version = v.stage.version(), now = performance.now(), since = now - last;
    if (!dirty) {
      if (!stale && version === shot) return;
      const hold = since < SHOT_MS ? SHOT_MS - since : renderer.shadowMap.needsUpdate && since < 2 * SHOT_MS ? 1 : 0;
      if (hold) { v.later(hold); return; }
    }
    dirty = false;
    stale = v.stage.shadowStale(); // shot over a shadow map not yet redrawn: again once it is
    shot = version;
    last = now;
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
  // along its ray, so it lands right whatever FOV this view shows; the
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

  return {
    canvas, fov, setFov, fit, spec: cam,
    show(o) { on = o; if (o) redraw(); },
    mark(m) {
      if (m === seen || (m && seen && m[0] === seen[0] && m[1] === seen[1])) return;
      seen = m;
      stale = true;
      v.render();
    },
  };
}
