// The control page's fixed layout: its modes and which windows go where (main.js).
export const MODES = ['idle', 'script', 'stream', 'move', 'balance', 'catch', 'return']; // idle: no mode (the host holds; the machine may be off)
export const PLAN = { left: ['power', 'target', 'script', 'collision', 'pitcher', 'return', 'disturb'], right: ['drives', 'tracking', 'ball', 'camera'],
  bottom: ['now', 'time'], fill: 'time',
  sizes: { power: 'm', target: 'm', script: 'm', collision: 'm', pitcher: 'm', return: 'm', disturb: 'm', now: 'm', time: 'm', drives: 'm',
    tracking: 'm', ball: 'm', camera: 's' },
  // the smallest size a window's own layout may take when the desk does not fit (win/desk.js fit): min per window (its controls
  // stay usable), else 's' (its summary) — or the collapsed 'c' for those shrink lists, the first shrunk first
  min: { power: 'm', target: 'm', disturb: 'm' }, // Disturb keeps its kind row and End loads: it never collapses to its title
  shrink: ['tracking', 'drives', 'time', 'ball', 'camera', 'now', 'return', 'collision', 'script', 'pitcher'], // charts and instruments first
  safety: ['power'] }; // windows that stay above every other one (win/desk.js lift): nothing covers their controls
