// Pose-command scenarios for the simulator: name -> {trajectory(t) -> offset
// [x,y,z mm, roll,pitch,yaw deg] added to home (motion_space.json's home,
// web/motion/home.js; sim.js simulate adds it), duration s, disturb(t) ->
// wrench on the platform (N, N·m) or null, label: one line for control.html}.
// push*: hold home and take a hand-sized push (10 N sideways / 0.5 N·m tilt)
// for 0.5 s, then let go.
const smooth = (u) => (u <= 0 ? 0 : u >= 1 ? 1 : u * u * (3 - 2 * u));
const move = (to, T) => (t) => to.map((x) => x * smooth(t / T));
// sine faded in over its first period (no velocity step at t = 0)
const sine = (amp, f) => (t) => amp.map((a) => a * smooth(t * f) * Math.sin(2 * Math.PI * f * t));

const step = (w, t0, t1) => (t) => (t >= t0 && t < t1 ? w : null);

export const SCENARIOS = {
  hold: { label: 'stand still at home', trajectory: () => [0, 0, 0, 0, 0, 0], duration: 0.3 },
  heave: { label: 'rise 20 mm in 0.5 s', trajectory: move([0, 0, 20, 0, 0, 0], 0.5), duration: 0.8 },
  tilt: { label: 'roll 12°, pitch −8° in 0.5 s', trajectory: move([0, 0, 0, 12, -8, 0], 0.5), duration: 0.8 },
  sway: { label: '1 Hz sine: x 15, z 8 mm, pitch 6°, yaw 10°', trajectory: sine([15, 0, 8, 0, 6, 10], 1), duration: 3 },
  fast: { label: '3 Hz sine: z 15 mm, roll 8° (at the drive limit)', trajectory: sine([0, 0, 15, 8, 0, 0], 3), duration: 2 },
  push: { label: '10 N sideways push for 0.5 s', trajectory: () => [0, 0, 0, 0, 0, 0], duration: 1, disturb: step([10, 0, 0, 0, 0, 0], 0.1, 0.6) },
  pushTilt: { label: '0.5 N·m tilting push for 0.5 s', trajectory: () => [0, 0, 0, 0, 0, 0], duration: 1, disturb: step([0, 0, 0, 0.5, 0, 0], 0.1, 0.6) },
};
