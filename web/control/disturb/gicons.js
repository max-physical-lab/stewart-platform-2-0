// The gestures as pictograms (24 × 24, stroke = currentColor), for the Disturb dock (guia.js). The moving
// part of each carries a class (.m) that gestui.css animates (CSS only: nothing runs from script while it idles).
const P = {
  hit: '<path d="M3 21h18" opacity=".5"/><g class="m swing"><path d="M12.5 3.5l8 8-3.2 3.2-8-8z" fill="currentColor" stroke="none"/><path d="M10.5 8.5L4 15" stroke-width="2.4"/></g>',
  push: '<ellipse cx="12" cy="18" rx="9.5" ry="3" opacity=".6"/><g class="m slide"><path d="M3 9.5h13"/><path d="M12.5 5.5l4 4-4 4"/></g>',
  twist: '<ellipse cx="12" cy="14" rx="9.5" ry="4" opacity=".6"/><g class="m spin"><path d="M4.5 9.5C7 5 17 5 19.5 9.5"/><path d="M19.8 5.5v4.3h-4.3"/></g>',
  wind: '<circle cx="17" cy="12" r="4.2" fill="currentColor" fill-opacity=".25"/><g class="m slide"><path d="M2.5 8h8M2.5 12h10M2.5 16h7"/></g>',
  shake: '<path d="M4 21h16" opacity=".5"/><g class="m wob"><rect x="6.5" y="11" width="11" height="8" rx="1.2"/></g><path d="M2.5 13v4M21.5 13v4" opacity=".7"/>',
  weight: '<g class="m drop"><path d="M8 9h8l3 11H5z" fill="currentColor" fill-opacity=".25"/><circle cx="12" cy="6" r="2.2"/></g>',
  loop: '<g class="m dash"><path d="M2.5 12c2.2-7 4.3-7 6.5 0s4.3 7 6.5 0 2.4-3.6 3.7-3"/><path d="M19.3 5.8l.6 3.4-3.4.6"/></g>',
  copy: '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M5 16V6a2 2 0 012-2h8"/>',
  clear: '<path d="M9.5 19.5L3 13l9-9 7 7-6.5 6.5z"/><path d="M6.5 10l7 7M12 19.5h9"/>',
  hand: '<path d="M8 12V6.5a1.5 1.5 0 013 0V11m0-1.5V5a1.5 1.5 0 013 0v5m0-3a1.5 1.5 0 013 0v6.5c0 3.6-2.2 6-5.5 6-2.6 0-4-1.2-5.3-3.3L4.8 13.4a1.5 1.5 0 012.4-1.8L8 12.7"/>',
  move: '<path d="M12 3v18M3 12h18"/><path d="M9.5 5.5L12 3l2.5 2.5M9.5 18.5L12 21l2.5-2.5M5.5 9.5L3 12l2.5 2.5M18.5 9.5L21 12l-2.5 2.5"/>',
  more: '<circle cx="5.5" cy="12" r="1.7" fill="currentColor"/><circle cx="12" cy="12" r="1.7" fill="currentColor"/><circle cx="18.5" cy="12" r="1.7" fill="currentColor"/>',
};
export const GESTURES = ['hit', 'push', 'twist', 'wind', 'shake', 'weight', 'loop'];
export const icon = (name, size = 24) => `<svg xmlns="http://www.w3.org/2000/svg" class="gi gi-${name}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${P[name]}</svg>`;

// the surface each gesture lights in the 3D view (ghud.hover), and what a gesture state (gesture.js `ui`) is called
export const SURFACE = { hit: 'plate', push: 'plate', twist: 'rim', wind: 'ball', shake: 'table', weight: 'plate', loop: 'plate' };
export function activeOf(s) {
  if (!s) return null;
  if (s.phase === 'loop') return 'loop';
  return { plate: s.phase === 'charge' ? 'hit' : 'push', rim: 'twist', ball: 'wind', table: 'shake' }[s.key] ?? null;
}
