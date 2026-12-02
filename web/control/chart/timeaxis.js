// The time charts' arithmetic (web/control/chart/timechart.js draws): pure, no DOM.
import { policy } from '../policy.js';
import { num } from 'hwc/ui/format.js';

// Every time chart shows the same history (one sample per host frame, by
// the machine's time t) over the same window: the last `span` s, set by
// the WINDOW slider on a log scale from SPAN_MIN to SPAN_MAX, continuously.
export const SPAN_MIN = policy.chart.spanMinS; // s
export const SPAN_MAX = policy.chart.spanMaxS; // s: the history kept

// The WINDOW slider, 0..1 <-> span s, log.
export const spanOf = (u) => SPAN_MIN * (SPAN_MAX / SPAN_MIN) ** Math.min(1, Math.max(0, u));
export const sliderOf = (s) => Math.log(s / SPAN_MIN) / Math.log(SPAN_MAX / SPAN_MIN);

export const spanText = (s) => `${num(s, s < 10 ? 1 : 0)} s`;

// 1, 2, 5 × 10ⁿ at or above x (x > 0)
export function nice(x) {
  const p = 10 ** Math.floor(Math.log10(x)), m = x / p;
  return (m <= 1 + 1e-9 ? 1 : m <= 2 + 1e-9 ? 2 : m <= 5 + 1e-9 ? 5 : 10) * p;
}

// The shared history: samples {t, ...} in time order, SPAN_MAX s of them. A
// time going back (a new session, a replayed run) starts it over.
/** @param {number} [keep] */
export function history(keep = SPAN_MAX) {
  const buf = [];
  return {
    buf,
    push(s) {
      if (buf.length && s.t < buf[buf.length - 1].t) buf.length = 0;
      buf.push(s);
      let k = 0;
      while (k < buf.length && buf[k].t < s.t - keep) k++;
      if (k) buf.splice(0, k);
    },
    clear() { buf.length = 0; },
    last: () => buf[buf.length - 1] ?? null,
  };
}

// The window's first sample: the index of the oldest one within span of now (binary search).
export function first(buf, now, span) {
  let lo = 0, hi = buf.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (buf[mid].t >= now - span) hi = mid; else lo = mid + 1;
  }
  return buf.length && buf[lo].t >= now - span ? lo : buf.length; // all older: an empty window
}

// Decimation: every stride-th sample, about one per pixel column (n samples, px columns).
export const stride = (n, px) => Math.max(1, Math.floor(n / Math.max(1, px)));

// The y range of a chart. range: [lo, hi] fixed; {floor}: 0 to an automatic
// top; {sym}: −top to top (top ≥ floor/sym, 1-2-5 steps). An automatic top
// grows at once and shrinks only after the data have needed less for policy.chart.holdS s.
// -> scale(values iterable, now) -> [lo, hi]
export function scaler(range) {
  if (Array.isArray(range)) return () => range;
  const floor = range.floor ?? range.sym, both = range.sym != null;
  let top = 0, under = null;
  return (values, now) => {
    let m = floor;
    for (const v of values) if (Number.isFinite(v)) m = Math.max(m, both ? Math.abs(v) : v);
    const want = nice(Math.max(m, 1e-9)); // nothing above 0: a tiny scale, never an empty one
    if (want >= top) { top = want; under = null; } else {
      under ??= now;
      if (now - under >= policy.chart.holdS || now < under) { top = want; under = null; }
    }
    return both ? [-top, top] : [0, top];
  };
}
// A scale started afresh (a new run): reset by making a new one.

// End labels at heights ys (px), at least gap apart, in order, kept near
// where they belong: -> the heights to draw them at (same order as given).
export function spread(ys, gap, lo = -Infinity, hi = Infinity) {
  const order = ys.map((y, i) => [y, i]).sort((a, b) => a[0] - b[0]);
  const out = order.map(([y]) => Math.min(hi, Math.max(lo, y)));
  for (let k = 1; k < out.length; k++) out[k] = Math.max(out[k], out[k - 1] + gap);
  const over = out.length ? out[out.length - 1] - hi : 0; // pushed past the bottom: shift the run back up
  if (over > 0) {
    out[out.length - 1] -= over;
    for (let k = out.length - 2; k >= 0; k--) out[k] = Math.min(out[k], out[k + 1] - gap);
  }
  const res = new Array(ys.length);
  order.forEach(([, i], k) => { res[i] = out[k]; });
  return res;
}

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
