// What the camera under the cover (rig JSON `camera`, twin/camera.py) sees, redrawn when the model moves: the picture of the
// replay page's eyecam (web/replay/eyecam.js) and the control page's Camera panel (panels/camera.js). The pinhole and the shot
// throttle are pure (eyeproj.js); the acrylic's refraction is not rendered. Only the machine and what it would see on it (a
// ball: userData.inShot) are shot; over it, the host's detection (mark).
// One WebGL context: the view is rendered into the corner of the main canvas just before the main view (viewer.addPass),
// copied out with drawImage while the drawing buffer is still valid, then the main view clears over it. The pass may be the
// draw that refreshes the shadow map, without what it hides: fine while nothing outside the model casts a shadow (ghost, heat: none).
import { setVar } from './style.js';
import { policy } from './policy.js';
import { el } from './ui.js';
import { token } from 'hwc/shared/tokens.js';
import { holdDraws, ndcOf, pixelDir } from './eyeproj.js'; // the pinhole and the shot throttle (pure)

// -> {canvas, show(on) (drawn only while shown), fit() (after its box changed), mark(px), spec (rig JSON camera)}
export function eyeView(app) {
  const { v, rig, parts } = app, { THREE, renderer, scene } = v;
  const cam = rig.camera;
  const [rw, rh] = cam.resolution;
  const eye = new THREE.PerspectiveCamera(cam.fov_v_deg, rw / rh, 0.5, 5000);
  eye.position.set(...cam.position);
  eye.up.set(...cam.up);
  eye.lookAt(...cam.position.map((p, i) => p + cam.dir[i]));
  eye.updateMatrixWorld();

  const canvas = setVar(el('canvas', { class: 'eyeview' }), '--aspect', `${rw} / ${rh}`);
  const ctx = canvas.getContext('2d', { alpha: false });

  // dirty: draw at the next main draw (shown, resized, theme); stale: the
  // mark changed, or the last shot was over a shadow map not yet redrawn
  let dirty = true, stale = false, on = true, sky, ink, font, size; // the theme's: the picture's sky, the mark's color, font and size (px)
  const theme = () => {
    sky = token('--stage-sky');
    ink = token('--sky');
    font = token('--font-mono');
    size = parseFloat(token('--text-data'));
  };
  theme();
  const redraw = () => { dirty = true; v.render(); };
  v.stage.watchTheme(() => { theme(); redraw(); });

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
  // only changes when the model moved (hwc/web/look/stage.js version()), the mark
  // did, the window or the theme changed, or it opened. A moving model is
  // shot at most every policy.eyeview.shot, and not in a draw that also redraws the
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
      const hold = holdDraws(since, policy.eyeview.shot, renderer.shadowMap.needsUpdate);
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

  // The host's detection (Balance mode): the pixel of its last frame, on the real lens, drawn along its ray and projected
  // by the view (a pinhole: the two differ by the slabs' shift, < ~1 mm). seen: [u, v] px | null | undefined (no overlay).
  let seen;
  function drawMark() {
    if (seen === undefined) return;
    const s = canvas.width / 320; // sizes as at the default width
    ctx.font = `${size * s}px ${font}`;
    ctx.fillStyle = ctx.strokeStyle = ink;
    ctx.lineWidth = 1.5 * s;
    if (seen === null) { ctx.fillText('ball not seen', 8 * s, 16 * s); return; }
    const [nx, ny] = ndcOf(pixelDir(cam, seen).map((c, i) => c + cam.position[i]), cam);
    const x = ((nx + 1) / 2) * canvas.width, y = ((1 - ny) / 2) * canvas.height, r = 9 * s;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 2 * Math.PI);
    for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      ctx.moveTo(x + dx * r * 0.5, y + dy * r * 0.5);
      ctx.lineTo(x + dx * r * 1.6, y + dy * r * 1.6);
    }
    ctx.stroke();
  }

  return {
    canvas, fit, spec: cam,
    show(o) { on = o; if (o) redraw(); },
    mark(m) {
      if (m === seen || (m && seen && m[0] === seen[0] && m[1] === seen[1])) return;
      seen = m;
      stale = true;
      v.render();
    },
  };
}
