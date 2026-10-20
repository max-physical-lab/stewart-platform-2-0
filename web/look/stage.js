// Studio look of the 3D scene, shared by both pages: image-based lighting
// (RoomEnvironment, so metal parts reflect), a warm key light with soft PCF
// shadows, a cool fill and a rim light behind (edges separate from the
// background), a pedestal disc under the machine and a contact-shadow floor.
// Colors come from the CSS tokens (look/tokens.css --stage-*), so the theme
// lives in one place; watchTheme(render) follows theme changes. Tone mapping
// and occlusion are shared/render.js; per-part reflection strength is
// shared/materials.js. `tier` (render.js quality()): 'low' gets a smaller shadow map.
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';

const ENV = 0.3; // the pedestal's environment reflection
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
const KEY_OFFSET = new THREE.Vector3(260, -320, 700); // key light, from the model center (mm)
const SHADOW_MARGIN = 60; // mm around the model (the plate moves ~±40 mm)

export function createStage(renderer, scene, tier = 'high') {
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap; // reads shadow.radius (PCFSoft is a fixed kernel)
  // the shadow pass is a second draw of the model: drawn only when the model
  // moved (moved()), not when only the camera did; version(): counts moves
  // (what else depends on the model: control/eyeview.js); shadowStale(): the
  // model moved since the map was last drawn
  renderer.shadowMap.autoUpdate = false;
  let stale = true, version = 0, last = -Infinity;
  const moved = () => { stale = true; version++; };
  // Before a draw: refresh the shadow map if the model moved, at most once
  // every `every` ms (0: at once). Returns the ms until a held-back refresh
  // is due (the caller draws again then), else 0.
  function shadows(now, every = 0) {
    if (!stale) return 0;
    if (now - last < every) return every - (now - last);
    renderer.shadowMap.needsUpdate = true;
    stale = false;
    last = now;
    return 0;
  }
  // reflections: a prefiltered RoomEnvironment (a lost context takes it along)
  function environment() {
    const pmrem = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment(renderer);
    room.rotation.x = Math.PI / 2; // the room is Y-up; its ceiling light goes to +Z
    scene.environment?.dispose();
    scene.environment = pmrem.fromScene(room, 0.04).texture;
    room.dispose();
    pmrem.dispose();
  }
  environment();
  renderer.domElement.addEventListener('webglcontextrestored', () => { environment(); moved(); });

  const hemi = new THREE.HemisphereLight(0xf2f6ff, 0x8a8782, 0.3); // cool sky, warm-grey bounce
  hemi.position.set(0, 0, 1); // sky up in this Z-up scene
  scene.add(hemi);
  const key = new THREE.DirectionalLight(0xfff1de, 2.2); // warm
  key.position.copy(KEY_OFFSET);
  key.castShadow = true;
  const map = tier === 'low' ? 1024 : 2048;
  key.shadow.mapSize.set(map, map);
  key.shadow.radius = tier === 'low' ? 3 : 5; // PCF blur: penumbra width
  key.shadow.blurSamples = tier === 'low' ? 6 : 12;
  key.shadow.bias = -0.0004;
  key.shadow.normalBias = 0.6;
  scene.add(key, key.target);
  const fill = new THREE.DirectionalLight(0xdfe8ff, 0.5); // cool, no shadow
  fill.position.set(-400, 300, 250);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(0xe6efff, 0.9); // from behind-above the model: edge light
  rim.position.set(-300, 500, 450);
  scene.add(rim);

  const disc = new THREE.Mesh(new THREE.CircleGeometry(1, 96), new THREE.MeshStandardMaterial({
    roughness: 0.85, metalness: 0, envMapIntensity: ENV, transparent: true, alphaMap: feather() }));
  disc.receiveShadow = true;
  // the floor only carries the shadow's alpha: no depth, so the occlusion pass (render.js) sees the pedestal, not a plane
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShadowMaterial({ depthWrite: false }));
  floor.receiveShadow = true;
  const ground = new THREE.Group();
  ground.name = 'stage';
  ground.add(floor, disc);
  scene.add(ground);

  // Shadow frustum: the model's box (plus margin) seen from the key light.
  function fitShadow(box) {
    const cam = key.shadow.camera;
    cam.position.copy(key.position);
    cam.lookAt(key.target.position);
    cam.updateMatrixWorld();
    const lo = new THREE.Vector3(Infinity, Infinity, Infinity), hi = lo.clone().negate();
    for (let i = 0; i < 8; i++) {
      const p = new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y,
        i & 4 ? box.max.z : box.min.z).applyMatrix4(cam.matrixWorldInverse);
      lo.min(p); hi.max(p);
    }
    Object.assign(cam, { left: lo.x - SHADOW_MARGIN, right: hi.x + SHADOW_MARGIN,
      bottom: lo.y - SHADOW_MARGIN, top: hi.y + SHADOW_MARGIN,
      near: Math.max(1, -hi.z - SHADOW_MARGIN), far: -lo.z + SHADOW_MARGIN });
    cam.updateProjectionMatrix();
  }

  // Where the shadow camera's box meets the plane at height z (xy bounds), or null.
  function footprint(z) {
    const cam = key.shadow.camera, P = [];
    const C = Array.from({ length: 8 }, (_, i) => new THREE.Vector3(i & 1 ? cam.right : cam.left,
      i & 2 ? cam.top : cam.bottom, i & 4 ? -cam.far : -cam.near).applyMatrix4(cam.matrixWorld));
    for (let i = 0; i < 8; i++) {
      for (const b of [1, 2, 4]) {
        if (i & b) continue; // each of the 12 edges once
        const a = C[i], d = C[i | b], t = (z - a.z) / (d.z - a.z);
        if (t >= 0 && t <= 1) P.push(new THREE.Vector2(a.x + t * (d.x - a.x), a.y + t * (d.y - a.y)));
      }
    }
    return P.length ? new THREE.Box2().setFromPoints(P) : null;
  }

  // Fit the floor, pedestal, key light and shadow frustum to a loaded model;
  // its meshes receive shadows (reflection strength: materials.js; whether a part
  // casts a shadow follows its opacity: parts.js).
  function adopt(root) {
    root.traverse((o) => {
      if (!o.isMesh) return;
      o.receiveShadow = true;
    });
    const box = new THREE.Box3().setFromObject(root), size = box.getSize(new THREE.Vector3());
    const r = 0.5 * Math.hypot(size.x, size.y), c = box.getCenter(new THREE.Vector3());
    disc.scale.setScalar(r * 0.8);
    disc.position.set(c.x, c.y, box.min.z - 1.5); // just under the base, no z-fighting
    key.target.position.copy(c);
    key.position.copy(c).add(KEY_OFFSET);
    fitShadow(box);
    // the floor only shows shadows: past the shadow camera's box it is clear
    // (alpha 0), so it is cut to that box's footprint (same image, fewer pixels shaded)
    const zf = box.min.z - 2, half = r * 6;
    const area = new THREE.Box2(new THREE.Vector2(c.x - half, c.y - half), new THREE.Vector2(c.x + half, c.y + half));
    const lit = footprint(zf);
    if (lit) area.intersect(lit.expandByScalar(1));
    const mid = area.getCenter(new THREE.Vector2()), span = area.getSize(new THREE.Vector2());
    floor.scale.set(Math.max(span.x, 1e-3), Math.max(span.y, 1e-3), 1);
    floor.position.set(mid.x, mid.y, zf);
    moved();
  }

  // Re-read the --stage-* tokens.
  function sync() {
    disc.material.color.set(token('--stage-disc') || '#8f9aa6');
    floor.material.opacity = +token('--stage-shadow') || 0.22;
  }
  sync();

  // Follow theme changes (system setting or <html data-theme>), then redraw.
  function watchTheme(render) {
    const again = () => { sync(); render(); };
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', again);
    new MutationObserver(again).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }

  return { adopt, sync, watchTheme, moved, shadows, version: () => version, shadowStale: () => stale, key, ground };
}
