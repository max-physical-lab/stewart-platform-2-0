// A throw in the 3D scene: the ball at its release point (see-through), the
// host's predicted free flight (host/world/pitch.py describe: drag, spin; no
// contacts) as a line in the target / command color --amber, and a ring
// where it comes down through the plate's top. Before a throw it is the
// pitcher's preview (dashed); in flight the throw let go (solid), so the
// real ball (web/shared/ball.js) can be seen against what was predicted. Nothing
// here computes a flight: the points are the host's (world mm).
import { token } from 'hwc/shared/tokens.js';

const MAX = 2048; // arc points (the host sends ≤ 1200: 12 s at 10 ms)

// The line's points (flat, world mm) of a throw's arc [[t, x, y, z] …], at most MAX.
export function arcPoints(arc) {
  const n = Math.min(arc.length, MAX), out = new Float32Array(3 * n);
  for (let i = 0; i < n; i++)
    out.set(arc[i].slice(1, 4), 3 * i);
  return out;
}

export function makeAim(app) {
  const { v } = app, { THREE } = v;
  const root = new THREE.Group();
  root.name = 'catch-aim';
  root.visible = false;
  const mat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.35, depthWrite: false });
  const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16), mat);
  const ringMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.9, depthWrite: false, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.85, 1, 48), ringMat);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(3 * MAX), 3));
  geo.setDrawRange(0, 0);
  const dashed = new THREE.LineDashedMaterial({ dashSize: 6, gapSize: 4, transparent: true, opacity: 0.9 });
  const solid = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.55 });
  const path = new THREE.Line(geo, dashed);
  path.frustumCulled = false;
  for (const o of [ball, ring, path])
    o.renderOrder = 3;
  root.add(ball, ring, path);
  v.scene.add(root);
  const paint = () => {
    const c = token('--amber');
    for (const m of [mat, ringMat, dashed, solid])
      m.color.set(c);
  };
  paint();
  v.stage.watchTheme(() => {
    paint();
    v.render();
  });

  return {
    // t: a throw (host/emu/emuworld.py throw: p, arc, landing), r: the ball's radius mm; thrown: let go (solid), else a preview
    show(t, r, thrown = false) {
      ball.position.set(...t.p);
      ball.scale.setScalar(r);
      ball.visible = !thrown;
      const pts = arcPoints(t.arc), pos = geo.attributes.position;
      pos.array.set(pts);
      pos.needsUpdate = true;
      geo.setDrawRange(0, pts.length / 3);
      path.material = thrown ? solid : dashed;
      if (!thrown)
        path.computeLineDistances();
      ring.visible = !!t.landing;
      if (t.landing) {
        ring.position.set(t.landing.p[0], t.landing.p[1], t.landing.p[2] - r + 0.4); // the ball's bottom there
        ring.scale.setScalar(r * 0.8);
      }
      root.visible = true;
      v.render();
    },
    hide() {
      if (root.visible) {
      root.visible = false;
      v.render();
    }
    },
  };
}
