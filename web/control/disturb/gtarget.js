// What each thing a hand can grab does, no DOM (tests/disturb_gesture.test.mjs): the plate (click: hit, drag: push),
// its rim or any press with Alt (twist: a torque about the plate's z), the ball (a kick, wind) and the table (a jolt,
// a slide — the machine's base moving). Each is a host primitive (host/primitive.py) — target × kind × profile — and
// the same press gives all of them: a click is an impulse, a drag a stream, Shift on release a hold, L a periodic.
// The caps are the host's (hello.sim.disturb.gesture), under the stability battery's verified margins.
import { PULL_MM, MIN_PULL } from './gmodel.js';

export const TWIST_RAD = Math.PI / 2; // the sweep about the plate's center for the full torque

export const TARGETS = {
  plate: { target: 'plate', kind: 'force', cap: 'force', color: '--accent', icon: '✋', hint: 'click: hit · drag: push',
    push: 'Drag', hit: 'Tap', unit: 'N', hitUnit: 'N·s' },
  rim: { target: 'plate', kind: 'torque', cap: 'torque', color: '--pose-yaw', icon: '↻', hint: 'rim: twist',
    push: 'Turn', hit: 'Twist', unit: 'N·m', hitUnit: 'N·m·s' },
  ball: { target: 'ball', kind: 'force', cap: 'ball', color: '--pose-roll', icon: '💨', hint: 'ball: wind',
    push: 'Nudge', hit: 'Kick', unit: 'N', hitUnit: 'N·s' },
  table: { target: 'base', kind: 'accel', cap: 'base', color: '--sky', icon: '〰', hint: 'table: shake',
    push: 'Slide', hit: 'Jolt', unit: 'm/s²', hitUnit: 'm/s' },
};

const r1 = (xy) => xy.map((x) => Math.round(x * 10) / 10);
const r4 = (v) => v.map((x) => +x.toFixed(4));
const where = (T, xy) => (T.target === 'plate' && T.kind === 'force' ? { point: r1(xy) } : {});
const head = (T, profile) => ({ type: 'sim', action: 'disturb', target: T.target, kind: T.kind, profile });

// the stream's start (the level follows as `stream` messages): its direction is the page's, per message
export const startMsg = (T, xy) => ({ ...head(T, 'stream'), ...where(T, xy), dir: T.kind === 'torque' ? 'yaw' : [1, 0, 0] });
// a click: the impulse J along dir (a torque about z; the plate's hit comes down against its normal)
export const tapMsg = (T, xy, J, dir) => ({ ...head(T, 'impulse'), size: J, ...where(T, xy),
  dir: T.kind === 'torque' ? [0, 0, 1] : r4(dir) });
// Shift on release: the level the hand had, held until its ✕ (the table's has no end: host/primitive.py)
export function holdMsg(T, xy, vec) {
  const n = Math.hypot(...vec);
  return { ...head(T, 'hold'), size: +n.toPrecision(3), ...where(T, xy), dir: r4(vec.map((x) => x / n)) };
}
// L: the wiggle looped — a sine at f (Hz), or a chirp f → f1 — of amplitude amp along axis, for T s (the ✕ ends it)
export const LOOP_S = 20;
/** @param {{f: number, f1?: number, amp: number, axis: number[]}} l */
export function loopMsg(T, xy, l) {
  const { f, f1, amp, axis } = l;
  return { ...head(T, 'periodic'), size: +amp.toPrecision(3), ...where(T, xy),
    ...(f1 === undefined ? { f: +f.toFixed(2) } : { f0: +f.toFixed(2), f1: +f1.toFixed(2) }), T: LOOP_S,
    dir: T.kind === 'torque' ? 'yaw' : r4(axis) };
}
export const weightMsg = (xy, kg) => ({ type: 'sim', action: 'disturb', target: 'plate', kind: 'mass', size: kg, point: r1(xy) });

// the level a drag makes: force/ball/table along the horizontal drag (the length against PULL_MM); {vec, level, length}
export function levelOf(T, P, Q, cap) {
  const dx = Q[0] - P[0], dy = Q[1] - P[1], L = Math.hypot(dx, dy);
  if (!(L >= MIN_PULL)) return null;
  const length = Math.min(L, PULL_MM), level = +(cap * length / PULL_MM).toPrecision(3);
  return { vec: [dx / L * level, dy / L * level, 0], level, length, dir: [dx / L, dy / L, 0] };
}
// a twist: the sweep (rad, signed, about the plate's center) -> {vec [0, 0, N·m], level}; null while it is nothing
export function twistOf(sweep, cap) {
  if (!(Math.abs(sweep) >= 0.05)) return null;
  const level = +(cap * Math.min(1, Math.abs(sweep) / TWIST_RAD)).toPrecision(3);
  return { vec: [0, 0, Math.sign(sweep) * level], level, length: Math.abs(sweep), dir: [0, 0, Math.sign(sweep)] };
}

const fix = (x) => x.toPrecision(3).replace(/\.?0+$/, '').replace(/(\.\d*?)0+e/, '$1e');
export const sayLevel = (T, v) => `≈ ${T.push} ${fix(v)} ${T.unit}`;
export const sayTap = (T, J) => `≈ ${T.hit} ${fix(J)} ${T.hitUnit}`;
const PERIODIC = { plate: ['Sine', 'Chirp'], rim: ['Torque sine', 'Torque chirp'], table: ['Shake', 'Shake chirp'] };
export const sayLoop = (T, key, { f, f1, amp }) => {
  const [sine, chirp] = PERIODIC[key] ?? PERIODIC.plate;
  return f1 === undefined ? `≈ ${sine} ${fix(amp)} ${T.unit} ${+f.toFixed(1)} Hz` : `≈ ${chirp} ${fix(amp)} ${T.unit} ${+f.toFixed(1)}–${+f1.toFixed(1)} Hz`;
};
export const sayHold = (T, v) => `≈ ${{ plate: 'Press', rim: 'Wrench', ball: 'Blow' }[Object.keys(TARGETS).find((k) => TARGETS[k] === T)]} ${fix(v)} ${T.unit}`;
