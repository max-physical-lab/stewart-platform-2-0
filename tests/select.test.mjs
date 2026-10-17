// design/select.mjs merge rules on synthetic study results: the built plate
// is kept apart from the designs, every ratio is against it, a run without
// coverage never hides one with it, and mixed inputs are refused.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { rowsOf, thresholdRows } from '../design/select.mjs';

const DIRS = [[1, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0]];
const full = (k) => ({ stiffT: k, stiffR: k, accT: 1, accR: 1, velT: 1, velR: 1, natural: 1, inertia: 1 });
const run = (design, { s = 1, k = 1, dirs = DIRS, coverage = true, reach = true } = {}) => ({
  design, plateRadius: 100, full: full(k),
  ...(coverage ? { rays: dirs.map((dir) => ({ dir, s, stop: null })), refine: 3, home: { violation: null },
    valid: true, faults: 0, sMin: s, sMean: s } : {}),
  ...(coverage && reach ? { fullReach: full(k) } : {}),
});
const BUILT = { r: 120, beta: 9, e: 5 };

test('the built plate is the baseline and may also be a design', () => {
  const { rows, base } = rowsOf([run({ ...BUILT, baseline: true }, { s: 0.5, k: 2 }), run(BUILT, { s: 0.5, k: 2 }),
    run({ r: 110, beta: 10, e: 5 }, { s: 1, k: 1 })]);
  assert.equal(base.sMin, 0.5);
  assert.deepEqual(rows.map((r) => [r.design.r, r.J, r.Q]), [[120, 1, 1], [110, 0.5, 2]]);
});

test('a later run without coverage keeps the coverage; a later coverage run drops a stale fullReach', () => {
  const d = { r: 110, beta: 10, e: 5 }, b = run({ ...BUILT, baseline: true });
  let { rows } = rowsOf([b, run(d, { s: 0.8, k: 3 }), run(d, { k: 4, coverage: false })]);
  assert.equal(rows[0].sMin, 0.8);
  assert.equal(rows[0].Kt, 3, 'fullReach of the covered run');
  ({ rows } = rowsOf([b, run(d, { s: 0.8, k: 3 }), run(d, { s: 0.6, reach: false })]));
  assert.equal(rows.length, 0, 'coverage without a matching fullReach is not ranked');
});

test('failed designs are counted; mixed built plates or ray sets are refused', () => {
  const b = run({ ...BUILT, baseline: true });
  assert.equal(rowsOf([b, { design: BUILT, error: 'x' }, { design: BUILT, infeasible: 'y' }]).failed, 2);
  assert.throws(() => rowsOf([b, run({ r: 110, beta: 29, e: 0, baseline: true })]), /2 different built plates/);
  assert.throws(() => rowsOf([b, run({ r: 110, beta: 10, e: 5 }, { dirs: [DIRS[0]] })]), /different ray sets/);
  assert.throws(() => rowsOf([b, run({ r: 110, beta: 10 })]), /without r, beta, e/);
});

test('a design at a stock plate radius is its own row; a threshold looks up the smallest-disk one', () => {
  const d = { r: 115, beta: 9.1, e: 5 }, b = run({ ...BUILT, baseline: true });
  const { rows } = rowsOf([b, run(d, { s: 0.7, k: 2 }), run({ ...d, radius: 140 }, { s: 0.6, k: 3 })]);
  assert.deepEqual(rows.map((r) => [r.design.radius, r.sMin]), [[undefined, 0.7], [140, 0.6]]);
  assert.equal(thresholdRows(rows, [d])[0].sMin, 0.7);
  assert.throws(() => thresholdRows([...rows, rows[0]], [d]), /two rows/);
  assert.throws(() => thresholdRows(rows, [{ ...d, radius: 140 }]), /smallest disks/);
});
