// The ball's path over the last second (Balance mode): a line through its
// centers, in the scene's frame (mm), in the actual color --sky. Not in the
// camera window's shot. No input handling.
import { policy } from 'hwc/control/policy.js';
import { timing } from '../timing.js';
import { token } from 'hwc/shared/tokens.js';

const SPAN = timing.trail.spanS; // s of path kept
const MAX = 512; // points (frames come at ~60 Hz: room to spare)

// How many of the oldest of n times (ascending) fall out of the last `span` s at t.
export function stale(times, n, t, span = SPAN) {
  let i = 0;
  while (i < n && t - times[i] > span)
    i++;
  return i;
}

export function makeTrail(v) {
  const { THREE, scene } = v;
  const times = new Float64Array(MAX), pos = new Float32Array(3 * MAX);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setDrawRange(0, 0);
  const mat = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.8 });
  const paint = () => mat.color.set(token('--sky'));
  paint();
  v.stage.watchTheme(() => {
    paint();
    v.render();
  });
  const line = new THREE.Line(geo, mat);
  line.frustumCulled = false;
  line.userData.inShot = false;
  scene.add(line);
  let n = 0;

  const draw = () => {
    geo.setDrawRange(0, n);
    geo.attributes.position.needsUpdate = true;
  };
  return {
    // t: sim s; world: ball center mm | null (a gap: the path starts over)
    // Redrawn only when the line changes: a ball at rest adds and drops points where it is.
    push(t, world) {
      const same = (i, p) => pos[3 * i] === p[0] && pos[3 * i + 1] === p[1] && pos[3 * i + 2] === p[2];
      let changed = false;
      if (!world || (n && t < times[n - 1])) {
        changed = n > 0;
        n = 0;
      } // no ball, or a new run
      if (world) {
        const k = Math.max(stale(times, n, t), n + 1 - MAX); // out of the window, or of room
        for (let i = 0; i < k && !changed; i++)
          changed = !same(i, world);
        changed ||= n === 0 || !same(n - 1, world);
        if (k) {
          times.copyWithin(0, k, n);
          pos.copyWithin(0, 3 * k, 3 * n);
          n -= k;
        }
        times[n] = t;
        pos.set(world, 3 * n++);
      }
      draw();
      if (changed)
        v.render();
    },
    clear() {
      if (n)
      v.render();
      n = 0;
      draw();
    },
    show(on) {
      line.visible = on;
    },
  };
}
