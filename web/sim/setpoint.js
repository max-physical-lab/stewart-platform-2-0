// Streaming setpoint shaping on the host: the user's slider pose arrives at
// UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose
// at its own tick (800 Hz) before IK and F5. Per axis a critically damped
// second-order filter pulls toward the target,
//   a = ωn²(r − x) − 2ωn·v,
// and the step is held to what the drives can follow, in joint space on the
// actual motion (plan.js streamBudget, at home): the whole acceleration
// vector is scaled so no leg's motor acceleration (A·a) exceeds its room, then
// the whole velocity so no crank rate (J·v) exceeds W. Uniform scaling keeps
// the direction, so a single axis gets the full budget and several share it.
// ωn sets how quickly a held target is reached (≈ 4.7/ωn s to 1 %).
export const OMEGA = 25; // rad/s: ~0.19 s to settle on a released slider
const MAX_DT = 0.01; // s

// The largest s ≤ 1 with |Σ_k M_ik·u_k|·s ≤ cap_i for every row i.
function fit(M, u, cap) {
  let s = 1;
  M.forEach((row, i) => {
    const d = Math.abs(row.reduce((sum, m, k) => sum + m * u[k], 0));
    if (d * s > cap[i]) s = cap[i] / d;
  });
  return s;
}

// budget: {J, A, W, room} from plan.js streamBudget; start: initial pose.
export function makeStreamFilter({ J, A, W, room }, start = [0, 0, 0, 0, 0, 0], omega = OMEGA) {
  const x = [...start], v = new Array(6).fill(0), wCap = J.map(() => W);
  let target = [...start], last = null;

  // Advance the shaped setpoint to host time t (s); returns the pose.
  function at(t) {
    // a long gap (e.g. after a planned move held the setpoint) is not one
    // explicit-Euler step: the filter is at rest there anyway
    const dt = last === null ? 0 : Math.min(Math.max(0, t - last), MAX_DT);
    last = last === null ? t : Math.max(last, t); // a clock going back integrates nothing twice
    const a = x.map((xk, k) => omega * omega * (target[k] - xk) - 2 * omega * v[k]);
    const sa = fit(A, a, room);
    for (let k = 0; k < 6; k++) v[k] += sa * a[k] * dt;
    const sv = fit(J, v, wCap);
    for (let k = 0; k < 6; k++) { v[k] *= sv; x[k] += v[k] * dt; }
    return [...x];
  }

  return {
    at,
    set: (pose) => { target = [...pose]; }, // the latest command from the UI
    target: () => [...target],
    // Take over at a pose and velocity (pose units/s), aiming there: a planned
    // move handing over at its end (at rest) or cut short by a new stream.
    reset: (pose, vel = null) => {
      x.splice(0, 6, ...pose);
      v.splice(0, 6, ...(vel ?? [0, 0, 0, 0, 0, 0]));
      target = [...pose];
      last = null;
    },
    // Still on its way (faster than 1 µm/s or 0.001°/s on some axis).
    moving: () => v.some((vk) => Math.abs(vk) > 1e-3),
  };
}
