// Read-only scene: renderer, Z-up camera presets, part highlight/isolate.
// No user input handlers on purpose — the operator drives it via window.twin.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const HL = new THREE.Color(0xe0452b);

export function createViewer(container) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(300, -400, 600);
  scene.add(sun);
  const fill = new THREE.DirectionalLight(0xffffff, 0.8);
  fill.position.set(-300, 400, 200);
  scene.add(fill);
  const grid = new THREE.GridHelper(600, 24, 0x999999, 0xcccccc);
  grid.rotation.x = Math.PI / 2; // GridHelper is XZ; the model is Z-up
  grid.position.z = -80;
  scene.add(grid);

  const camera = new THREE.PerspectiveCamera(35, 1, 1, 10000);
  // Render on demand only: a read-only view has nothing to animate between
  // API calls, and rAF loops stall while the tab is hidden.
  const render = () => renderer.render(scene, camera);
  camera.up.set(0, 0, 1);
  const target = new THREE.Vector3(0, 0, 60);

  function resize() {
    const w = window.innerWidth, h = window.innerHeight;
    renderer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    render();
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

  const parts = new Map(); // id -> Mesh
  async function load(url) {
    const gltf = await new GLTFLoader().loadAsync(url);
    gltf.scene.traverse((o) => {
      if (!o.isMesh) return;
      o.material = o.material.clone();
      o.material.metalness = 0; // OCCT exports metallic PBR; render matte
      o.material.roughness = 0.75;
      o.userData.base = o.material.color.clone();
      parts.set(o.name, o);
    });
    scene.add(gltf.scene);
    render();
    return parts;
  }

  // Highlight `ids` in red; others dim (opacity) or hidden when isolate=true.
  function highlight(ids = [], { isolate = false, dim = 0.15 } = {}) {
    const sel = new Set(ids);
    for (const [id, m] of parts) {
      const on = sel.size === 0 || sel.has(id);
      m.visible = on || !isolate;
      m.material.color.copy(sel.has(id) ? HL : m.userData.base);
      m.material.transparent = !on;
      m.material.opacity = on ? 1 : dim;
      m.material.depthWrite = on;
    }
    render();
  }

  // Give each id a distinct hue (identification renders); others dim/hide.
  function colorize(ids, { isolate = true } = {}) {
    highlight(ids, { isolate });
    ids.forEach((id, i) => parts.get(id)?.material.color
      .setHSL((i * 0.618) % 1, 0.75, 0.5));
    render();
  }

  view();
  return { THREE, scene, camera, parts, load, view, highlight, colorize, render, renderer };
}
