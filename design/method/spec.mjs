// A design study as data: one JSON file holds everything that decides the
// result, so a study is reproducible from its file and every output is keyed
// by the hash of its normalized content (design/studies/*.json).
//
// {
//   "name": "plate-e5",                      kebab-case; output dir <name>-<hash>
//   "notes": "...",                          free text (not hashed)
//   "design": {
//     "fixed":    { "e": 5 },                operator parameters held constant
//     "free":     { "r": { "lo": 90, "hi": 160, "step": 2.5 } },
//     "boundary": { "beta": { "lo": 4, "hi": 29, "step": 0.1 } }
//   },
//   "task":     { "half": [25,25,25,15,15,20], "clear": 1.5 },
//   "fidelity": { "screen":  { "dirs": 20, "seed": 11, "refine": 3 },
//                 "certify": { "dirs": 200, "seed": 11, "refine": 6 } },
//   "objective": { "baseline": { "r": 120, "beta": 9, "e": 5 } },   or "built"
//   "decision":  { "tie": 0.02 },
//   "search":    { "strategy": "fibonacci" },
//   "run":       { "workers": 9 }            execution only (not hashed)
// }
//
// Variables live on lattices lo + k·step. The boundary variable is set, per
// point of the free variables, to its smallest lattice value with no
// plate-caused stop on any ray (validity is taken as monotone in it: invalid
// below, valid above). The decision: highest Q = J·(s_min / s_min,base)² over
// those boundary designs at the certify fidelity; a design within `tie`
// (relative) of the best Q ties, and a tie goes to the higher J = min(Kt, Kr)
// (both stiffness ratios against the baseline): stability first.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

// Operator parameters a study may set (design/method/ops.mjs applies them).
export const PARAMS = ['r', 'beta', 'e'];
const LEVELS = ['screen', 'certify'];
const STRATEGIES = ['fibonacci', 'grid'];

const isObj = (x) => x !== null && typeof x === 'object' && !Array.isArray(x);
const fail = (msg) => { throw new Error(`study spec: ${msg}`); };
const num = (x, what, ok = () => true) => {
  if (typeof x !== 'number' || !Number.isFinite(x) || !ok(x)) fail(`${what}: ${JSON.stringify(x)}`);
  return x;
};
const only = (o, keys, what) => {
  if (!isObj(o)) fail(`${what}: want an object`);
  const extra = Object.keys(o).filter((k) => !keys.includes(k));
  if (extra.length) fail(`${what}: unknown key(s) ${extra.join(', ')}`);
  return o;
};

// The values of a lattice, rounded to 1e-6 so a step of 0.1 lands on 8.9.
export function lattice({ lo, hi, step }) {
  const n = Math.floor((hi - lo) / step + 1e-9);
  return Array.from({ length: n + 1 }, (_, k) => +(lo + k * step).toFixed(6));
}

function variable(v, name, what) {
  only(v, ['lo', 'hi', 'step'], `${what}.${name}`);
  num(v.lo, `${what}.${name}.lo`);
  num(v.hi, `${what}.${name}.hi`, (x) => x >= v.lo);
  num(v.step, `${what}.${name}.step`, (x) => x > 0);
  return { lo: v.lo, hi: v.hi, step: v.step };
}

function params(o, what, check) {
  const out = {};
  for (const [k, v] of Object.entries(o ?? {})) {
    if (!PARAMS.includes(k)) fail(`${what}: unknown parameter ${k} (known: ${PARAMS.join(', ')})`);
    out[k] = check(v, k);
  }
  return out;
}

function design(d, built) {
  only(d, ['fixed', 'free', 'boundary'], 'design');
  const fixed = params(d.fixed, 'design.fixed', (v, k) => num(v, `design.fixed.${k}`));
  const free = params(d.free, 'design.free', (v, k) => variable(v, k, 'design.free'));
  const boundary = params(d.boundary, 'design.boundary', (v, k) => variable(v, k, 'design.boundary'));
  const names = [...Object.keys(fixed), ...Object.keys(free), ...Object.keys(boundary)];
  if (new Set(names).size !== names.length) fail('a parameter is listed twice');
  if (Object.keys(boundary).length !== 1) fail('design.boundary: want exactly one variable');
  if (!Object.keys(free).length) fail('design.free: want at least one variable');
  const missing = Object.keys(built).filter((k) => !names.includes(k));
  return { fixed: { ...Object.fromEntries(missing.map((k) => [k, built[k]])), ...fixed }, free, boundary };
}

function fidelity(f) {
  only(f, LEVELS, 'fidelity');
  return Object.fromEntries(LEVELS.map((L) => {
    const x = only(f[L] ?? fail(`fidelity.${L}: missing`), ['dirs', 'seed', 'refine'], `fidelity.${L}`);
    return [L, { dirs: num(x.dirs, `fidelity.${L}.dirs`, Number.isInteger), seed: num(x.seed, `fidelity.${L}.seed`, Number.isInteger),
      refine: num(x.refine, `fidelity.${L}.refine`, (v) => Number.isInteger(v) && v >= 0) }];
  }));
}

// Normalized spec (defaults filled, unknown keys refused). `built` = the built
// twin's parameters, the default for anything the spec leaves out.
export function normalize(raw, built) {
  only(raw, ['name', 'notes', 'design', 'task', 'fidelity', 'objective', 'decision', 'search', 'run'], 'top level');
  if (typeof raw.name !== 'string' || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(raw.name)) fail(`name ${JSON.stringify(raw.name)}: kebab-case`);
  const task = only(raw.task ?? {}, ['half', 'clear'], 'task');
  const half = task.half ?? [25, 25, 25, 15, 15, 20];
  if (!Array.isArray(half) || half.length !== 6) fail('task.half: want 6 numbers');
  half.forEach((x, i) => num(x, `task.half[${i}]`, (v) => v > 0));
  const obj = only(raw.objective ?? {}, ['baseline'], 'objective');
  const baseline = obj.baseline ?? 'built';
  if (baseline !== 'built') params(only(baseline, PARAMS, 'objective.baseline'), 'objective.baseline', (v, k) => num(v, `objective.baseline.${k}`));
  const dec = only(raw.decision ?? {}, ['tie'], 'decision');
  const search = only(raw.search ?? {}, ['strategy'], 'search');
  const strategy = search.strategy ?? 'fibonacci';
  if (!STRATEGIES.includes(strategy)) fail(`search.strategy ${strategy}: want ${STRATEGIES.join(' or ')}`);
  const run = only(raw.run ?? {}, ['workers'], 'run');
  const des = design(raw.design, built);
  if (strategy === 'fibonacci' && Object.keys(des.free).length !== 1) fail('search.strategy fibonacci: one free variable');
  return {
    name: raw.name,
    notes: raw.notes ?? '',
    design: des,
    task: { half, clear: num(task.clear ?? 1.5, 'task.clear', (v) => v >= 0) },
    fidelity: fidelity(raw.fidelity ?? {}),
    objective: { baseline: baseline === 'built' ? 'built' : { ...built, ...baseline } },
    decision: { tie: num(dec.tie ?? 0.02, 'decision.tie', (v) => v >= 0 && v < 1) },
    search: { strategy },
    run: { workers: run.workers === undefined ? null : num(run.workers, 'run.workers', (v) => Number.isInteger(v) && v >= 1) },
  };
}

// Canonical JSON (sorted keys) of what decides the result: not notes or run.
export function canonical(spec) {
  const sort = (x) => (Array.isArray(x) ? x.map(sort) : isObj(x)
    ? Object.fromEntries(Object.keys(x).sort().map((k) => [k, sort(x[k])])) : x);
  const { notes, run, ...rest } = spec;
  return JSON.stringify(sort(rest));
}

export const specHash = (spec) => createHash('sha256').update(canonical(spec)).digest('hex').slice(0, 12);

export function loadSpec(file, built) {
  const spec = normalize(JSON.parse(readFileSync(file, 'utf8')), built);
  return { spec, hash: specHash(spec) };
}

// Key of a design (every parameter, 3 decimals: the old tools' resolution).
export const designKey = (d) => Object.keys(d).filter((k) => PARAMS.includes(k)).sort()
  .map((k) => { num(d[k], `design ${k}`); return `${k}=${d[k].toFixed(3)}`; }).join('/');
