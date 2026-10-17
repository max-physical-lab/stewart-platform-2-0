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
import { makePool } from './method/pool.mjs';
import { makeSearch } from './method/search.mjs';
import { builtParams } from './method/ops.mjs';
import { loadSpec } from './method/spec.mjs';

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
  const t0 = performance.now();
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
    appendFileSync(logFile, `${JSON.stringify({ t: Math.round(performance.now() - t0), ...x })}\n`);
    if (x.ev === 'boundary' || x.ev === 'certified' || x.ev === 'nonmonotone' || x.ev === 'screen-fill') {
      console.log(`${((performance.now() - t0) / 1000).toFixed(1).padStart(6)} s  ${JSON.stringify(x)}`);
    }
  };
  const cache = openCache();
  const workers = a.workers ?? spec.run.workers ?? Math.max(1, cpus().length - 1);
  console.log(`study ${spec.name}-${hash}: ${workers} workers, cache ${cache.fp} (${cache.size()} entries)`);
  const pool = await makePool(workers);
  const tReady = performance.now();
  try {
    const ev = makeEvaluator({ pool, cache, spec, built, legs: rig.legs.length, log });
    const search = makeSearch({ ev, spec, log });
    const baseline = spec.objective.baseline === 'built' ? built : spec.objective.baseline;
    const res = await decide({ ev, search, spec, baseline, log });
    const out = { name: spec.name, hash, fingerprint: cache.fp, workers, ...res,
      wall: { setup: Math.round(tReady - t0), ...res.ms, total: Math.round(performance.now() - t0) },
      cpuMs: Math.round(pool.busyMs()) };
    delete out.ms;
    writeFileSync(new URL('result.json', dir), JSON.stringify(out, null, 1));
    const p = out.pick;
    console.log(`\nscreen (${spec.fidelity.screen.dirs + 12} rays, refine ${spec.fidelity.screen.refine}):`);
    for (const r of out.screen) {
      console.log(`  ${search.fName} ${String(r[search.fName]).padStart(6)}  ${r.none ? 'no valid boundary design'
        : `${search.bName} ${r.design[search.bName]}  sMin ${r.sMin.toFixed(3)}  J ${r.J.toFixed(3)}  Q ${r.Q.toFixed(3)}`}`);
    }
    console.log(`certify (${spec.fidelity.certify.dirs + 12} rays, refine ${spec.fidelity.certify.refine}):`);
    for (const r of out.certify) {
      console.log(`  ${search.fName} ${String(r[search.fName]).padStart(6)}  ${r.none ? 'no valid boundary design'
        : `${search.bName} ${r.design[search.bName]}  sMin ${r.sMin.toFixed(3)}  J ${r.J.toFixed(3)}  Q ${r.Q.toFixed(3)}  (bound ${r.ub.toFixed(3)})`}`);
    }
    if (out.boundViolations.length) console.log(`bound premise broken: ${JSON.stringify(out.boundViolations)}`);
    console.log(p ? `\npick: ${JSON.stringify(p.design)}  Q ${p.Q.toFixed(3)}  J ${p.J.toFixed(3)}  sMin ${p.sMin.toFixed(3)}`
      + `  (ties: ${out.tied.length})` : '\nno valid design');
    console.log(`wall ${(out.wall.total / 1000).toFixed(1)} s (setup ${(out.wall.setup / 1000).toFixed(1)}, screen ${(out.wall.screen / 1000).toFixed(1)},`
      + ` certify ${(out.wall.certify / 1000).toFixed(1)}), cpu ${(out.cpuMs / 1000).toFixed(0)} s -> ${new URL('result.json', dir).pathname}`);
  } finally {
    await pool.close();
  }
}

await main();
