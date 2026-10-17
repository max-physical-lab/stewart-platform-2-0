// Run a design study from its spec (design/method/spec.mjs):
//   node design/run.mjs design/studies/plate-e5.json [--workers n]
// -> design/out/studies/<name>-<hash>/ result.json (decision, screen and
// certify tables, certificate, wall times), log.jsonl (every evaluation),
// spec.json (the normalized spec the hash is of). Evaluations are cached
// across studies (design/method/cache.mjs): a rerun only computes what is new.
import { mkdirSync, readFileSync, writeFileSync, appendFileSync } from 'node:fs';
import { cpus } from 'node:os';
import { openCache } from './method/cache.mjs';
import { decide } from './method/decide.mjs';
import { makeEvaluator } from './method/evaluator.mjs';
import { makeFunnel } from './method/funnel.mjs';
import { makePool } from './method/pool.mjs';
import { makeSearch } from './method/search.mjs';
import { builtParams } from './method/ops.mjs';
import { loadSpec } from './method/spec.mjs';

// JSON has no ±∞ or NaN (JSON.stringify writes null): result.json and
// log.jsonl write them as the strings "Infinity", "-Infinity", "NaN"
const json = (x, indent) => JSON.stringify(x, (k, v) => (typeof v === 'number' && !Number.isFinite(v) ? String(v) : v), indent);

function args(argv) {
  const a = { file: null, workers: null };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--workers') a.workers = Number(argv[++i]);
    else if (argv[i].startsWith('--')) throw new Error(`bad argument ${argv[i]}`);
    else if (a.file) throw new Error('one spec file');
    else a.file = argv[i];
  }
  if (!a.file) throw new Error('usage: node design/run.mjs spec.json [--workers n]');
  if (a.workers !== null && !(Number.isInteger(a.workers) && a.workers >= 1)) throw new Error('--workers: a positive integer');
  return a;
}

async function main() {
  const t0 = performance.now(), cpu0 = process.cpuUsage();
  const a = args(process.argv.slice(2));
  const rig = JSON.parse(readFileSync(new URL('../web/assets/rig.json', import.meta.url)));
  const built = builtParams(rig);
  const { spec, hash } = loadSpec(a.file, built);
  const dir = new URL(`./out/studies/${spec.name}-${hash}/`, import.meta.url);
  mkdirSync(dir, { recursive: true });
  writeFileSync(new URL('spec.json', dir), JSON.stringify(spec, null, 1));
  const logFile = new URL('log.jsonl', dir);
  writeFileSync(logFile, '');
  const log = (x) => {
    appendFileSync(logFile, `${json({ t: Math.round(performance.now() - t0), ...x })}\n`);
    if (['boundary', 'certified', 'nonmonotone', 'screen-fill', 'calibrated', 'proxy-move', 'certify-polls'].includes(x.ev) && (x.ev !== 'boundary' || x.level !== 'proxy')) {
      console.log(`${((performance.now() - t0) / 1000).toFixed(1).padStart(6)} s  ${json(x)}`);
    }
  };
  const cache = openCache();
  const workers = a.workers ?? spec.run.workers ?? Math.max(1, cpus().length - 1);
  console.log(`study ${spec.name}-${hash}: ${workers} workers, cache ${cache.fp} (${cache.size()} entries)`);
  const pool = await makePool(workers);
  const tReady = performance.now();
  try {
    const ev = makeEvaluator({ pool, cache, spec, built, legs: rig.legs.length, log });
    const baseline = spec.objective.baseline === 'built' ? built : spec.objective.baseline;
    const res = spec.search.strategy === 'funnel' ? await makeFunnel({ ev, spec, log }).run(baseline)
      : await decide({ ev, search: makeSearch({ ev, spec, log }), spec, baseline, log });
    const cpu = process.cpuUsage(cpu0);
    const out = { name: spec.name, hash, fingerprint: cache.fp, workers, ...res,
      wall: { setup: Math.round(tReady - t0), ...res.ms, total: Math.round(performance.now() - t0) },
      // CPU of the process, workers included; busy = summed task wall time
      // in the workers (larger when the machine is shared)
      cpuMs: Math.round((cpu.user + cpu.system) / 1000), busyMs: Math.round(pool.busyMs()) };
    delete out.ms;
    writeFileSync(new URL('result.json', dir), json(out, 1));
    const names = Object.keys(spec.design.free), bName = Object.keys(spec.design.boundary)[0];
    const fmt = (r) => (r.none ? `${names.map((n) => `${n} ${r[n]}`).join('  ')}: no valid boundary design`
      : `${names.map((n) => `${n} ${r.design[n]}`).join('  ')}  ${bName} ${r.design[bName]}  sMin ${r.sMin.toFixed(3)}  J ${r.J.toFixed(3)}  Q ${r.Q.toFixed(3)}`
        + (r.rays != null ? `  (lowest bound ${r.ub.toFixed(3)}, ${r.rays} certify rays on it${r.rise ? `, β_C ${Math.abs(r.rise)} step${Math.abs(r.rise) > 1 ? 's' : ''} ${r.rise > 0 ? 'above' : 'below'} the screen's` : ''})` : ''));
    // funnel tables: the best by Q (there are many points); one variable: every point in lattice order
    const table = (title, rows, n = out.proxy ? 12 : Infinity) => {
      const v = (r) => (r.none ? r[names[0]] : r.design[names[0]]);
      const shown = [...rows].sort(out.proxy ? (a, b) => (b.Q ?? -Infinity) - (a.Q ?? -Infinity) : (a, b) => v(a) - v(b));
      console.log(`${title}${rows.length > n ? ` (best ${n} of ${rows.length} by Q)` : ''}:`);
      for (const r of shown.slice(0, n)) console.log(`  ${fmt(r)}`);
    };
    const L = spec.fidelity;
    if (out.proxy) {
      console.log(`\ncalibrated deciding pairs: ${out.calibration.pairs.map((p) => p.join(' × ')).join('; ') || 'none'}`);
      if (out.calibration.misses.length) console.log(`proxy misses: ${out.calibration.misses.map((p) => p.join(' × ')).join('; ')}`);
      if (out.calibration.homeOnly.length) console.log(`home-only pairs the proxy lacks (its home check is full): ${out.calibration.homeOnly.map((p) => p.join(' × ')).join('; ')}`);
      table(`proxy (${L.proxy.dirs + 12} rays)`, out.proxy);
    }
    table(`\nscreen (${L.screen.dirs + 12} rays, refine ${L.screen.refine})`, out.screen);
    table(`certify (${L.certify.dirs + 12} rays, refine ${L.certify.refine})`, out.certify);
    const dropped = out.pruned.filter((r) => r.bound !== undefined && !r.none), none = out.pruned.filter((r) => r.none), rc = out.rayCount;
    console.log(`certificate: ${out.certify.length} certified, ${dropped.length} dropped by their bound after ${dropped.reduce((a, r) => a + r.rays, 0)} certify rays`
      + ` (${dropped.filter((r) => !r.rays).length} with none)${none.length ? `, ${none.length} with no valid ${bName} at the certify level` : ''}`
      + `; certify rays run ${rc.run.certify ?? 0}, reused ${rc.reused.certify ?? 0} (unrefined rays another level ran)`);
    if (out.boundViolations.length) console.log(`bound premise broken: ${json(out.boundViolations)}`);
    if (out.atBound?.length) console.log(`pick on the bound of: ${out.atBound.join(', ')} (widen and rerun)`);
    if (out.local === false) console.log('screen search did not reach a local optimum');
    const p = out.pick;
    console.log(p ? `\npick: ${JSON.stringify(p.design)}  Q ${p.Q.toFixed(3)}  J ${p.J.toFixed(3)}  sMin ${p.sMin.toFixed(3)}`
      + `  (ties: ${out.tied.length})` : '\nno valid design');
    console.log(`wall ${(out.wall.total / 1000).toFixed(1)} s (${Object.entries(out.wall).filter(([k]) => k !== 'total')
      .map(([k, v]) => `${k} ${(v / 1000).toFixed(1)}`).join(', ')}), cpu ${(out.cpuMs / 1000).toFixed(0)} s (workers busy ${(out.busyMs / 1000).toFixed(0)} s) -> ${new URL('result.json', dir).pathname}`);
  } finally {
    await pool.close();
  }
}

await main();
