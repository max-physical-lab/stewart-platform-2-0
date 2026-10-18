// The time scale (the top bar's SIM slider): simulated s per real s, one
// number for what Slow-mo and the simulation's speed both were. Pure, no DOM.
// The slider is log2 of the timescale, from LO (1/64) to the host's kMax
// (hello.sim.kMax), the whole way: the ceiling (what this computer runs at
// most, frame sim.rtMax, measured by the host) only marks where the track is
// hatched, it does not stop the slider (a ceiling measured low — a load spike,
// a slow window — once held the slider down with no way back up; asked past
// it, the host runs flat out and says it is behind). Near a power of two it
// settles on it (¼, ½, 1×…: a log slider is hard to land on a round number by
// hand), unless that is past kMax.
export const LO = -6; // log2: 1/64×
export const SETTLE = 0.12; // log2 units

// the ceiling, log2: min(kMax, rtMax) (rtMax null: not measured yet, kMax)
export const ceiling = (kMax, rtMax) => Math.log2(Math.min(kMax, rtMax ?? kMax));

// a slider value v (log2) -> the value it takes: at most top (log2 kMax), a power of two when near one
export function settle(v, top) {
  const x = Math.min(top, v);
  const n = Math.round(x);
  return Math.abs(n - x) < SETTLE && n <= top ? n : x;
}

// 0.016×, 0.25×, 1.0×, 12×
export function rateText(k) {
  const s = k >= 10 ? k.toFixed(0) : k >= 1 ? k.toFixed(1) : k >= 0.1 ? k.toFixed(2) : k.toFixed(3);
  return `${s}×`;
}

// where on the track the ceiling is, % (the track past it is hatched)
export const cut = (top, hi) => (100 * (top - LO)) / (hi - LO);
