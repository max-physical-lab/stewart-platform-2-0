// What the replay page's two canvas plots share (plot.js, imu.js): the gutter constants and the theme watcher.
// A third module, not plot.js exporting to imu.js: plot.js already imports imu.js, so the reverse would be a cycle.

export const GUTTER = { L: 30, R: 6, T: 14, B: 16 }; // px: left gutter, right edge, the label row, the time labels

/** redraw when the theme changes (<html data-theme>, or the system's preferred scheme): the colors are read afresh each draw */
export function watchTheme(redraw) {
  const theme = new MutationObserver(redraw);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const system = globalThis.matchMedia?.('(prefers-color-scheme: dark)');
  system?.addEventListener('change', redraw);
}
