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
// redraws the shadow map — a camera move alone does not.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { createStage } from './look/stage.js';

export function createViewer(container, { coalesce = false } = {}) {
  // alpha: the page's CSS background (light/dark theme) shows through. The
  // agent page keeps its last frame readable (canvas read-backs after an API call).
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true,
    preserveDrawingBuffer: !coalesce });
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const stage = createStage(renderer, scene); // lights, reflections, shadows, pedestal (look/)

  const camera = new THREE.PerspectiveCamera(35, 1, 1, 10000);
  camera.up.set(0, 0, 1);
  const target = new THREE.Vector3(0, 0, 60);
  let frame = 0;
  const draw = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    renderer.render(scene, camera);
  };
  // a hidden page gets no animation frames: draw at once there
  const render = coalesce ? () => { if (document.hidden) draw(); else frame ||= requestAnimationFrame(draw); } : draw;
  const flush = () => { if (frame) draw(); };
  stage.watchTheme(render);
  // a restored context: the stage rebuilt its reflections and shadows (look/stage.js)
  renderer.domElement.addEventListener('webglcontextrestored', render);

  function resize() {
    renderer.setPixelRatio(window.devicePixelRatio); // DPR changes with monitor
    renderer.setSize(window.innerWidth, window.innerHeight);
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    render(); // resizing cleared the canvas; resize events come before this frame's draw
  }
  window.addEventListener('resize', resize);
  resize();

  // az/el in degrees, az measured from +X toward +Y; dist in mm.
  function view(az = -60, el = 25, dist = 900, at = null) {
    if (at) target.set(...at);
    const a = THREE.MathUtils.degToRad(az), e = THREE.MathUtils.degToRad(el);
    camera.position.set(
      target.x + dist * Math.cos(e) * Math.cos(a),
      target.y + dist * Math.cos(e) * Math.sin(a),
      target.z + dist * Math.sin(e));
    camera.lookAt(target);
    render();
  }

  // Load a GLB; returns Map(node name -> Mesh). Node names are part ids.
  async function load(url) {
    const gltf = await new GLTFLoader().loadAsync(url);
    const meshes = new Map();
    gltf.scene.traverse((o) => { if (o.isMesh) meshes.set(o.name, o); });
    return meshes;
  }

  view();
  return { THREE, scene, camera, target, renderer, stage, load, view, render, flush, moved: stage.moved };
}
