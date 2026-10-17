// The pitcher's aim in the 3D scene, before a throw: the ball at its release
// point (see-through), its free fall to the plate at home (dashed, in the
// target / command color --amber) and a ring where it lands. Drag-free
// ballistics, so a sketch of the shot, not the host's run (air drag and the
// first bounce are the host's). The plate is at home while the pitcher aims.
const G = 9810; // mm/s²
const STEPS = 24;
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// Release point and fall (plate frame at home, mm): {release, land, t} for a
// throw {xy, height, v} of a ball of radius r, plate top at z = 0.
export function fall({ xy, height, v }, r) {
  const t = Math.sqrt((2 * height) / G);
  return { t, release: [xy[0], xy[1], r + height], land: [xy[0] + v[0] * t, xy[1] + v[1] * t, r] };
}

export function makeAim(app) {
  const { v, rig } = app, { THREE } = v;
  const [cx, cy] = rig.platform.center, top = rig.camera.home_plate_top.z; // the plate's top at home
  const root = new THREE.Group();
  root.name = 'catch-aim';
  root.visible = false;
  const mat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.35, depthWrite: false });
  const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat);
  const ringMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.9, depthWrite: false, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.85, 1, 48), ringMat);
  const pathGeo = new THREE.BufferGeometry();
  pathGeo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(3 * (STEPS + 1)), 3));
  const lineMat = new THREE.LineDashedMaterial({ dashSize: 4, gapSize: 3, transparent: true, opacity: 0.9 });
  const path = new THREE.Line(pathGeo, lineMat);
  path.frustumCulled = false;
  for (const o of [ball, ring, path]) o.renderOrder = 3;
  root.add(ball, ring, path);
  v.scene.add(root);
  const paint = () => {
    const c = token('--amber') || '#f1b35b';
    for (const m of [mat, ringMat, lineMat]) m.color.set(c);
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });

  return {
    // throw {xy, height, v}, ball radius r (mm)
    show(shot, r) {
      const { t, release, land } = fall(shot, r);
      const at = (p) => [cx + p[0], cy + p[1], top + p[2]];
      ball.position.set(...at(release));
      ball.scale.setScalar(r);
      ring.position.set(...at([land[0], land[1], 0.4]));
      ring.scale.setScalar(r * 0.8);
      const pos = pathGeo.attributes.position;
      for (let i = 0; i <= STEPS; i++) {
        const s = (t * i) / STEPS;
        pos.setXYZ(i, ...at([release[0] + shot.v[0] * s, release[1] + shot.v[1] * s, release[2] - 0.5 * G * s * s]));
      }
      pos.needsUpdate = true;
      path.computeLineDistances();
      root.visible = true;
      v.render();
    },
    hide() { root.visible = false; v.render(); },
  };
}
