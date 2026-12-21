// Number formatting the agent and monitor pages share: a null-safe fixed (a missing value stays missing, so the caller's dash
// logic reads it), and a row of numbers at fixed places in padded columns (the status lines of simview.js and agent-setup.js).

/** @param {number | null | undefined} x @param {number} d @returns {string | null} */
export const fixed = (x, d) => (x == null ? null : x.toFixed(d));

/** @param {number[] | null | undefined} a @param {number} [d] @param {number} [width] a missing row is a dash */
export const numRow = (a, d = 2, width = 7) => (a ? a.map((x) => x.toFixed(d).padStart(width)).join('') : '   —');
