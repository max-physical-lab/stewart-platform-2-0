// The control page's desk columns (main.js): which windows start in the left column, the right column and the bottom row, from the
// registry (window/registry.js: each window's layout.column, in its order). What a window is sized and shrunk by is its own layout; the bottom
// row's fill and the narrow view's columns are the plan's. Its modes are the host's: hello.modes (host/contract/modereg.py).
import { columnOf } from './window/registry.js';
/** @param {{ modes: { name: string }[] }} hello @returns {string[]} the mode names; idle: no mode (the host holds; the machine may be off) */
export const modeNames = (hello) => hello.modes.map((m) => m.name);
export const PLAN = { left: columnOf('left'), right: columnOf('right'), bottom: columnOf('bottom'),
  fill: 'time', // the bottom row's window that takes the room left
  // a narrow view (win/strip.js): the instruments are collapsed tiles along the bottom edge; the columns and Now take the rest
  narrow: { right: [], bottom: ['now'], fill: 'now' } };
// the phone's sheet (win/phone.js): Control holds the desk's left column, Monitor its bottom row then its right column
/** @param {{ left: string[], bottom: string[], right: string[] }} plan @returns {{ Control: string[], Monitor: string[] }} */
export const phoneGroups = (plan) => ({ Control: plan.left, Monitor: [...plan.bottom, ...plan.right] });
