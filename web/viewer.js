// Read-only scene: renderer, lights, Z-up camera presets, GLB loading.
// No user input handlers on purpose — the operator drives it via window.twin.
// Renders on demand only: nothing animates between API calls, and rAF
// loops stall while the tab is hidden.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

export function createViewer(container) {
  // alpha: the page's CSS background (light/dark theme) shows through.
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true,
    preserveDrawingBuffer: true });
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 1.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.3);
  sun.position.set(300, -400, 600);
  scene.add(sun);
  const fill = new THREE.DirectionalLight(0xffffff, 0.5);
  fill.position.set(-300, 400, 200);
  scene.add(fill);
  const grid = new THREE.GridHelper(600, 24, 0x888888, 0x888888);
  grid.material.transparent = true;
  grid.material.opacity = 0.35;
  grid.rotation.x = Math.PI / 2; // GridHelper is XZ; the model is Z-up
  grid.position.z = -80;
  scene.add(grid);

  const camera = new THREE.PerspectiveCamera(35, 1, 1, 10000);
  camera.up.set(0, 0, 1);
  const target = new THREE.Vector3(0, 0, 60);
  const render = () => renderer.render(scene, camera);

  let lens = null; // { aspect } while looking through the rig camera

  // Full window, or the sensor's aspect letterboxed (tinted, so the image
  // edge is visible) while looking through the rig camera.
  function resize() {
    const W = window.innerWidth, H = window.innerHeight;
    renderer.setPixelRatio(window.devicePixelRatio); // DPR changes with monitor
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
    render();
  }
  window.addEventListener('resize', resize);
  resize();

  // az/el in degrees, az measured from +X toward +Y; dist in mm.
  function view(az = -60, el = 25, dist = 900, at = null) {
    if (lens) {
      lens = null;
      Object.assign(camera, { fov: 35, near: 1 });
      camera.up.set(0, 0, 1);
      resize();
    }
    if (at) target.set(...at);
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
    camera.position.set(...position);
    camera.up.set(...up);
    camera.lookAt(position[0] + dir[0], position[1] + dir[1], position[2] + dir[2]);
    resize();
  }

  // Load a GLB; returns Map(node name -> Mesh). Node names are part ids.
  async function load(url) {
    const gltf = await new GLTFLoader().loadAsync(url);
    const meshes = new Map();
    gltf.scene.traverse((o) => { if (o.isMesh) meshes.set(o.name, o); });
    return meshes;
  }

  view();
  return { THREE, scene, camera, renderer, load, view, eye, render };
}
