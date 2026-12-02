// Each leg's crank lag: the host's crank command minus the encoders' reading
// (frame host.qTarget − host.q, host/session/hostframe.py block), in degrees. It
// includes the drive's delay: a moving machine lags by design. The same for a
// simulated frame and a real one (both carry the host block); none while
// either side is unknown (a machine still booting). legBars draws six rows
// (the Tracking panel's; the shadow's residual reuses them).
import { LEGS } from '../common.js';
import { DEG_PER_RAD } from '../../shared/units.js';
import { UNKNOWN, meter, num } from '../ui.js';

/** @param {{ qTarget?: number[] | null, q?: number[] | null } | null | undefined} host
 *  @returns {{ deg: number[], rms: number } | null} per leg, deg; their rms */
export function legLag(host) {
  const a = host?.qTarget, b = host?.q;
  if (!a || !b || a.length !== b.length) return null;
  const deg = a.map((x, i) => (x - b[i]) * DEG_PER_RAD);
  return { deg, rms: Math.sqrt(deg.reduce((s, d) => s + d * d, 0) / deg.length) };
}

// one kit meter per leg: its label, a bar of |deg| against scaleDeg (clipped), the signed value; an unknown value is an empty bar and the dash
export function legBars(container, { label = (i) => `L${i}` } = {}) {
  container.classList.add('legbars'); // the look's muted leg labels key on it (web/look/panes.css)
  const rows = LEGS.map((i) => {
    const m = meter({ label: label(i) });
    m.set(0, UNKNOWN);
    container.append(m.root);
    return m;
  });
  return {
    /** @param {number[] | null} deg @param {number} scaleDeg */
    update(deg, scaleDeg) {
      rows.forEach((m, i) => {
        const d = deg ? deg[i] : null;
        const known = Number.isFinite(d);
        m.set(known ? Math.min(1, Math.abs(d) / scaleDeg) : 0, known ? `${num(d, 2)}°` : UNKNOWN);
      });
    },
  };
}
