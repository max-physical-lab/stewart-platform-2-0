// What the machine is doing, in a word or two, from one host frame: pure, no DOM. The page reports the host's view (its setpoint, its
// encoders' pose, its ball estimate), and the simulated world's ball only where there is a simulated world.
//
// status(frame, {mode, goal, target, settle}) -> {text, tone}
//   mode: the page's mode (idle | script | stream | move | balance); goal: the sliders' pose (stream, move); target: where the
//   balancer keeps the ball (plate frame mm); settle: the judge's settle (mm: this close is balanced), NaN when hello gives none (then
//   balance says "not judged"). Both come from hello through balanceInputs. What is wrong is power/recovery.js trouble's, not this line's.
import { num } from 'hwc/ui/format.js';
import { makeView } from 'hwc/control/power/view.js';
import { NO_MACHINE, rowOf } from './gate/boardstate.js';

const { machineView, outOfReach } = makeView(rowOf, NO_MACHINE); // this machine's board words (gate/boardstate.js)
import { holdOf } from './power/recovery.js';
import { ang, dist } from 'hwc/control/units.js';
import { WHY } from 'hwc/control/gate/gate.js';
import { machineOn } from 'hwc/control/gate/powerstate.js';

// hello → status's balance inputs (the page passes them where it passes the mode and goal)
export function balanceInputs(h) {
  const settle = h.judge?.settle; // (balance needs only this; the catch page's judge reads its other fields too)
  return { target: h.balance?.target ?? [0, 0], settle: Number.isFinite(settle) ? settle : NaN };
}

const SETTLED = 0.05; // mm and deg: closer counts as there (the servos' P droop is ~0.02 mm)

export function status(f, { mode, goal = null, target, settle }) {
  const h = f.host;
  if (!machineOn(f) || outOfReach(f))
    return machineView(f); // no mode drives it; no state: unknown, never driving
  if (h.lost || holdOf(f) !== null)
    return { text: 'holding', tone: 'alarm' }; // no motion is taken: never "ready"
  if (h.certifying)
    return { text: 'planning', tone: 'hot' };
  if (mode === 'idle')
    return { text: 'holding', tone: 'cool' };
  if (h.unreachable)
    return { text: 'out of reach', tone: 'alarm' }; // the last reachable pose is held
  if (mode === 'script')
    return scriptLine(h);
  if (mode === 'balance')
    return balanceLine(h, f, target, settle);
  return motionLine(h, mode, goal);
}

function scriptLine({ script: s }) {
  if (!s)
    return { text: 'ready', tone: 'cool' };
  if (s.elapsed < 0)
    return { text: 'going home', tone: 'hot' };
  return s.elapsed < s.T ? { text: 'running', tone: 'hot' } : { text: 'done', tone: 'fine' };
}

// the ball against the target: balanced inside the judge's settle distance
function balanceLine(h, f, target, settle) {
  if (!Number.isFinite(settle))
    return { text: 'not judged', tone: 'cool' };
  if (!h.est || h.est.ok === false || !h.est.pos)
    return f.sim && f.sim.ball === null ? { text: 'no ball', tone: 'cool' } : { text: 'looking for the ball', tone: 'cool' };
  const goalXY = h.est.target ?? target;
  const r = Math.hypot(h.est.pos[0] - goalXY[0], h.est.pos[1] - goalXY[1]);
  return r < settle ? { text: 'balanced', tone: 'fine' } : { text: 'balancing', tone: 'hot' };
}

// the pose's own motion: at the motion space's limit, a move under way, at the goal, or the mode's waiting and following lines
function motionLine(h, mode, goal) {
  if (h.limit)
    return { text: 'at the limit', tone: 'hot' };
  if (h.move)
    return { text: 'moving', tone: 'hot' };
  if (goal && dist(h.pose, goal) < SETTLED && ang(h.pose, goal) < SETTLED)
    return { text: 'at target', tone: 'fine' };
  return mode === 'move' ? { text: 'ready', tone: 'cool' } : { text: 'following', tone: 'cool' };
}

export { has } from 'hwc/control/verbmsg.js'; // the verb rows live in verbmsg.js
// the Target's line under its sliders: what they do now (a reason when they are locked). A Move draft is not sent until Go: paused, it is
// asked for its walls on Resume (page.js), so its line says that
export const PAUSED_DRAFT = 'Paused';
export const targetHint = (mode, why) => {
  if (mode === 'stream')
    return why ?? 'Live';
  return why === WHY.paused ? PAUSED_DRAFT : 'Press Go to move';
};

// a move's or a script's progress, else null
export function progress(f) {
  const { move, script } = f.host;
  if (move)
    return { f: move.progress, label: `${num(move.progress * move.T, 1)} / ${num(move.T, 1)} s` };
  if (script && script.elapsed >= 0) {
    const s = Math.min(script.elapsed, script.T);
    return { f: s / script.T, label: `${num(s, 1)} / ${num(script.T, 1)} s` };
  }
  return null;
}
