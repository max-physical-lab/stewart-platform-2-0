// Studio look of the 3D scene, shared by both pages: image-based lighting
// (RoomEnvironment, so metal parts reflect), a key light with soft shadows,
// a pedestal disc under the machine and a contact-shadow floor. Colors come
// from the CSS tokens (look/tokens.css --stage-*), so the theme lives in one
// place; call sync() after the theme changes. No tone mapping: CAD colors
// stay as exported (parts are identified by them).
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const ENV = 0.55; // environment reflection strength (material.envMapIntensity)
// Radial alpha: solid to 60 % of the radius, fading out at the rim.
function feather() {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d'), grad = g.createRadialGradient(128, 128, 0, 128, 128, 128);
  grad.addColorStop(0.6, '#fff');
  grad.addColorStop(1, '#000');
  g.fillStyle = grad;
  g.fillRect(0, 0, 256, 256);
  return new THREE.CanvasTexture(c);
}

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function createStage(renderer, scene) {
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;
  pmrem.dispose();

  scene.add(new THREE.HemisphereLight(0xffffff, 0x9a9a9a, 0.35));
  const key = new THREE.DirectionalLight(0xffffff, 2.1);
  key.position.set(260, -320, 700);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.radius = 6;
  key.shadow.bias = -0.0004;
  key.shadow.normalBias = 0.6;
  Object.assign(key.shadow.camera, { left: -420, right: 420, top: 420, bottom: -420, near: 50, far: 2000 });
  scene.add(key, key.target);
  const fill = new THREE.DirectionalLight(0xffffff, 0.45);
  fill.position.set(-400, 300, 250);
  scene.add(fill);

  const disc = new THREE.Mesh(new THREE.CircleGeometry(1, 96), new THREE.MeshStandardMaterial({
    roughness: 0.85, metalness: 0, envMapIntensity: 0.3, transparent: true, alphaMap: feather() }));
  disc.receiveShadow = true;
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShadowMaterial());
  floor.receiveShadow = true;
  const ground = new THREE.Group();
  ground.name = 'stage';
  ground.add(floor, disc);
  scene.add(ground);

  // Fit the floor, pedestal and shadow frustum to a loaded model and give
  // its meshes shadows and reflections.
  function adopt(root) {
    root.traverse((o) => {
      if (!o.isMesh) return;
      o.castShadow = true;
      o.receiveShadow = true;
      o.material.envMapIntensity = ENV;
    });
    const box = new THREE.Box3().setFromObject(root), size = box.getSize(new THREE.Vector3());
    const r = 0.5 * Math.hypot(size.x, size.y), c = box.getCenter(new THREE.Vector3());
    disc.scale.setScalar(r * 0.8);
    disc.position.set(c.x, c.y, box.min.z - 1.5); // just under the base, no z-fighting
    floor.scale.setScalar(r * 12);
    floor.position.set(c.x, c.y, box.min.z - 2);
    key.target.position.copy(c);
    key.position.copy(c).add(new THREE.Vector3(260, -320, 700));
  }

  // Re-read the --stage-* tokens (after a theme change).
  function sync() {
    disc.material.color.set(token('--stage-disc') || '#8f9aa6');
    floor.material.opacity = +token('--stage-shadow') || 0.22;
  }
  sync();

  return { adopt, sync, key, ground };
}
