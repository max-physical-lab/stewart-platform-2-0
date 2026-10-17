// What the control page says the machine is doing (the "What's happening"
// panel), from one host frame: pure, no DOM. The page reports the host's
// view — its setpoint, its encoders' pose, its ball estimate — and the
// simulated world's only where the real machine has nothing to say (rt).
//
// status(frame, {mode, goal, target}) -> {text, say, detail, tone}
//   mode: the page's mode (script | stream | move | balance); goal: the
//   operator's target pose (stream, move); target: where the balancer keeps
//   the ball (plate frame mm, hello.balance.target).
export const SETTLED = 0.05; // mm and deg: closer counts as there (the servos' P droop is ~0.02 mm)
export const SETTLE_MM = 5; // ball this close to the target: balanced (balance/scenarios.py)

const near = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) < SETTLED
  && Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))) < SETTLED;

export function detail(f) {
  if (!f.sim) return `host ${f.host.mode}`;
  return `simulated · real time ×${f.sim.rt.toFixed(2)}${f.sim.behind ? ' (this computer is behind)' : ''}`;
}

export function status(f, { mode, goal = null, target = [0, 0] }) {
  const h = f.host, d = detail(f);
  if (h.unreachable) return { text: 'holding', tone: 'alarm', detail: d,
    say: 'a leg cannot reach the commanded pose: the host keeps sending the last reachable one' };
  if (h.blocked) return { text: 'holding', tone: 'alarm', detail: d,
    say: 'the next step would collide or pass a joint limit: the host keeps the last safe pose' };
  if (mode === 'script') {
    const s = h.script;
    if (!s) return { text: 'ready', tone: 'cool', detail: d, say: 'pick a script, Run: the host goes home first' };
    if (s.elapsed < 0) return { text: 'going home', tone: 'hot', detail: d, say: `then ${s.name}` };
    if (s.elapsed < s.T) return { text: `running ${s.name}`, tone: 'hot', detail: d,
      say: 'streamed as written: 800 Hz crank angles to the drives' };
    return { text: 'done', tone: 'fine', detail: d, say: `${s.name} ended; the host holds its last pose` };
  }
  if (mode === 'balance') {
    const ball = f.sim ? f.sim.ball : undefined; // undefined: a real machine (no world to ask)
    if (!h.est) return ball === null
      ? { text: 'no ball', tone: 'cool', detail: d, say: 'Place or Drop one (the simulated world’s hand)' }
      : { text: 'looking', tone: 'cool', detail: d, say: 'the camera has not found the ball yet' };
    const r = Math.hypot(h.est.pos[0] - target[0], h.est.pos[1] - target[1]);
    const v = Math.hypot(...h.est.vel);
    return r < SETTLE_MM
      ? { text: 'balanced', tone: 'fine', detail: d, say: `ball ${r.toFixed(1)} mm from the target, ${v.toFixed(0)} mm/s` }
      : { text: 'balancing', tone: 'hot', detail: d, say: `ball ${r.toFixed(1)} mm from the target, ${v.toFixed(0)} mm/s` };
  }
  if (h.move) return { text: `moving ${(100 * h.move.progress).toFixed(0)} %`, tone: 'hot', detail: d,
    say: 'minimum-jerk move: zero speed and acceleration at both ends, timed by the busiest drive' };
  if (goal && near(h.pose, goal)) return { text: 'at target', tone: 'fine', detail: d,
    say: `within ${SETTLED} mm / ${SETTLED}° of the target, held against gravity` };
  if (mode === 'move') return { text: 'waiting for Go', tone: 'cool', detail: d,
    say: 'the ghost shows the target; Go plans the smoothest move at the set speed' };
  return { text: 'tracking', tone: 'cool', detail: d,
    say: 'the host shapes the slider target into 800 Hz crank angles the drives can follow' };
}

// The timeline under the pose strip: a move's or a script's progress, else null.
export function progress(f) {
  const { move, script } = f.host;
  if (move) return { f: move.progress, label: `${(move.progress * move.T).toFixed(2)}/${move.T.toFixed(2)} s` };
  if (script && script.elapsed >= 0) {
    const s = Math.min(script.elapsed, script.T);
    return { f: s / script.T, label: `${s.toFixed(2)}/${script.T.toFixed(2)} s` };
  }
  return null;
}
