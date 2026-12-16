// The Pitcher card's physical sliders and the distance words (Phase 9: split from pitcher.js). A slider over a physical value (height,
// distance, spin, a launch's by-value) reads its scale and text from the host's range (hello.sim.launch), and fmt words a distance in mm.
// Nothing here reads the card's shot or the world: a row is a kit slider with the host's range pushed into it, and fmt is pure.
import { num, round } from 'hwc/ui/format.js';
import { slider as kitSlider } from 'hwc/ui/controls.js';
import { fromLog, toLog } from './throwspec.js';

// a distance in mm as words: the dash when it is not finite (checked first: the metres branch would print "– m"); whole mm below 1000
// (Math.round: an exact tie goes toward +infinity, so −2.5 is −2 mm, kept as it is), metres above with 2 decimals (1 from 10 m)
export const fmt = (mm) => {
  if (!Number.isFinite(mm))
    return num(mm);
  return mm >= 1000 ? `${num(mm / 1000, mm >= 10000 ? 1 : 2)} m` : `${Math.round(mm)} mm`;
};

// A slider over a physical value, log or linear: {root, range(r), set(x), get(), lock(why)}; onInput(x) as it moves. Its range is
// the host's (hello.sim.launch: {lo, hi, log, zero, fix, unit}, from range(r) in configure); none (null) hides it. The kit's
// slider reads the range's scale and text at each span() and set(): the scale is the range's (log or linear), the text is
// the value in the range's unit with its decimals, and the value is rounded to those decimals here (the kit's precision is
// fixed at construction, and a range's decimals come with the host's launch table).
export function row(label, onInput) {
  let r = null, cur = 0;
  const scale = () => {
    const curR = r;
    return curR == null
      ? { to: (x) => x / 1000, from: (p) => p * 1000 }
      : curR.log
        ? { to: (x) => toLog(x, curR.lo, curR.hi, curR.zero), from: (p) => fromLog(p, curR.lo, curR.hi, curR.zero) }
        : { to: (x) => (x - curR.lo) / (curR.hi - curR.lo), from: (p) => curR.lo + (curR.hi - curR.lo) * p };
  };
  const text = (x) => (r == null ? num(x) : r.unit === 'mm' ? fmt(x) : `${num(x, r.fix ?? 0)} ${r.unit}`);
  const k = kitSlider({ label, min: 0, max: 1000, value: 0, scale, readout: 'output', format: text, overflow: true,
    onInput: (x) => {
      if (!r)
        return;
      cur = round(x, r.fix ?? 0);
      onInput(cur);
    } });
  const api = {
    root: k.root,
    range(x) {
      r = x ?? null;
      k.root.hidden = !r;
      if (r) {
        k.span(r.lo, r.hi);
        k.set(cur);
      } else {
        k.span(0, 1000);
      }
      return api;
    },
    set(x) {
      cur = x;
      k.set(x);
    },
    get: () => cur,
    lock: k.lock,
  };
  return api;
}
