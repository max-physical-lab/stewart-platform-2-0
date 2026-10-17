// Plate selection from design studies: every valid design (no plate-caused
// stop on any ray) against the built plate, worst case over the poses the
// design reaches (fullReach; designs without coverage are left out).
//   node design/select.mjs a.json b.jsonl … [--threshold threshold.json] [--tie 0.02] [--json out.json]
// Studies are merged per design (later files win, except that a run without
// coverage never hides one with it and a coverage run without the full model
// drops the earlier fullReach; coverage reclassified with the current
// rules, as study --reuse does; failed/infeasible results are counted). They must share one built plate
// (the baseline every ratio is against) and one ray set. Prints
//   threshold   the smallest collision-free β per (e, r) (threshold.mjs) with
//               its figures — the stiffest plate each (e, r) admits — ranked
//               by Q = J·sMin²: stiffness and reach trade like a gear ratio
//               (crank rate per platform rate c: K ∝ c², range-limited reach
//               ∝ 1/c), so Q is the stiffness a design delivers per squared
//               workspace — what the plate geometry adds beyond that trade.
//               The pick = among the threshold designs within --tie (relative)
//               of the highest Q, the stiffest (highest J): stability first
//   pareto      designs no other beats on stability J = min(Kt, Kr), workspace
//               sMin and dynamics min(aT, aR) (all relative to the built plate)
// Ratios: Kt/Kr stiffness, aT/aR acceleration, vT/vR speed (×built plate);
// fn lowest natural frequency (Hz), ir load-to-drive inertia ratio.
import { readFileSync, writeFileSync } from 'node:fs';
import { COVERAGE, reclassify } from './evaluate.mjs';

const OUT = new URL('./out/', import.meta.url);
const read = (f) => {
  const text = readFileSync(new URL(f, OUT), 'utf8');
  return f.endsWith('.jsonl') ? text.split('\n').filter(Boolean).map((l) => JSON.parse(l)) : JSON.parse(text);
};
const key = (d) => {
  if (![d.r, d.beta, d.e].every(Number.isFinite)) throw new Error(`design without r, beta, e: ${JSON.stringify(d)}`);
  return [d.r, d.beta, d.e, ...(d.radius === undefined ? [] : [d.radius])].map((v) => v.toFixed(3)).join('/');
};
// Coverage ray set: directions and bisection depth (runs before `refine` was stored used 3).
const raySet = (x) => JSON.stringify([x.refine ?? 3, x.rays.map((r) => r.dir.map((v) => +v.toFixed(9)))]);

function args(argv) {
  const a = { files: [], threshold: null, json: null, tie: 0.02 };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--threshold' || argv[i] === '--json') a[argv[i].slice(2)] = argv[++i];
    else if (argv[i] === '--tie') {
      const v = argv[++i];
      a.tie = v?.trim() ? Number(v) : NaN;
      if (!(a.tie >= 0 && a.tie < 1)) throw new Error(`--tie ${v}: want 0 <= tie < 1`);
    }
    else if (argv[i].startsWith('--')) throw new Error(`bad argument ${argv[i]}`);
    else a.files.push(argv[i]);
  }
  if (!a.files.length) throw new Error('usage: select.mjs study.json… [--threshold t.json] [--tie 0.02] [--json out.json]');
  return a;
}

export function rowsOf(results) {
  const by = new Map(), bases = new Map(), sets = new Set(); // the built plate is kept apart: it may also be a design
  let failed = 0;
  for (const x of results) {
    if (x.error || x.infeasible) { failed++; continue; }
    const m = x.design.baseline ? bases : by, k = key(x.design), prev = m.get(k) ?? {};
    let y = x.rays?.length ? reclassify(x) : x;
    if (x.rays?.length) sets.add(raySet(x));
    else if (prev.rays?.length) y = Object.fromEntries(Object.entries(x).filter(([f]) => !COVERAGE.includes(f)));
    const merged = { ...prev, ...y };
    if (x.rays?.length && !x.fullReach) delete merged.fullReach; // computed on the earlier rays
    m.set(k, merged);
  }
  if (sets.size > 1) throw new Error(`studies on ${sets.size} different ray sets (--dirs/--seed/--refine): not comparable`);
  const built = [...bases.values()].filter((x) => x.fullReach);
  if (built.length !== 1) {
    throw new Error(built.length ? `studies of ${built.length} different built plates: ${built.map((x) => key(x.design)).join(', ')}`
      : 'no built-plate baseline with coverage in the studies');
  }
  const base = built[0], B = base.fullReach;
  const rows = [...by.values()].filter((x) => x.valid && x.rays?.length && x.fullReach)
    .map((x) => {
      const f = x.fullReach;
      const { r: rr, beta, e, radius } = x.design; // a stock radius stays part of the design (its own key)
      const r = { design: { r: rr, beta, e, ...(radius === undefined ? {} : { radius }) }, sMin: x.sMin, sMean: x.sMean,
        Kt: f.stiffT / B.stiffT, Kr: f.stiffR / B.stiffR, aT: f.accT / B.accT, aR: f.accR / B.accR,
        vT: f.velT / B.velT, vR: f.velR / B.velR, fn: f.natural, ir: f.inertia, plateRadius: x.plateRadius };
      const J = Math.min(r.Kt, r.Kr);
      return { ...r, J, Q: J * r.sMin ** 2 / base.sMin ** 2, dyn: Math.min(r.aT, r.aR) };
    });
  return { rows, failed, base: { design: base.design, sMin: base.sMin, ...B } };
}

// The rows of a threshold table (smallest collision-free β per e, r; on the
// smallest disks, so no radius): {design, missing} where a row has no data.
export function thresholdRows(rows, table, name = 'threshold table') {
  const at = new Map();
  for (const r of rows) {
    const k = key(r.design);
    if (at.has(k)) throw new Error(`two rows for design ${k}`);
    at.set(k, r);
  }
  if (table.some((t) => !Number.isFinite(t.beta))) throw new Error(`${name}: rows without a threshold β`);
  if (table.some((t) => t.radius !== undefined)) throw new Error(`${name}: rows with a plate radius; thresholds are on the smallest disks`);
  return table.map((t) => at.get(key(t)) ?? { design: t, missing: true });
}

const dominates = (b, a) => b.J >= a.J && b.sMin >= a.sMin && b.dyn >= a.dyn
  && (b.J > a.J || b.sMin > a.sMin || b.dyn > a.dyn);
export const pareto = (rows) => rows.filter((a) => !rows.some((b) => b !== a && dominates(b, a)));

const fmt = (r) => `e${r.design.e} r${r.design.r} β${r.design.beta}${r.design.radius ? ` R${r.design.radius}` : ''}`.padEnd(18)
  + `sMin ${r.sMin.toFixed(2)} sMean ${r.sMean.toFixed(2)} | Kt×${r.Kt.toFixed(2)} Kr×${r.Kr.toFixed(2)}`
  + ` | aT×${r.aT.toFixed(2)} aR×${r.aR.toFixed(2)} vT×${r.vT.toFixed(2)} vR×${r.vR.toFixed(2)}`
  + ` | fn ${r.fn.toFixed(1)} Hz ir ${r.ir.toFixed(1)} | R ${r.plateRadius.toFixed(0)} | Q ${r.Q.toFixed(2)}`;

function main() {
  const a = args(process.argv.slice(2));
  const { rows, base, failed } = rowsOf(a.files.flatMap(read));
  if (failed) console.log(`${failed} failed or infeasible results left out`);
  console.log(`built plate r${base.design.r.toFixed(1)} β${base.design.beta.toFixed(1)}: sMin ${base.sMin.toFixed(2)}`
    + ` Kt ${base.stiffT.toFixed(1)} N/mm Kr ${base.stiffR.toFixed(2)} N·m/° aT ${base.accT.toFixed(1)} m/s²`
    + ` aR ${base.accR.toFixed(0)} rad/s² vT ${base.velT.toFixed(2)} m/s fn ${base.natural.toFixed(1)} Hz ir ${base.inertia.toFixed(1)}`);
  const out = { base, rows, threshold: null, tie: a.tie, pareto: pareto(rows) };
  if (a.threshold) {
    out.threshold = thresholdRows(rows, read(a.threshold), a.threshold);
    console.log('\nthreshold (smallest collision-free β per e, r), by Q = J·sMin²:');
    const ranked = out.threshold.filter((r) => !r.missing).sort((x, y) => y.Q - x.Q);
    for (const r of out.threshold.filter((x) => x.missing)) console.log(`  e${r.design.e} r${r.design.r} β${r.design.beta}: no full-model data`);
    for (const r of ranked) console.log(`  ${fmt(r)}`);
    const tied = ranked.filter((r) => r.Q >= (1 - a.tie) * (ranked[0]?.Q ?? 0));
    out.pick = tied.reduce((b, r) => (b === null || r.J > b.J ? r : b), null);
    if (out.pick) {
      console.log(`\npick: e${out.pick.design.e} r${out.pick.design.r} β${out.pick.design.beta} (Q ${out.pick.Q.toFixed(3)},`
        + ` J ${out.pick.J.toFixed(3)}: stiffest of ${tied.length} within ${a.tie * 100}% of the best Q ${ranked[0].Q.toFixed(3)}; built plate 1)`);
    }
  }
  console.log(`\n${rows.length} valid designs; Pareto on J = min(Kt, Kr), sMin, min(aT, aR) (${out.pareto.length}):`);
  for (const r of [...out.pareto].sort((x, y) => y.J - x.J)) console.log(`  ${fmt(r)}`);
  if (a.json) writeFileSync(new URL(a.json, OUT), JSON.stringify(out, null, 1));
}

if (import.meta.url === `file://${process.argv[1]}`) main();
