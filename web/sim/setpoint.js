// Streaming setpoint shaping on the host: the user's slider pose arrives at
// UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose
// at its own tick (800 Hz) before IK and F5. Per axis, a critically damped
// second-order filter (no overshoot) with its speed and acceleration clamped
// to the limits the drives can follow (plan.js axisLimits):
//   a = clip(ωn²(r − x) − 2ωn·v, ±aMax),  v = clip(v + a·dt, ±vMax),  x += v·dt
// ωn sets how quickly a held target is reached (≈ 4.7/ωn s to 1 %).
export const OMEGA = 25; // rad/s: ~0.19 s to settle on a released slider

const clip = (x, m) => Math.min(Math.max(x, -m), m);

// limits: [[vMax, aMax] per axis] (pose units); start: initial pose.
export function makeStreamFilter(limits, start = [0, 0, 0, 0, 0, 0], omega = OMEGA) {
  const x = [...start], v = new Array(6).fill(0);
  let target = [...start], last = null;

  // Advance the shaped setpoint to host time t (s); returns the pose.
  function at(t) {
    const dt = last === null ? 0 : Math.max(0, t - last);
    last = t;
    for (let k = 0; k < 6; k++) {
      const [vMax, aMax] = limits[k];
      const a = clip(omega * omega * (target[k] - x[k]) - 2 * omega * v[k], aMax);
      v[k] = clip(v[k] + a * dt, vMax);
      x[k] += v[k] * dt;
    }
    return [...x];
  }

  return {
    at,
    set: (pose) => { target = [...pose]; }, // the latest command from the UI
    target: () => [...target],
    // Jump to a pose at rest (e.g. after a planned move hands over).
    reset: (pose) => { x.splice(0, 6, ...pose); v.fill(0); target = [...pose]; },
  };
}
