// The cranks as the pages show them: θ = restDeg − sign·q (0° horizontal out, 90° up; hello.restDeg, host/session/hostframe.py), each
// leg in its own sense (crankSense: odd legs mirrored, from hello.crank's limits). One rule for every page that shows a crank angle
// (the playground's timeline, web/control/panels/timeline.js; the monitor, web/monitor/view.js).
import { DEG_PER_RAD } from './units.js';

// Crank limits for one chart of all six legs: a leg whose limits are leg 0's
// mirrored (odd legs: the mirrored motor mount) is drawn in its own sense
// (sign −1), so one pair of limit bands holds for all. limits: [{min, max}]
// deg per leg (motion_space JSON crank). -> {sign: [±1], lo, hi} (lo, hi: the
// bands' edges: the widest that every leg's own-sense limits allow)
export function crankSense(limits, eps = 1e-3) {
  const [a] = limits;
  const sign = limits.map((l) => (Math.abs(l.min + a.max) < eps && Math.abs(l.max + a.min) < eps
    && Math.abs(l.min - a.min) > eps ? -1 : 1));
  const own = limits.map((l, i) => (sign[i] > 0 ? [l.min, l.max] : [-l.max, -l.min]));
  return { sign, lo: Math.max(...own.map((o) => o[0])), hi: Math.min(...own.map((o) => o[1])) };
}

// A leg's crank in the pages' θ (deg) and its rate (deg/s), from the host's q (rad) and qd (rad/s); null where the host has none.
export const crankDeg = (q, i, sense, rest) => (Number.isFinite(q?.[i]) ? rest - sense.sign[i] * q[i] * DEG_PER_RAD : null);
export const crankRate = (qd, i, sense) => (Number.isFinite(qd?.[i]) ? -sense.sign[i] * qd[i] * DEG_PER_RAD : null);
