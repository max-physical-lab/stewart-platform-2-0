// A wiggle read as a frequency (no DOM; tests/disturb_gesture.test.mjs): the last seconds of the level the hand
// streams, projected on the axis it moves along, are an oscillation if the level crosses its own mean enough times.
// L while dragging loops it as a periodic load at that frequency; holding L and speeding up reads a second frequency
// and makes it a chirp.
export const WINDOW_MS = 2500; // the stretch of the hand that counts
const MIN_CROSSINGS = 3; // 1.5 cycles
const MIN_SPAN = 0.15; // peak-to-peak, against the stream's cap, below which the hand is only shaking a little

// samples: [{t (ms), v: [x, y, z]}] in time order; cap: the stream's top. {f (Hz), amp, axis (unit, world)} | null
export function analyse(samples, cap) {
  const t1 = samples.length ? samples[samples.length - 1].t : 0;
  const w = samples.filter((s) => t1 - s.t <= WINDOW_MS);
  if (w.length < 8 || t1 - w[0].t < 400) return null;
  // the principal axis of the level (2-D power iteration on the covariance; a torque is all z)
  const z = w.every((s) => Math.hypot(s.v[0], s.v[1]) < 1e-9);
  let u = z ? [0, 0, 1] : [1, 0, 0];
  if (!z) {
    const mx = w.reduce((a, s) => a + s.v[0], 0) / w.length, my = w.reduce((a, s) => a + s.v[1], 0) / w.length;
    let sxx = 0, sxy = 0, syy = 0;
    for (const s of w) { const a = s.v[0] - mx, b = s.v[1] - my; sxx += a * a; sxy += a * b; syy += b * b; }
    const th = 0.5 * Math.atan2(2 * sxy, sxx - syy);
    u = [Math.cos(th), Math.sin(th), 0];
  }
  const q = w.map((s) => s.v[0] * u[0] + s.v[1] * u[1] + s.v[2] * u[2]);
  const lo = Math.min(...q), hi = Math.max(...q), span = hi - lo;
  if (!(span >= MIN_SPAN * cap)) return null;
  const mid = (hi + lo) / 2, band = 0.15 * span; // a crossing: from below mid - band to above mid + band, or back
  const cross = [];
  let side = 0;
  w.forEach((s, i) => {
    const d = q[i] - mid, now = d > band ? 1 : d < -band ? -1 : 0;
    if (now && now !== side) { if (side) cross.push(s.t); side = now; }
  });
  if (cross.length < MIN_CROSSINGS) return null;
  const f = (cross.length - 1) / 2 / ((cross[cross.length - 1] - cross[0]) / 1000);
  if (!Number.isFinite(f)) return null; // the crossings share one instant (equal timestamps): no period to read
  return { f, amp: Math.min(span / 2, cap), axis: u };
}
