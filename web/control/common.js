// Helpers the control page's modules share: the radian → degree factor, a CSS token's value and the six legs' indices. Pure but for
// reading a token from the document; no input handling (CLAUDE.md rule 6).
export const DEG_PER_RAD = 180 / Math.PI; // radians → degrees
export const LEGS = [0, 1, 2, 3, 4, 5]; // the six legs, by index
// a custom property of the document root, trimmed: the page's colours are the stylesheet's, read where a canvas or a chart needs them
export const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
// the same reader, memoized for one pass: a frame that draws many charts reads each token's style once
export function tokenReader() {
  const css = getComputedStyle(document.documentElement), seen = new Map();
  return (name) => { if (!seen.has(name)) seen.set(name, css.getPropertyValue(name).trim()); return seen.get(name); };
}
