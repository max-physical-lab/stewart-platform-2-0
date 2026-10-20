// The Disturb card's arithmetic, no DOM (tests/disturb.test.mjs): the presets' editable fields, the command a preset
// sends, the size a percentage of the host's top, an arrow's length and the verdict. The kinds, their defaults and
// limits are the host's (hello.sim.disturb: host/kinds.py: limits per shape and target, massMax); only how a page
// edits them is here.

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

// the size's unit, label and range: the host's limit for the shape and target (limits[shape][on]); a mass its own
// (massMax). Null when the host gives no limit for it (a machine without a disturber).
export function sizeRange(k, limits = {}, massMax = 1) {
  if (k.mass !== undefined) return { key: 'mass', label: 'mass', unit: 'kg', min: 0.01, max: massMax, step: 0.01 };
  const top = limits[k.shape]?.[k.on];
  if (!(top > 0)) return null;
  const unit = { force: 'N', torque: 'N·m', base: 'm/s²' }[k.on] + (k.shape === 'tap' ? '·s' : '');
  return { key: 'size', label: k.shape === 'tap' ? 'impulse' : k.shape === 'wind' ? 'gusts rms' : 'size', unit,
    top, min: top / 100, max: top, step: top / 100 };
}

// the size of `pct` (0–100) of the range's top: what the card's cap percentage sends
export const sized = (r, pct) => +(r.top * pct / 100).toPrecision(3);

// The size to reset to when the card's time shape moved from preset `was` to `now` and its unit or range changed (a
// tenth of its top), else undefined. A unit change counts even when the number happens to fit.
export function resized(was, now, limits, massMax) {
  const a = sizeRange(was, limits, massMax), b = sizeRange(now, limits, massMax);
  if (!b) return undefined;
  return !a || a.unit !== b.unit || !(was.size >= b.min && was.size <= b.max) ? +(b.max / 10).toPrecision(2) : undefined;
}

// the command for preset `name` (its host defaults `k`) as edited (`edits`: fields set on the card)
export function command(name, k, edits) {
  const msg = { type: 'sim', action: 'disturb', kind: name };
  for (const [key, v] of Object.entries(edits)) if (v !== undefined && v !== k[key]) msg[key] = v;
  return msg;
}

// mm of arrow for a load of `x` in a unit whose top is `top`: 20 mm at nothing, 140 at the top, sqrt between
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
