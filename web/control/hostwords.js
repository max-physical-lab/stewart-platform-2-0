// The host's numbers the pages' words quote (hello: f5Hz, clearWait, sim.hand), so the text follows the host, not a copy.
// Set once per hello (main.js); null until then, and a word that needs one shows '–' (show).
export const words = { f5Hz: null, clearWait: null, flick: null, pushS: null };
export function setWords(m) {
  words.f5Hz = m.f5Hz ?? null;
  words.clearWait = m.clearWait ?? null;
  words.flick = m.sim?.hand?.flick ?? null;
  words.pushS = m.sim?.hand?.pushS ?? null;
}
// A host number for a sentence: '–' before hello; digits: decimals (toFixed) when given.
export const show = (x, digits) => (x == null ? '–' : digits == null ? `${x}` : x.toFixed(digits));
