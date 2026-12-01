// What the control page says the machine is doing (the "What's happening"
// panel), from one host frame: pure, no DOM. The page reports the host's
// view — its setpoint, its encoders' pose, its ball estimate — and the
// simulated world's only where the real machine has nothing to say (rt).
//
// status(frame, {mode, goal, target, settle}) -> {text, say, detail, tone}
//   mode: the page's mode (idle | script | stream | move | balance); goal: the
//   operator's target pose (stream, move); target: where the balancer keeps
//   the ball (plate frame mm); settle: the judge's settle (mm: this close is
//   balanced), NaN when hello gives none (then balance says "not judged").
//   Both come from hello through balanceInputs (target: hello.balance.target,
//   settle: hello.judge.settle).
import { show, words } from './hostwords.js';
import { powerView } from './power.js';

// hello → status's balance inputs (the page passes them where it passes the mode and goal)
export function balanceInputs(h) {
  const settle = h.judge?.settle; // (balance needs only this: judgeOf gates on the catch page's fields too)
  return { target: h.balance?.target ?? [0, 0], settle: Number.isFinite(settle) ? settle : NaN };
}

const SETTLED = 0.05; // mm and deg: closer counts as there (the servos' P droop is ~0.02 mm)

const near = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) < SETTLED
  && Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))) < SETTLED;

function detail(f) {
  if (!f.sim) return `host ${f.host.mode}`;
  return `simulated · real time ×${f.rt.toFixed(2)}${f.sim.behind ? ' (this computer is behind)' : ''}`;
}

export function status(f, { mode, goal = null, target, settle }) {
  const h = f.host, d = detail(f);
  if (h.power && h.power.state === 'booting') return { ...powerView(h.power), detail: d }; // no reads yet: not lost
  if (h.lost && h.folded) return { text: 'leg folded', tone: 'alarm', detail: d,
    say: `${h.lost}. The host holds the cranks and refuses Enable` };
  if (h.lost) return { text: 'pose unknown', tone: 'alarm', detail: d,
    say: `the encoders' crank angles fit no platform pose: the host holds the cranks and refuses Enable (${h.lost})` };
  if (h.power && h.power.state !== 'on') return { ...powerView(h.power), detail: d }; // no mode drives it
  if (h.certifying) return { text: `planning…${h.certifying.percent == null ? '' : ` ${h.certifying.percent} %`}`, tone: 'hot', detail: d,
    say: `${h.certifying.stage ?? 'starting'}: the way is certified on the motion space's meshes and planned, off the host's tick `
      + '(~0.1 s; seconds for a way out of where it rests); the host holds meanwhile' };
  if (mode === 'idle') return { text: 'holding', tone: 'cool', detail: d, say: 'on, holding where it stands: pick a mode' };
  if (h.unreachable) return { text: 'holding', tone: 'alarm', detail: d,
    say: 'a leg cannot reach the commanded pose: the host keeps sending the last reachable one' };
  if (mode === 'script') {
    const s = h.script;
    if (!s) return { text: 'ready', tone: 'cool', detail: d, say: 'pick a script, Run: the host goes home first' };
    if (s.elapsed < 0) return { text: 'going home', tone: 'hot', detail: d, say: `then ${s.name}` };
    if (s.elapsed < s.T) return { text: `running ${s.name}`, tone: 'hot', detail: d,
      say: `streamed as written: ${show(words.f5Hz)} Hz crank angles to the drives` };
    return { text: 'done', tone: 'fine', detail: d, say: `${s.name} ended; the host holds its last pose` };
  }
  if (mode === 'balance') {
    if (!Number.isFinite(settle)) return { text: 'not judged', tone: 'cool', detail: d, say: 'hello gives no settle threshold (hello.judge): balance is not judged' };
    const ball = f.sim ? f.sim.ball : undefined; // undefined: a real machine (no world to ask)
    if (!h.est) return ball === null
      ? { text: 'no ball', tone: 'cool', detail: d, say: 'Place one (the Pitcher’s Place: the simulated world’s hand)' }
      : { text: 'looking', tone: 'cool', detail: d, say: 'the camera has not found the ball yet' };
    const r = Math.hypot(h.est.pos[0] - target[0], h.est.pos[1] - target[1]);
    const v = Math.hypot(...h.est.vel);
    return r < settle
      ? { text: 'balanced', tone: 'fine', detail: d, say: `ball ${r.toFixed(1)} mm from the target, ${v.toFixed(0)} mm/s` }
      : { text: 'balancing', tone: 'hot', detail: d, say: `ball ${r.toFixed(1)} mm from the target, ${v.toFixed(0)} mm/s` };
  }
  if (h.limit) return { text: 'at the limit', tone: 'hot', detail: d,
    say: outOfReach(`outside the motion space (${h.limit}): the host goes as far as it can`) };
  if (h.move) return { text: `moving ${(100 * h.move.progress).toFixed(0)} %`, tone: 'hot', detail: d,
    say: 'minimum-jerk move: zero speed and acceleration at both ends, timed by the busiest drive' };
  if (goal && near(h.pose, goal)) return { text: 'at target', tone: 'fine', detail: d,
    say: `within ${SETTLED} mm / ${SETTLED}° of the target, held against gravity` };
  if (mode === 'move') return { text: 'waiting for Go', tone: 'cool', detail: d,
    say: 'the ghost shows the target; Go plans the smoothest move at the set speed' };
  return { text: 'tracking', tone: 'cool', detail: d,
    say: `the host shapes the slider target into ${show(words.f5Hz)} Hz crank angles the drives can follow` };
}

// The page's gate (main.js gateOf): what it may send the host, and why it may not. gate {up, paused, off, lead}:
// up the link, paused the simulation (Pause, or asked), off the power, lead who else drives (lease.js leaseView: null when
// this page may: it holds the lease, or nobody does). Which controls exist at all is the hub's (has: hello.verbs).
export const WHY = { down: 'Not connected to the host', paused: 'Paused: Resume first', off: 'Power is off' };
export const LEASED = (who) => `Another page drives (${who}): Take control`;
export function gateFrom({ up, paused, off, lead = null }) {
  return { ok: !!up && !paused && !off && !lead, down: !up, paused: !!paused, off: !!off, lead: lead ?? null };
}
// why a control is unavailable, its first reason (null: available). off: power is a reason for it (the Pitcher's is not:
// the world runs without the drives); paused: the pause is (a release is taken paused); free: a verb every page may send
// (lease "free", E-stop, a script's Stop), so another page's lease is not a reason.
export function whyNot(g, { off = true, paused = true, free = false } = {}) {
  if (g.down) return WHY.down;
  if (paused && g.paused) return WHY.paused;
  if (!free && g.lead) return LEASED(g.lead);
  if (off && g.off) return WHY.off;
  return null;
}
// the row of hello.verbs for type (and action), or null: whether this hub takes it (no kind flags)
export const has = (hello, type, action = null) => (hello?.verbs ?? []).find((v) => v.type === type && (v.action ?? null) === action) ?? null;
// the one format of a target the host cannot reach (target.js, pose.js)
export const outOfReach = (reason) => `out of reach: ${reason}`;
// the Target's line under its sliders: what they do now (a reason when they are locked). A Move draft is not sent
// until Go: paused, it is asked for its walls on Resume (main.js), so its line says that
export const PAUSED_DRAFT = 'Paused: applies on Resume';
export const targetHint = (mode, why) => {
  if (mode === 'stream') return why ?? 'Stream: live';
  return why === WHY.paused ? PAUSED_DRAFT : 'draft: Go to send';
};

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

// The Now panel's color for a status {text, tone}: one per kind of state —
// moving (on its way: amber), holding (there: green), stopped (braked or
// waiting: sky), off (not driven: grey), fault (red). The tone says most of
// it; the power states say the rest (a stop is waiting, not under way).
const OFF = new Set(['off', 'offline', 'idle', '…', '–', 'booting']); // nothing drives it (yet)
export function stateOf({ text, tone }) {
  if (tone === 'alarm') return 'fault';
  if (OFF.has(text)) return 'off';
  if (text === 'stopped' || text === 'at the limit') return 'stopped'; // braked; held at the motion space's edge
  if (text === 'holding' || tone === 'fine') return 'holding';
  if (tone === 'hot' || text === 'tracking') return 'moving'; // tracking: following the streamed target
  return 'stopped';
}
