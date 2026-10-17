// Adaptive worst-direction search: the direction of least reach s(d) on the
// unit sphere of normalized pose space, by pattern search from seed rays
// (the worst of a level's fixed rays). s(d) is the first stop along d — a
// minimum of smooth constraint roots, so piecewise smooth: compass steps in
// the tangent space (no derivatives), halved when no step improves.
//   minimize(f, seeds, {step, tol, budget}) -> {s, dir, evals, from}
// f(d) -> s for a unit 6-vector d.
const unit = (v) => { const m = Math.hypot(...v); return v.map((x) => x / m); };

// Orthonormal basis of the tangent space at unit d (Gram–Schmidt on the axes).
function tangent(d) {
  const out = [];
  for (let k = 0; k < 6 && out.length < 5; k++) {
    let v = d.map((_, i) => (i === k ? 1 : 0));
    for (const b of [d, ...out]) { const p = v.reduce((s, x, i) => s + x * b[i], 0); v = v.map((x, i) => x - p * b[i]); }
    const m = Math.hypot(...v);
    if (m > 1e-6) out.push(v.map((x) => x / m));
  }
  return out;
}

export function minimize(f, seeds, { step = 0.2, tol = 2e-3, budget = 400 } = {}) {
  let evals = 0;
  const F = (d) => { evals++; return f(d); };
  let best = null;
  for (const seed of seeds) {
    let d = unit(seed), s = F(d), h = step;
    while (h > tol && evals < budget) {
      let moved = false;
      for (const t of tangent(d)) {
        for (const sign of [1, -1]) {
          const c = unit(d.map((x, i) => x + sign * h * t[i])), sc = F(c);
          if (sc < s - 1e-9) { d = c; s = sc; moved = true; break; }
        }
        if (moved) break;
      }
      if (!moved) h /= 2;
    }
    if (!best || s < best.s) best = { s, dir: d, from: seed };
  }
  return { ...best, evals };
}
