// Smallest collision-free β per (e, r): the plate pair angle below which the
// platform's own parts (legs of a pair, mounts, plate) touch somewhere it can
// reach. Starts from the home-pose threshold (study --home-only results) and
// bisects β to `res` degrees with full-ray coverage (study.mjs), all (e, r)
// pairs of a round in parallel. Every evaluated design (coverage + full
// model) is kept in design/out/<out>.jsonl.
//   node design/threshold.mjs home_scan.json [--e 0,10,20,40] [--r 90:160:10]
//        [--res 0.5] [--workers 9] [--out threshold] [--reuse a.jsonl,…]
import { execFileSync } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';

const OUT = new URL('./out/', import.meta.url);
const STUDY = new URL('./study.mjs', import.meta.url).pathname;
const lines = (f) => readFileSync(f, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l));
const key = (d) => `${d.e}/${d.r}`;

function args(argv) {
  const a = { e: '0,10,20,40', r: '90:160:10', res: '0.5', workers: '9', out: 'threshold', reuse: '' };
  if (!argv[0] || argv[0].startsWith('--')) throw new Error('usage: threshold.mjs home_scan.json [flags]');
  for (let i = 1; i < argv.length; i += 2) {
    const k = argv[i].replace(/^--/, '');
    if (!(k in a) || argv[i + 1] === undefined) throw new Error(`bad argument ${argv[i]}`);
    a[k] = argv[i + 1];
  }
  const [r0, r1, dr] = a.r.split(':').map(Number), rs = [];
  for (let r = r0; r <= r1 + 1e-9; r += dr || 1) rs.push(r);
  return { home: argv[0], es: a.e.split(',').map(Number), rs, res: +a.res, workers: a.workers,
    out: a.out, reuse: a.reuse };
}

async function main() {
  const o = args(process.argv.slice(2));
  const home = JSON.parse(readFileSync(new URL(o.home, OUT))).filter((x) => x.home && !x.design.baseline);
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
  const all = new URL(`${o.out}.jsonl`, OUT);
  writeFileSync(all, '');
  const reuse = [o.reuse, all.pathname].filter(Boolean).join(',');
  for (let round = 1; ; round++) {
    const probes = [];
    for (const s of state.values()) {
      if (s.good !== null && s.good - s.bad <= o.res + 1e-9) continue;
      let beta = s.good === null ? s.bad + s.step : Math.round(((s.bad + s.good) / 2) / o.res) * o.res;
      if (s.good !== null) beta = Math.min(Math.max(beta, s.bad + o.res), s.good - o.res); // strictly inside
      probes.push({ e: s.e, r: s.r, beta: +beta.toFixed(3) });
    }
    if (!probes.length) break;
    const file = new URL(`${o.out}_round.json`, OUT).pathname;
    writeFileSync(file, JSON.stringify(probes));
    console.log(`round ${round}: ${probes.length} designs`);
    try {
      execFileSync('node', [STUDY, '--designs', file, '--workers', o.workers, '--out', `${o.out}_round`,
        '--reuse', reuse], { stdio: ['ignore', 'inherit', 'inherit'] });
    } catch { process.exitCode = 1; } // failed designs are in the stream as errors
    for (const x of lines(new URL(`${o.out}_round.jsonl`, OUT))) {
      appendFileSync(all, `${JSON.stringify(x)}\n`); // the baseline too: later rounds reuse it
      if (x.design.baseline) continue;
      const s = state.get(key(x.design));
      if (!s || x.error || x.infeasible) { if (s) s.bad = Math.max(s.bad, x.design.beta); continue; }
      if (x.valid) s.good = Math.min(s.good ?? Infinity, x.design.beta);
      else { s.bad = Math.max(s.bad, x.design.beta); if (s.good === null) s.step *= 2; }
    }
  }
  const table = [...state.values()].map(({ e, r, good }) => ({ e, r, beta: good }));
  writeFileSync(new URL(`${o.out}.json`, OUT), JSON.stringify(table, null, 1));
  for (const e of o.es) console.log(`e=${e}`, table.filter((t) => t.e === e).map((t) => `${t.r}:${t.beta}`).join(' '));
}

await main();
