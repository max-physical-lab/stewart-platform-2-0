// Number formatting for the agent page: a row of numbers at fixed places in padded columns (the status lines of simview.js and agent-setup.js).

/** @param {number[] | null | undefined} a @param {number} [d] @param {number} [width] a missing row is a dash */
export const numRow = (a, d = 2, width = 7) => (a ? a.map((x) => x.toFixed(d).padStart(width)).join('') : '   —');
