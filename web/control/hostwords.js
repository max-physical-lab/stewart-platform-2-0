// The host's numbers the pages' words quote (hello: f5Hz, clearWait, sim.hand), so the text follows the host, not a copy.
// Set once per hello (main.js); the defaults are what a page says before it.
export const words = { f5Hz: 800, clearWait: 1.4, flick: 400, pushS: 0.5 };
export function setWords(m) {
  words.f5Hz = m.f5Hz ?? words.f5Hz;
  words.clearWait = m.clearWait ?? words.clearWait;
  words.flick = m.sim?.hand?.flick ?? words.flick;
  words.pushS = m.sim?.hand?.pushS ?? words.pushS;
}
