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
import { num, show } from 'hwc/ui/format.js';
import { words } from './hostwords.js';
import { powerView } from './power/view.js';
import { ang, dist } from './units.js';
import { WHY } from './gate/gate.js';
import { BOOTING, machineOn, stateOf } from './gate/powerstate.js';

// hello → status's balance inputs (the page passes them where it passes the mode and goal)
export function balanceInputs(h) {
  const settle = h.judge?.settle; // (balance needs only this; the catch page's judge reads its other fields too)
  return { target: h.balance?.target ?? [0, 0], settle: Number.isFinite(settle) ? settle : NaN };
}

const SETTLED = 0.05; // mm and deg: closer counts as there (the servos' P droop is ~0.02 mm)

function detail(f) {
  if (!f.sim)
    return `host ${f.host.mode}`;
  return `simulated · real time ×${num(f.rt, 2)}${f.sim.behind ? ' (this computer is behind)' : ''}`;
}

export function status(f, { mode, goal = null, target, settle }) {
  const h = f.host, d = detail(f);
  return doubted(f, hostLine(f, h, d) ?? modeLine(h, d, { mode, goal, target, settle, f }));
}

// the IMU tilt watch (host/calrun/tiltwatch.py): at rest the plate IMU's tilt disagrees with the encoders' FK for CONFIRM_HOLDS looks in a row, so the zeros are doubted; told over whatever else is said
function doubted(f, line) {
  const tilt = f.cal?.tilt;
  if (tilt?.status !== 'doubt')
    return line;
  return { ...line, tone: 'alarm', say: `zeros doubted: the plate IMU's tilt disagrees with the encoders (CLI: ${tilt.next}). ${line.say}` };
}

// the host's own state, before any mode: booting, a fault (folded or lost pose), the drives off, planning a way; else null
function hostLine(f, h, d) {
  if (h.power && h.power.state === BOOTING)
    return { ...powerView(h.power), detail: d }; // no reads yet: not lost
  if (h.lost && h.folded)
    return { text: 'leg folded', tone: 'alarm', detail: d,
    say: `${h.lost}. The host holds the cranks and refuses Enable` };
  if (h.lost)
    return { text: 'pose unknown', tone: 'alarm', detail: d,
    say: `the encoders' crank angles fit no platform pose: the host holds the cranks and refuses Enable (${h.lost})` };
  if (!machineOn(f))
    return { ...powerView({ drives: [], ...h.power, state: stateOf(f) }), detail: d }; // no mode drives it; no state: unknown, never driving
  if (h.certifying)
    return { text: `planning…${h.certifying.percent == null ? '' : ` ${h.certifying.percent} %`}`, tone: 'hot', detail: d,
    say: `${h.certifying.stage ?? 'starting'}: the way is certified on the motion space's meshes and planned, off the host's tick `
      + '(~0.1 s; seconds for a way out of where it rests); the host holds meanwhile' };
  return null;
}

// the page's mode: idle, an unreachable command, then the script, the balance or the motion modes
function modeLine(h, d, { mode, goal, target, settle, f }) {
  if (mode === 'idle')
    return { text: 'holding', tone: 'cool', detail: d, say: 'on, holding where it stands: pick a mode' };
  if (h.unreachable)
    return { text: 'holding', tone: 'alarm', detail: d,
    say: 'a leg cannot reach the commanded pose: the host keeps sending the last reachable one' };
  if (mode === 'script')
    return scriptLine(h, d);
  if (mode === 'balance')
    return balanceLine(h, d, f, target, settle);
  return motionLine(h, d, mode, goal);
}

function scriptLine(h, d) {
  const s = h.script;
  if (!s)
    return { text: 'ready', tone: 'cool', detail: d, say: 'pick a saved routine, Move home, Run: it runs as compiled, from home' };
  if (s.elapsed < 0)
    return { text: 'going home', tone: 'hot', detail: d, say: `then ${s.name}` };
  if (s.elapsed < s.T)
    return { text: `running ${s.name}`, tone: 'hot', detail: d,
    say: `streamed as written: ${show(words.f5Hz)} Hz crank angles to the drives` };
  return { text: 'done', tone: 'fine', detail: d, say: `${s.name} ended; the host holds its last pose` };
}

// the ball against the target: balanced inside the judge's settle distance
function balanceLine(h, d, f, target, settle) {
  if (!Number.isFinite(settle))
    return { text: 'not judged', tone: 'cool', detail: d, say: 'hello gives no settle threshold (hello.judge): balance is not judged' };
  const ball = f.sim ? f.sim.ball : undefined; // undefined: a real machine (no world to ask)
  if (!h.est || h.est.ok === false || !h.est.pos)
    return ball === null
    ? { text: 'no ball', tone: 'cool', detail: d, say: 'Place one (the Pitcher’s Place: the simulated world’s hand)' }
    : { text: 'looking', tone: 'cool', detail: d, say: 'the camera has not found the ball yet' };
  const goalXY = h.est.target ?? target;
  const r = Math.hypot(h.est.pos[0] - goalXY[0], h.est.pos[1] - goalXY[1]);
  const v = h.est.vel ? Math.hypot(...h.est.vel) : NaN;
  return r < settle
    ? { text: 'balanced', tone: 'fine', detail: d, say: `ball ${num(r, 1)} mm from the target, ${num(v)} mm/s` }
    : { text: 'balancing', tone: 'hot', detail: d, say: `ball ${num(r, 1)} mm from the target, ${num(v)} mm/s` };
}

// the pose's own motion: at the motion space's limit, a move under way, at the goal, or the mode's waiting and tracking lines
function motionLine(h, d, mode, goal) {
  if (h.limit)
    return { text: 'at the limit', tone: 'hot', detail: d,
    say: outOfReach(`outside the motion space (${h.limit}): the host goes as far as it can`) };
  if (h.move)
    return { text: `moving ${num(100 * h.move.progress)} %`, tone: 'hot', detail: d,
    say: 'minimum-jerk move: zero speed and acceleration at both ends, timed by the busiest drive' };
  if (goal && dist(h.pose, goal) < SETTLED && ang(h.pose, goal) < SETTLED)
    return { text: 'at target', tone: 'fine', detail: d,
    say: `within ${SETTLED} mm / ${SETTLED}° of the target, held against gravity` };
  if (mode === 'move')
    return { text: 'waiting for Go', tone: 'cool', detail: d,
    say: 'the ghost shows the target; Go plans the smoothest move at the set speed' };
  return { text: 'tracking', tone: 'cool', detail: d,
    say: `the host shapes the slider target into ${show(words.f5Hz)} Hz crank angles the drives can follow` };
}

// The page's gate is gate/gate.js (one store, one reasons table): WHY and LEASED come from there.
// the row of hello.verbs for type (and action), or null: whether this hub takes it (no kind flags)
export { has } from "./verbmsg.js"; // the verb rows live in verbmsg.js (power.js imports them from there: no status <-> power cycle)
// the one format of a target the host cannot reach (target.js, pose.js)
export const outOfReach = (reason) => `out of reach: ${reason}`;
// the Target's line under its sliders: what they do now (a reason when they are locked). A Move draft is not sent
// until Go: paused, it is asked for its walls on Resume (main.js), so its line says that
export const PAUSED_DRAFT = 'Paused: applies on Resume';
export const targetHint = (mode, why) => {
  if (mode === 'stream')
    return why ?? 'Stream: live';
  return why === WHY.paused ? PAUSED_DRAFT : 'draft: Go to send';
};

// The timeline under the pose strip: a move's or a script's progress, else null.
export function progress(f) {
  const { move, script } = f.host;
  if (move)
    return { f: move.progress, label: `${num(move.progress * move.T, 2)}/${num(move.T, 2)} s` };
  if (script && script.elapsed >= 0) {
    const s = Math.min(script.elapsed, script.T);
    return { f: s / script.T, label: `${num(s, 2)}/${num(script.T, 2)} s` };
  }
  return null;
}

// The Now panel's color for a status {text, tone}: one per kind of state —
// moving (on its way: amber), holding (there: green), stopped (braked or
// waiting: sky), off (not driven: grey), fault (red). The tone says most of
// it; the power states say the rest (a stop is waiting, not under way).
const OFF = new Set(['off', 'offline', 'idle', '…', '–', 'booting']); // nothing drives it (yet)
// The display kind of a status line (text and tone, as powerView and the page's words say them: not the power state, which is
// powerstate.js). A line the kinds do not name is 'unknown': it is not drawn as stopped (the color says nothing it does not know).
export function kindOf({ text, tone }) {
  if (tone === 'alarm')
    return 'fault';
  if (OFF.has(text))
    return 'off';
  if (text === 'stopped' || text === 'at the limit' || /^waiting/.test(text))
    return 'stopped'; // braked; held at the motion space's edge; waiting (for Go, for a Run)
  if (text === 'holding' || tone === 'fine')
    return 'holding';
  if (tone === 'hot' || text === 'tracking')
    return 'moving'; // tracking: following the streamed target
  return 'unknown';
}
