// The Target sliders' walls: what the host's ranges reply ({type: ranges},
// space/project.py: the fast wall the Stream gate keeps to) leaves of each
// slider, the connected interval [lo, hi] around the target along its axis
// with the other five fixed. No geometry here, only the host's numbers.
// Dragging one slider leaves the other five fixed, so its own interval holds:
// the thumb is clamped at once, no round trip. Within `soft` of a wall the
// band turns amber (a soft-limit zone, as a host-side slow-down near the
// wall would have). Pure: node-tested (tests/band.test.mjs).

export const SOFT = { mm: 2, '°': 1 }; // per unit: the amber zone's width at a wall

// The value the thumb may take: x inside the band, its ends rounded inward to
// 0.01 (a clean number box, still inside); null: no band known, as is.
export const clamp = (x, band) => (band
  ? Math.min(Math.floor(band.hi * 100) / 100, Math.max(Math.ceil(band.lo * 100) / 100, x)) : x);

const pct = (x, min, max) => (100 * (Math.min(max, Math.max(min, x)) - min)) / (max - min);

// The slider's track [min, max] in segments [{a, b, kind}] (a, b in % of the
// track): 'out' past a wall, 'soft' within `soft` of one, 'in' between.
// band null: one 'in' segment (nothing known to forbid).
export function segments(band, min, max, soft) {
  if (!band)
    return [{ a: 0, b: 100, kind: 'in' }];
  const cut = [min, band.lo, Math.min(band.hi, band.lo + soft), Math.max(band.lo, band.hi - soft), band.hi, max];
  const kinds = ['out', 'soft', 'in', 'soft', 'out'];
  const out = [];
  for (let k = 0; k < kinds.length; k++) {
    const a = pct(cut[k], min, max), b = pct(Math.max(cut[k], cut[k + 1]), min, max);
    if (b - a > 1e-9)
      out.push({ a, b, kind: kinds[k] });
  }
  return out;
}

const COLOR = { in: 'var(--band-in)', soft: 'var(--band-soft)', out: 'transparent' };

// The track's CSS background: the segments' colours over a hatching that shows where they are 'out'.
export function background(band, min, max, soft) {
  const stops = segments(band, min, max, soft).flatMap(({ a, b, kind }) => [`${COLOR[kind]} ${a}%`, `${COLOR[kind]} ${b}%`]);
  return `linear-gradient(to right, ${stops.join(', ')}), ` +
    'repeating-linear-gradient(135deg, var(--band-hatch) 0 2px, transparent 2px 5px)';
}

// A ranges reply for this target? (the host answers the latest asked; an older one is dropped)
export const current = (reply, pose) => reply.pose.length === pose.length &&
  reply.pose.every((x, k) => Math.abs(x - pose[k]) < 1e-6);
