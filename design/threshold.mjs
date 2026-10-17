// Smallest collision-free β per (e, r): the plate pair angle below which the
// platform's own parts (legs of a pair, mounts, plate) touch somewhere it can
// reach. Starts from the home-pose threshold (study --home-only results) and
// bisects β to `res` degrees with full-ray coverage (study.mjs), all (e, r)
// pairs of a round in parallel. Every evaluated design (coverage + full
// model) is kept in design/out/<out>.jsonl. A design whose legs cannot close
// at home counts as not collision-free; a failed design stops the search.
//   node design/threshold.mjs home_scan.json [--e 5:20:5] [--r 90:160:10]
//        [--res 0.5] [--workers 9] [--out threshold] [--reuse a.jsonl,…]
// --e: total crank extensions (default the built one, rig.crank_extension);
// --e, --r: `v`, `v0:v1:dv` or `a,b,c`. Files (home scan, --reuse) are in design/out
// (.json or .jsonl). This run rewrites <out>.jsonl, <out>_round.jsonl (the
// round in progress) and <out>_round.json, so --reuse cannot name them: to
// resume, move <out>.jsonl and <out>_round.jsonl aside and pass them to --reuse.
import { execFileSync } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { range } from './cli.mjs';
import { betaMax, builtExtension } from './variant.mjs';

const OUT = new URL('./out/', import.meta.url);
const STUDY = fileURLToPath(new URL('./study.mjs', import.meta.url));
const inOut = (f) => fileURLToPath(new URL(f, OUT));
const read = (f) => {
  const text = readFileSync(f, 'utf8');
  return String(f).endsWith('.jsonl') ? text.split('\n').filter(Boolean).map((l) => JSON.parse(l)) : JSON.parse(text);
};
const key = (d) => `${d.e}/${d.r}`;

function args(argv) {
  const a = { e: null, r: '90:160:10', res: '0.5', workers: '9', out: 'threshold', reuse: '' };
  if (!argv[0] || argv[0].startsWith('--')) throw new Error('usage: threshold.mjs home_scan.json [flags]');
  for (let i = 1; i < argv.length; i += 2) {
    const k = argv[i].replace(/^--/, '');
    if (!(k in a) || argv[i + 1] === undefined) throw new Error(`bad argument ${argv[i]}`);
    a[k] = argv[i + 1];
  }
  const rig = JSON.parse(readFileSync(new URL('../web/assets/rig.json', import.meta.url)));
  const built = builtExtension(rig), es = a.e === null ? [built] : range(a.e, 'e');
  if (!es.every((e) => e >= built)) throw new Error(`--e ${a.e}: total extensions, >= the built ${built} mm`);
  const res = Number(a.res), workers = Number(a.workers), cap = betaMax(rig);
  // probes are keyed to 0.001° (study designKey): a finer step would re-probe the same β
  if (!(res >= 0.001 && res < cap)) throw new Error(`--res ${a.res}: want 0.001 <= res < ${cap}`);
  if (!Number.isInteger(workers) || workers < 1) throw new Error(`--workers ${a.workers}`);
  const out = inOut(`${a.out}.jsonl`), reuse = a.reuse.split(',').filter(Boolean).map(inOut);
  const mine = [out, inOut(`${a.out}_round.jsonl`), inOut(`${a.out}_round.json`)].map((f) => f.toLowerCase()); // APFS ignores case
  const clash = reuse.filter((f) => mine.includes(f.toLowerCase()));
  if (clash.length) throw new Error(`--reuse ${clash}: rewritten by this run, move it aside first`);
  return { home: argv[0], es, rs: range(a.r, 'r'), res, workers: String(workers), out: a.out, all: out, reuse,
    betaMax: cap };
}

async function main() {
  const o = args(process.argv.slice(2));
  const home = read(new URL(o.home, OUT)).filter((x) => x.home && !x.design.baseline);
  if (home.some((x) => x.design.radius !== undefined)) {
    throw new Error(`${o.home}: home scan of designs with a fixed plate radius; thresholds are on the smallest disks`);
  }
  const state = new Map(); // (e, r) -> { bad: highest β known to collide, good: lowest known clear }
  for (const e of o.es) {
    for (const r of o.rs) {
      const v = home.filter((x) => x.design.e === e && x.design.r === r);
      const hit = v.filter((x) => x.home.violation).map((x) => x.design.beta);
      if (!v.length) throw new Error(`no home scan for e=${e} r=${r}`);
      state.set(key({ e, r }), { e, r, bad: Math.max(...hit, Math.min(...v.map((x) => x.design.beta)) - o.res),
        good: null, step: 1.5 });
    }
  }
  const all = o.all;
  writeFileSync(all, '');
  const reuse = [...o.reuse, all].join(',');
  for (let round = 1; ; round++) {
    const probes = [];
    for (const s of state.values()) {
      if (s.good !== null && s.good - s.bad <= o.res + 1e-9) continue;
      const top = o.betaMax - o.res; // the largest β probed
      if (s.good === null && s.bad >= top - 1e-9) throw new Error(`e=${s.e} r=${s.r}: no collision-free β up to ${top}°`);
      let beta = s.good === null ? Math.min(s.bad + s.step, top) : Math.round(((s.bad + s.good) / 2) / o.res) * o.res;
      if (s.good !== null) beta = Math.min(Math.max(beta, s.bad + o.res), s.good - o.res); // strictly inside
      probes.push({ e: s.e, r: s.r, beta: +beta.toFixed(3) });
    }
    if (!probes.length) break;
    const file = inOut(`${o.out}_probes.json`), stream = inOut(`${o.out}_round.jsonl`);
    writeFileSync(file, JSON.stringify(probes));
    writeFileSync(stream, ''); // never read an earlier round's results
    console.log(`round ${round}: ${probes.length} designs`);
    let failed = null;
    try {
      execFileSync('node', [STUDY, '--designs', file, '--workers', o.workers, '--out', `${o.out}_round`,
        '--reuse', reuse], { stdio: ['ignore', 'inherit', 'inherit'] });
    } catch (e) { failed = e; }
    const got = read(stream);
    for (const x of got) appendFileSync(all, `${JSON.stringify(x)}\n`); // the baseline too: later rounds reuse it
    const errors = got.filter((x) => x.error).map((x) => `e=${x.design.e} r=${x.design.r} β=${x.design.beta}: ${x.error}`);
    if (failed || errors.length) throw new Error(`round ${round}: study failed${errors.length ? `\n  ${errors.join('\n  ')}` : `: ${failed.message}`}`);
    const id = (d) => `${key(d)}/${d.beta}`, asked = new Set(probes.map(id));
    const seen = new Set(got.filter((x) => !x.design.baseline).map((x) => id(x.design)));
    const lost = probes.filter((p) => !seen.has(id(p))), extra = [...seen].filter((k) => !asked.has(k));
    if (lost.length || extra.length) throw new Error(`round ${round}: results do not match the probes (missing ${JSON.stringify(lost)}, unexpected ${extra})`);
    for (const x of got) {
      if (x.design.baseline) continue;
      const s = state.get(key(x.design));
      if (x.infeasible) console.log(`  e=${s.e} r=${s.r} β=${x.design.beta}: ${x.infeasible} (not collision-free)`);
      if (x.valid) s.good = Math.min(s.good ?? Infinity, x.design.beta);
      else { s.bad = Math.max(s.bad, x.design.beta); if (s.good === null) s.step *= 2; }
    }
  }
  const table = [...state.values()].map(({ e, r, good }) => ({ e, r, beta: good }));
  writeFileSync(new URL(`${o.out}.json`, OUT), JSON.stringify(table, null, 1));
  for (const e of o.es) console.log(`e=${e}`, table.filter((t) => t.e === e).map((t) => `${t.r}:${t.beta}`).join(' '));
}

await main();
