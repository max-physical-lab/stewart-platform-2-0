// The CSS tokens (look/tokens.css) for code that cannot use var(): canvas,
// three.js materials. token(name) reads the :root value (as written: "11px",
// "#ff2d2d"), cached per name. The cache is cleared when the theme changes:
// <html data-theme> is set, or the system's color scheme does. No fallback: a
// name the stylesheet does not define is an empty string, and the tests say so.
const cache = new Map();
let watching = false;

// Installed on the first read (no module-load side effects: this file is also imported where there is no DOM).
function watch() {
  if (watching) return;
  watching = true;
  new MutationObserver(() => cache.clear()).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => cache.clear());
}

export function token(name) {
  watch();
  if (!cache.has(name)) cache.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
  return cache.get(name);
}
