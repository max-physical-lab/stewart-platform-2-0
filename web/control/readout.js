// Fixed-width numbers for the control page's live readouts: a value that
// changes every frame is printed at one length whatever it is (fixed
// decimals, "-0.00" printed as 0.00, an unknown value as a dash), padded on
// the left to w characters. In the page's monospace font (shown with
// white-space: pre) nothing beside it moves. Pure: no DOM. The layout's half
// is in look/components.css (stable readouts): fixed table columns, the
// meter's value column, one-line .line readouts, reserved .note lines.
export const UNKNOWN = '–';

// v: number | null | undefined; d: decimals; w: total characters (0: no
// padding, for right-aligned cells). A value longer than w is not cut: a
// wrong number is worse than a moved one.
export function num(v, d = 0, w = 0) {
  if (v == null || !Number.isFinite(v)) return UNKNOWN.padStart(w);
  const s = v.toFixed(d);
  return (Number(s) === 0 ? s.replace('-', '') : s).padStart(w);
}
