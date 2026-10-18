// Playback of a recorded run (host/record.py): the state at any time by
// interpolating between the recorded samples (5 ms apart), and a clock that
// runs at `speed` × real time while playing. onFrame(state) after every
// change: {t, i, pose, setpoint, joints, setpointJoints (6×6 rad: what is
// drawn there, the host's; no IK in the page), ball: {pos, quat}, truth, est}.
const lerp = (a, b, f) => a.map((x, k) => x + f * (b[k] - x));
const nlerp = (a, b, f) => { // quaternions (w, x, y, z), the shorter way round
  const s = a.reduce((d, x, k) => d + x * b[k], 0) < 0 ? -1 : 1;
  const q = a.map((x, k) => x + f * (s * b[k] - x)), n = Math.hypot(...q);
  return q.map((x) => x / n);
};

export function makePlayer(onFrame) {
  let run = null, now = 0, speed = 0.25, playing = false, raf = 0, wall = 0;

  // the sample index i with t[i] <= s < t[i + 1], and the fraction between
  function locate(s) {
    const t = run.t;
    let lo = 0, hi = t.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (t[m] <= s) lo = m; else hi = m; }
    return [lo, hi > lo ? Math.min(1, Math.max(0, (s - t[lo]) / (t[hi] - t[lo]))) : 0, hi];
  }

  function state(s) {
    const [i, f, j] = locate(s), mix = (key) => lerp(run[key][i], run[key][j], f);
    const legs = (key) => run[key][i].map((q, k) => lerp(q, run[key][j][k], f)); // continuous in time (host/record.py)
    const est = run.est[i][0] === null || run.est[j][0] === null ? null : { pos: mix('est') };
    return { t: s, i, pose: mix('pose'), setpoint: mix('setpoint'), joints: legs('joints'),
      setpointJoints: legs('setpoint_joints'), truth: mix('truth'), est,
      ball: { pos: mix('ball_pos'), quat: nlerp(run.ball_quat[i], run.ball_quat[j], f) } };
  }

  const end = () => run.t[run.t.length - 1];
  function seek(s) {
    if (!run) return;
    now = Math.min(end(), Math.max(run.t[0], s));
    onFrame(state(now));
  }

  function tick(ms) {
    raf = 0;
    if (!playing) return;
    const dt = wall ? (ms - wall) / 1000 : 0;
    wall = ms;
    seek(now + dt * speed);
    if (now >= end()) { playing = false; onFrame({ ...state(now), ended: true }); return; }
    raf = requestAnimationFrame(tick);
  }

  return {
    load(r) { run = r; playing = false; seek(r.t[0]); },
    play() {
      if (!run) return;
      if (now >= end()) seek(run.t[0]);
      playing = true;
      wall = 0;
      raf ||= requestAnimationFrame(tick);
    },
    pause() { playing = false; },
    playing: () => playing,
    seek,
    speed: (k) => { speed = k; },
    now: () => now,
  };
}
