// Pose-command scenarios for the simulator: name -> {trajectory(t) -> pose
// [x,y,z mm, roll,pitch,yaw deg] relative to home, duration s, disturb(t) ->
// wrench on the platform (N, N·m) or null}. push*: hold home and take a
// hand-sized push (10 N sideways / 0.5 N·m tilt) for 0.5 s, then let go.
const smooth = (u) => (u <= 0 ? 0 : u >= 1 ? 1 : u * u * (3 - 2 * u));
const move = (to, T) => (t) => to.map((x) => x * smooth(t / T));
// sine faded in over its first period (no velocity step at t = 0)
const sine = (amp, f) => (t) => amp.map((a) => a * smooth(t * f) * Math.sin(2 * Math.PI * f * t));

const step = (w, t0, t1) => (t) => (t >= t0 && t < t1 ? w : null);

export const SCENARIOS = {
  hold: { trajectory: () => [0, 0, 0, 0, 0, 0], duration: 0.3 },
  heave: { trajectory: move([0, 0, 20, 0, 0, 0], 0.5), duration: 0.8 },
  tilt: { trajectory: move([0, 0, 0, 12, -8, 0], 0.5), duration: 0.8 },
  sway: { trajectory: sine([15, 0, 8, 0, 6, 10], 1), duration: 3 },
  fast: { trajectory: sine([0, 0, 15, 8, 0, 0], 3), duration: 2 },
  push: { trajectory: () => [0, 0, 0, 0, 0, 0], duration: 1, disturb: step([10, 0, 0, 0, 0, 0], 0.1, 0.6) },
  pushTilt: { trajectory: () => [0, 0, 0, 0, 0, 0], duration: 1, disturb: step([0, 0, 0, 0.5, 0, 0], 0.1, 0.6) },
};
