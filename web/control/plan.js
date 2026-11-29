// The control page's fixed layout: which windows go where (main.js). Its modes are the host's: hello.modes (host/live.py MODES).
/** @param {{ modes: { name: string }[] }} hello @returns {string[]} the mode names; idle: no mode (the host holds; the machine may be off) */
export const modeNames = (hello) => hello.modes.map((m) => m.name);
export const PLAN = { left: ['power', 'target', 'script', 'collision', 'pitcher', 'disturb', 'legs'], right: ['drives', 'tracking', 'ball', 'camera', 'compare', 'calibrate'],
  bottom: ['now', 'time', 'runbook'], fill: 'time',
  sizes: { power: 'm', target: 'm', script: 'm', collision: 'm', pitcher: 'm', disturb: 'm', legs: 'm', now: 'm', time: 'm', drives: 'm',
    tracking: 'm', ball: 'm', camera: 's', compare: 'm', calibrate: 'm', runbook: 'm' },
  // the smallest size a window's own layout may take when the desk does not fit (win/desk.js fit): min per window (its controls
  // stay usable), else 's' (its summary) — or the collapsed 'c' for those shrink lists, the first shrunk first
  min: { power: 'm', target: 'm', disturb: 'm', time: 's' }, // Disturb keeps its kind row and End loads: it never collapses to its title;
  // the bottom row's Time keeps a chart (its collapsed title is wider than the room the row leaves)
  // the cards first (the Pitcher's column is the tallest; once it is a title, Disturb takes the column beside it), then the bottom
  // row and the instruments: a clash in the desktop layout costs the instruments, the user's main view keeps them expanded
  shrink: ['pitcher', 'script', 'collision', 'now', 'time', 'tracking', 'drives', 'ball', 'camera', 'compare', 'calibrate', 'runbook'],
  squeeze: { disturb: 160 }, // px: the least a column may give a window whose body scrolls (win/geometry.js stack): its kind row and End loads
  safety: ['power'], // windows that stay above every other one (win/desk.js lift): nothing covers their controls
  // a narrow view (win/strip.js): the instruments are collapsed tiles along the bottom edge; the columns and Now take the rest
  strip: ['drives', 'tracking', 'time', 'ball', 'camera', 'compare'],
  narrow: { right: [], bottom: ['now'], fill: 'now', min: { power: 's', target: 's', disturb: 'm' },
    shrink: ['pitcher', 'script', 'collision', 'now'] } };
// the phone's sheet (win/phone.js): Control holds the desk's left column, Monitor its bottom row then its right column
/** @param {{ left: string[], bottom: string[], right: string[] }} plan @returns {{ Control: string[], Monitor: string[] }} */
export const phoneGroups = (plan) => ({ Control: plan.left, Monitor: [...plan.bottom, ...plan.right] });
