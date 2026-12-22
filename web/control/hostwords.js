// The host's numbers and words the page quotes (hello: f5Hz, powerWords), so the text follows the host, not a copy.
// Set at every hello (page.js); a number is null until then, and a word that needs one shows '–' (show: hwc/web/ui/format.js).
export const words = { f5Hz: null, power: {} };
/** Why the hold `code` refuses a motion (powerWords), null while none stands. */
export const heldWords = (code) => (code === null ? null : words.power[code] ?? 'Not possible now');
export function setWords(m) {
  words.f5Hz = m.f5Hz ?? null;
  words.power = m.powerWords ?? {};
}
