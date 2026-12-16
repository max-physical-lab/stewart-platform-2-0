// The ball on the plate, drawn from the simulated world (control page live
// frames, replay recordings): MuJoCo's world × 1000 is the scene's frame
// (mm, Z up), its quaternion (w, x, y, z) the ball's own turn, shown by a
// band around it so a roll reads as a roll. Plus the host's estimate of the
// ball: a ring on the plate (plate frame mm, turned and moved with the
// plate's pose about the platform center). Both are in the camera window's
// shot (userData.inShot: eyecam.js). No input handling.
import { plateEuler, plateToWorld } from './kin/plate.js';

const LOOK = { golf: ['#f4f2ec', '#c9c4b8'], pingpong: ['#ff9a3c', '#d9741c'], tennis: ['#d4ec3c', '#b2c826'] };

function bandTexture(THREE, [base, band]) {
  const c = document.createElement('canvas');
  c.width = 256;
  c.height = 128;
  const g = c.getContext('2d');
  g.fillStyle = base;
  g.fillRect(0, 0, 256, 128);
  g.fillStyle = band;
  g.fillRect(0, 56, 256, 16); // the equator
  g.fillRect(60, 0, 8, 128); // and one meridian, so a spin about the poles shows too
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

// rig: rig JSON (the platform center); plateTop: mm from the plate frame's
// origin to its top surface.
export function makeBall(v, rig, plateTop) {
  const { THREE, scene } = v;
  const center = rig.platform.center;
  const mat = new THREE.MeshStandardMaterial({ roughness: 0.38, metalness: 0, envMapIntensity: 0.7 });
  const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 24), mat);
  ball.castShadow = true;
  ball.userData.inShot = true;
  const ring = new THREE.Mesh(new THREE.RingGeometry(5, 6.5, 40),
    new THREE.MeshBasicMaterial({ color: '#3a8ee6', transparent: true, opacity: 0.9, depthTest: false, toneMapped: false })); // a UI mark: its exact color
  ring.userData.inShot = false;
  ring.renderOrder = 10;
  ball.visible = ring.visible = false;
  scene.add(ball, ring);
  let kind = null, showEst = true;
  const was = new Float64Array(9).fill(NaN); // shown?, pos, quat, radius last set: an unchanged ball is no move
  let ringWas = []; // the estimate ring last drawn: [shown, x, y, ...pose]

  return {
    // world {pos mm, quat [w,x,y,z]} | null; kind golf|pingpong|tennis; radius mm
    set(world, k, radius) {
      const now = world ? [1, ...world.pos, ...world.quat, radius] : [0, 0, 0, 0, 0, 0, 0, 0, 0];
      if ((!world || k === kind) && now.every((x, i) => x === was[i]))
        return; // parked or at rest: no shadow or shot to redo
      was.set(now);
      ball.visible = !!world;
      if (world) {
        if (k !== kind) {
          kind = k;
          mat.map?.dispose();
          mat.map = bandTexture(THREE, LOOK[k] ?? LOOK.golf);
          mat.needsUpdate = true;
        }
        ball.scale.setScalar(radius);
        ball.position.set(...world.pos);
        const [w, x, y, z] = world.quat;
        ball.quaternion.set(x, y, z, w);
      }
      v.moved(); // its shadow, and the camera window
      v.render();
    },
    // Real-machine Balance: draw the ball resting on the tilted plate at plate-frame `xy` [x, y] mm (#1225)
    setAtPlate(xy, pose, radius, k = 'pingpong') {
      if (!xy || !pose || !radius) {
        this.set(null, k, radius || 20);
        return;
      }
      const p = plateToWorld(THREE, center, pose, [xy[0], xy[1], plateTop + radius]);
      this.set({ pos: [p.x, p.y, p.z], quat: [1, 0, 0, 0] }, k, radius);
    },
    // est: {pos [x, y] plate frame mm} | null, on the plate at `pose`
    // (redrawn when the ring changes: the same estimate on the same pose is no change)
    estimate(est, pose) {
      const show = !!est && showEst, now = show ? [1, est.pos[0], est.pos[1], ...pose] : [0];
      if (now.length === ringWas.length && now.every((x, i) => x === ringWas[i]))
        return;
      ringWas = now;
      ring.visible = show;
      v.render();
      if (!show)
        return;
      ring.position.copy(plateToWorld(THREE, center, pose, [est.pos[0], est.pos[1], plateTop + 0.3]));
      ring.setRotationFromEuler(plateEuler(THREE, pose));
    },
    showEstimate: (on) => {
      showEst = on;
      ringWas = [];
      if (!on)
      ring.visible = false;
    },
    dispose() {
      scene.remove(ball, ring);
      for (const m of [ball, ring]) {
        m.geometry.dispose();
        m.material.map?.dispose();
        m.material.dispose();
      }
      v.moved();
    },
  };
}
