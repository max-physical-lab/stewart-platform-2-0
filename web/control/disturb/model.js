// The Disturb window's arithmetic, no DOM (tests/disturb.test.mjs): the
// presets' editable fields, the command a preset sends, the slingshot's pull
// read as a direction and a magnitude, and an arrow's length for a load.
// The kinds, their defaults and limits are the host's (hello.sim.disturb:
// host/kinds.py); only how a page edits them is here.

// field: [key, label, unit, min, max, step] per time shape (host/profiles.py)
export const FIELDS = {
  tap: [['ms', 'for', 'ms', 0.5, 20, 0.5]],
  push: [['rise', 'rise', 's', 0, 2, 0.05], ['hold', 'hold', 's', 0, 10, 0.1]],
  sine: [['f', 'freq', 'Hz', 0.2, 50, 0.1], ['T', 'for', 's', 0.5, 20, 0.5]],
  chirp: [['f0', 'from', 'Hz', 0.2, 10, 0.1], ['f1', 'to', 'Hz', 1, 60, 1], ['T', 'over', 's', 2, 40, 1]],
  wind: [['mean', 'mean', '× rms', 0, 5, 0.1], ['lo', 'from', 'Hz', 0.1, 5, 0.1], ['hi', 'to', 'Hz', 1, 30, 0.5],
    ['T', 'for', 's', 1, 30, 1]],
};
export const SHAPES = { tap: 'tap', push: 'push / step', sine: 'sine', chirp: 'chirp', wind: 'noise' };
// a field's value when a preset of another shape takes this one
export const DEFAULTS = { ms: 2, rise: 0.15, hold: 1.5, f: 4, T: 4, f0: 0.5, f1: 30, mean: 0, lo: 0.2, hi: 6 };
// the size slider's top per shape and target (the host's limits are the hard ones)
const TOP = { tap: { force: 0.5, torque: 0.05, base: 0.5 }, other: { force: 30, torque: 2, base: 15 } };
export const PULL = 150; // mm of pull for the slider's top

export function sizeRange(k) {
  if (k.mass !== undefined) return { key: 'mass', label: 'mass', unit: 'kg', min: 0.01, max: 1, step: 0.01 };
  const top = (TOP[k.shape] ?? TOP.other)[k.on];
  const unit = { force: 'N', torque: 'N·m', base: 'm/s²' }[k.on] + (k.shape === 'tap' ? '·s' : '');
  return { key: 'size', label: k.shape === 'tap' ? 'impulse' : k.shape === 'wind' ? 'gusts rms' : 'size', unit,
    min: top / 100, max: top, step: top / 100 };
}

// The size to reset to when the card's time shape moved preset `was` to `now`'s unit or range (a tenth of its top), else undefined.
// A unit change counts even when the number happens to fit (wind's 0.5 N rms is not a 0.5 N·s tap).
export function resized(was, now) {
  const a = sizeRange(was), b = sizeRange(now);
  return a.unit !== b.unit || !(was.size >= b.min && was.size <= b.max) ? +(b.max / 10).toPrecision(2) : undefined;
}

// The command for preset `name` (its host defaults `k`) as edited (`edits`: fields set on the card).
export function command(name, k, edits) {
  const msg = { type: 'sim', action: 'disturb', kind: name };
  for (const [key, v] of Object.entries(edits)) if (v !== undefined && v !== k[key]) msg[key] = v;
  return msg;
}

// The slingshot: pressed at P, released at Q (world mm): the load goes from Q toward P, its
// magnitude the pull's length on a linear scale to `top` at PULL mm. Null: too short to mean it.
export function pull(P, Q, top, min = 4) {
  const d = [P[0] - Q[0], P[1] - Q[1], P[2] - Q[2]], L = Math.hypot(...d);
  if (!(L >= min)) return null;
  const size = (top * Math.min(L, PULL)) / PULL;
  return { dir: d.map((x) => x / L), size: +size.toPrecision(2), length: Math.min(L, PULL) };
}

// mm of arrow for a load of `x` in a unit whose slider top is `top`: 20 mm at nothing, 140 at the top, sqrt between.
export const arrowLength = (x, top) => 20 + 120 * Math.sqrt(Math.min(1, Math.abs(x) / top));

// A response's words (host/response.py metrics).
export function verdict(m) {
  if (!m) return '';
  const bits = [`peak ${m.peakMm?.toFixed(3) ?? '–'} mm ${m.peakDeg?.toFixed(3) ?? '–'}°`];
  if (m.settle != null) bits.push(`settled ${m.settle.toFixed(2)} s`);
  bits.push(`torque ${Math.round(100 * (m.load ?? 0))} %${m.saturated ? ' (saturated)' : ''}`);
  if (m.ball !== 'none') bits.push(m.ball === 'fell' ? 'ball fell' : `ball ≤ ${m.ballMaxMm?.toFixed(0)} mm`);
  if (m.fault) bits.push(`trip: ${m.fault}`);
  if (m.inSpace === false) bits.push('left the space');
  else if (m.done && m.survived === null) bits.push('space unknown');
  return bits.join(' · ');
}

export const mark = (m) => (!m?.done ? '…' : m.survived === null ? '?' : m.survived ? '✓' : '✗');
