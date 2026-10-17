// Streaming setpoint shaping on the host: the user's slider pose arrives at
// UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose
// at its own tick (800 Hz) before IK and F5. Per axis a critically damped
// second-order filter pulls toward the target,
//   a = ωn²(r − x) − 2ωn·v,
// and the step is held to what the drives can follow, in joint space on the
// actual motion (plan.js streamBudget, at the setpoint's own pose, refreshed
// every REFRESH s while it moves): the whole acceleration
// vector is scaled so no leg's motor acceleration (A·a) exceeds its room, then
// the whole velocity so no crank rate (J·v) exceeds W. Uniform scaling keeps
// the direction, so a single axis gets the full budget and several share it.
// Taken over faster than W (a planned move cut short: its peak is ~2 W), the
// filter first brakes along v until the crank rates are back within W, never
// a jump in speed: as hard as the room left by the extra chatter, (over − 1)·C,
// allows (at least BRAKE_MIN of it), so the brake firms up as it slows.
// ωn sets how quickly a held target is reached (≈ 4.7/ωn s to 1 %).
export const OMEGA = 25; // rad/s: ~0.19 s to settle on a released slider
const MAX_DT = 0.01; // s
const BRAKE_MIN = 0.1; // of the room
// s of host time between budget evaluations while moving (a dynamics model,
// ~0.6 ms: ~7 % of a core): the crank rates overrun W by the change of J in
// between, measured 2 % at 8 ms on a fast stream at x = ±25 mm (4 % at 16, 8 %
// at 32); peak drive load barely moves with it (0.72 at 2–64 ms)
export const REFRESH = 8e-3;

// The largest s ≤ sMax with |Σ_k M_ik·u_k|·s ≤ cap_i for every row i.
function fit(M, u, cap, sMax = 1) {
  let s = sMax;
  M.forEach((row, i) => {
    const d = Math.abs(row.reduce((sum, m, k) => sum + m * u[k], 0));
    if (d * s > cap[i]) s = cap[i] / d;
  });
  return s;
}

// budget: {W, C, at(pose) -> {J, A, room} | null} from plan.js streamBudget;
// start: initial pose.
export function makeStreamFilter(budget, start = [0, 0, 0, 0, 0, 0], omega = OMEGA) {
  const { W, C } = budget, x = [...start], v = new Array(6).fill(0), wCap = new Array(6).fill(W);
  let target = [...start], last = null, local = null, since = -Infinity;
  // the budget at x, at most REFRESH s old while moving; past the edge of
  // reach (the host holds the last reachable setpoint) the last one stands
  const refresh = (t) => {
    if (local && (t - since < REFRESH || !(v.some((vk) => vk !== 0) || x.some((xk, k) => xk !== target[k])))) return;
    local = budget.at(x) ?? local;
    if (!local) throw new Error(`stream filter: no budget at ${x}`);
    since = t;
  };

  // Advance the shaped setpoint to host time t (s); returns the pose.
  function at(t) {
    // a long gap (e.g. after a planned move held the setpoint) is not one
    // explicit-Euler step: the filter is at rest there anyway
    const dt = last === null ? 0 : Math.min(Math.max(0, t - last), MAX_DT);
    last = last === null ? t : Math.max(last, t); // a clock going back integrates nothing twice
    refresh(last);
    const { J, A, room } = local;
    const over = 1 / fit(J, v, wCap, Infinity); // the fastest crank rate, in W
    if (over > 1) {
      // brake: dv = −s·v·dt with A·(s·v) at what the chatter leaves, stopping at W
      const left = room.map((r) => Math.max(BRAKE_MIN * r, r - (over - 1) * C));
      const s = fit(A, v, left, Infinity), keep = Math.max(1 - s * dt, 1 / over);
      for (let k = 0; k < 6; k++) { v[k] *= keep; x[k] += v[k] * dt; }
      return [...x];
    }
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
      since = -Infinity;
    },
    // Still on its way (faster than 1 µm/s or 0.001°/s on some axis).
    moving: () => v.some((vk) => Math.abs(vk) > 1e-3),
  };
}
