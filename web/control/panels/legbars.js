// Each leg's crank lag: the host's crank command minus the encoders' reading
// (frame host.qTarget − host.q, host/hostframe.py block), in degrees. It
// includes the drive's delay: a moving machine lags by design. The same for a
// simulated frame and a real one (both carry the host block); none while
// either side is unknown (a machine still booting). legBars draws six rows
// (the Tracking panel's; the shadow's residual reuses them).
import { num } from '../readout.js';
import { el } from '../ui.js';

const DEG = 180 / Math.PI;
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

/** @param {{ qTarget?: number[] | null, q?: number[] | null } | null | undefined} host
 *  @returns {{ deg: number[], rms: number } | null} per leg, deg; their rms */
export function legLag(host) {
  const a = host?.qTarget, b = host?.q;
  if (!a || !b || a.length !== b.length) return null;
  const deg = a.map((x, i) => (x - b[i]) * DEG);
  return { deg, rms: Math.sqrt(deg.reduce((s, d) => s + d * d, 0) / deg.length) };
}

// one row per leg: its label, a bar of |deg| against scaleDeg (clipped), the signed value
export function legBars(container, { label = (i) => `L${i}` } = {}) {
  const rows = [0, 1, 2, 3, 4, 5].map((i) => {
    const fill = el('div', { class: 'fill' }), val = el('span', { class: 'val' }, '–');
    container.append(el('div', { class: 'meter' }, el('span', { class: 'muted' }, label(i)), el('div', { class: 'track' }, fill), val));
    return { fill, val, width: '' };
  });
  return {
    /** @param {number[] | null} deg @param {number} scaleDeg */
    update(deg, scaleDeg) {
      rows.forEach((r, i) => {
        const d = deg ? deg[i] : null;
        const w = d == null ? '0%' : `${Math.min(100, (100 * Math.abs(d)) / scaleDeg).toFixed(1)}%`;
        if (w !== r.width) r.fill.style.width = r.width = w;
        put(r.val, d == null ? '–' : `${num(d, 2)}°`);
      });
    },
  };
}
