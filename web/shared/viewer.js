// Scene: renderer, studio stage (look/stage.js), Z-up camera presets, GLB
// loading. Adds no input handlers: the agent page stays read-only
// (window.twin); control.html attaches its own camera controls to `camera`
// and `target`.
// Renders on demand only: nothing animates between API calls, and rAF
// loops stall while the tab is hidden. coalesce: render() asks for a frame
// and the scene is drawn once in it, however many modules redrew for one
// change (the live model, the ghost, the camera); without it (the agent page)
// render() draws at once. flush(): draw a requested frame now (code running
// in an animation frame or a ResizeObserver, already past this frame's draw).
// moved(): the model changed (poses, visibility), so the next render also
// redraws the shadow map — a camera move alone does not. warm(): compile the
// scene's shaders ahead of the first draw that needs them. later(ms): a draw
// that soon (a view that skipped part of this one: shadows, control/eyeview.js).
// addPass(fn, first): fn runs inside every draw, before the main view (a second
// view rendered into the same context: control/eyeview.js); first: before the
// passes added so far (batch.js sync: what every view draws).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { createStage } from '../look/stage.js';
import { createRender } from './render.js';

// the interactive page (coalesce) redraws shadows at most every SHADOW_MS while the
// model moves: every other frame at 60 Hz (the shadow trails the model by at
// most a frame); the agent page redraws them with every draw (its captures are exact)
const SHADOW_MS = 29;
// home: [az, el (deg), dist (mm)]: view()'s default, and the control page's Home (control/camera.js)
const HOME_VIEW = [-60, 25, 900];

export function createViewer(container, { coalesce = false } = {}) {
  // alpha: the page's CSS background (light/dark theme) shows through. The
  // agent page keeps its last frame readable (canvas read-backs after an API call).
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true,
    preserveDrawingBuffer: !coalesce });
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 1, 1, 10000);
  camera.up.set(0, 0, 1);
  const target = new THREE.Vector3(0, 0, 60);
  const look = createRender(renderer, scene, camera, target); // tone mapping, occlusion, quality tier (render.js)
  const stage = createStage(renderer, scene, look.tier); // lights, reflections, shadows, pedestal (look/)
  let frame = 0, timer = 0, due = Infinity;
  const passes = [];
  // a draw within ms from now (a view that held back part of this one)
  const later = (ms) => {
    const at = performance.now() + ms;
    if (timer && at >= due) return;
    clearTimeout(timer);
    due = at;
    timer = setTimeout(() => { timer = 0; due = Infinity; render(); }, ms);
  };
  const draw = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    const wait = stage.shadows(performance.now(), coalesce ? SHADOW_MS : 0);
    if (wait) later(wait);
    for (const pass of passes) pass();
    look.draw(!!lens);
  };
  // a hidden page gets no animation frames: draw at once there
  const render = coalesce ? () => { if (document.hidden) draw(); else frame ||= requestAnimationFrame(draw); } : draw;
  const flush = () => { if (frame) draw(); };
  stage.watchTheme(render);
  // a restored context: the stage rebuilt its reflections and shadows (look/stage.js)
  renderer.domElement.addEventListener('webglcontextrestored', render);

  let lens = null; // { aspect } while looking through the rig camera

  // Full window, or the sensor's aspect letterboxed (tinted, so the image
  // edge is visible) while looking through the rig camera.
  function resize() {
    const W = window.innerWidth, H = window.innerHeight;
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio)); // DPR changes with monitor; a phone's 3 is 2.25× the pixels for no visible gain
    renderer.setSize(W, H);
    renderer.setScissorTest(!!lens);
    renderer.setClearColor(0x808080, lens ? 0.25 : 0);
    if (lens) {
      const w = Math.min(W, H * lens.aspect), h = w / lens.aspect;
      renderer.setViewport((W - w) / 2, (H - h) / 2, w, h);
      renderer.setScissor((W - w) / 2, (H - h) / 2, w, h);
    }
    camera.aspect = lens ? lens.aspect : W / H;
    camera.updateProjectionMatrix();
    render(); // resizing cleared the canvas; resize events come before this frame's draw
  }
  window.addEventListener('resize', resize);
  resize();

  // az/el in degrees, az measured from +X toward +Y; dist in mm.
  function view(az = HOME_VIEW[0], el = HOME_VIEW[1], dist = HOME_VIEW[2], at = null) {
    if (lens) {
      lens = null;
      Object.assign(camera, { fov: 35, near: 1 });
      camera.up.set(0, 0, 1);
      resize();
    }
    if (at) target.set(at[0], at[1], at[2]);
    const a = THREE.MathUtils.degToRad(az), e = THREE.MathUtils.degToRad(el);
    camera.position.set(
      target.x + dist * Math.cos(e) * Math.cos(a),
      target.y + dist * Math.cos(e) * Math.sin(a),
      target.z + dist * Math.sin(e));
    camera.lookAt(target);
    render();
  }

  // Look through a pinhole camera (rig.json `camera`: position, dir, up,
  // fov_v_deg, resolution). Pure pinhole: the acrylic slabs' refraction is
  // not rendered (see rig.json camera.home_plate_top). view() leaves it.
  function eye({ position, dir, up, fov_v_deg: fov, resolution: [w, h] }) {
    lens = { aspect: w / h };
    Object.assign(camera, { fov, near: 0.5 });
    camera.position.set(position[0], position[1], position[2]);
    camera.up.set(up[0], up[1], up[2]);
    camera.lookAt(position[0] + dir[0], position[1] + dir[1], position[2] + dir[2]);
    resize();
  }

  // Load a GLB (its url, or its bytes: an ArrayBuffer, boot.js counts them as
  // they download); returns Map(node name -> Mesh). Node names are part ids.
  async function load(src) {
    const loader = new GLTFLoader();
    const gltf = await (typeof src === 'string' ? loader.loadAsync(src) : loader.parseAsync(src, ''));
    const meshes = new Map();
    gltf.scene.traverse((o) => { if (/** @type {any} */ (o).isMesh) meshes.set(o.name, o); });
    return meshes;
  }

  // Compile the scene's shaders now, in parallel where the browser can
  // (KHR_parallel_shader_compile), instead of in the first draw that needs them.
  // Fire and forget: a draw before it is done links what is left as before.
  const warm = () => { renderer.compileAsync(scene, camera); };

  view();
  return { warm, THREE, scene, camera, target, renderer, stage, look, load, view, eye, render, flush, moved: stage.moved,
    later, homeView: HOME_VIEW, addPass: (fn, first = false) => (first ? passes.unshift(fn) : passes.push(fn)) };
}
