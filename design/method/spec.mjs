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
//   "fidelity": { "screen":  { "dirs": 20, "seed": 11, "refine": 3, "method": "root", "verify": 0.25 },
//                 "certify": { "dirs": 200, "seed": 11, "refine": 6 } },
//     rays: 12 axes + dirs seeded random directions (evaluate.mjs directions;
//     seed 1..2^31-2);
//     method: walk (evaluate.mjs: 0.1 steps + refine bisections) or root
//     (design/method/rays.mjs: exact IK root, mesh checks every verify below
//     it); refine: a mesh stop is bisected to 0.1/2^refine
//   "objective": { "baseline": { "r": 120, "beta": 9, "e": 5 } },   or "built"
//   "decision":  { "tie": 0.02 },
//   "search":    { "strategy": "fibonacci" },   fibonacci | grid (one free
//                variable) or funnel (any: also "top", "margin", "calibrate";
//                needs fidelity.proxy: design/method/funnel.mjs)
//   "run":       { "workers": 9 }            execution only (not hashed)
// }
//
// Parameters: ops.mjs PARAMS; the built twin's value for any left out.
// Variables live on lattices lo + k·step. The boundary variable is set, per
// point of the free variables, to its smallest lattice value with no
// plate-caused stop on any ray (validity is taken as monotone in it: invalid
// below, valid above). The decision: highest Q = J·(s_min / s_min,base)² over
// those boundary designs at the certify fidelity; a design within `tie`
// (relative) of the best Q ties, and a tie goes to the higher J = min(Kt, Kr)
// (both stiffness ratios against the baseline): stability first.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { keyValue, PARAMS } from './ops.mjs';

export { PARAMS };
const LEVELS = ['screen', 'certify'];
const STRATEGIES = ['fibonacci', 'grid', 'funnel'];
const CALIBRATE = ['axes', 'start'];
const METHODS = ['root', 'walk'];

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

function level(x, L) {
  only(x, ['dirs', 'seed', 'refine', 'method', 'verify'], `fidelity.${L}`);
  const method = x.method ?? 'root';
  if (!METHODS.includes(method)) fail(`fidelity.${L}.method ${method}: want ${METHODS.join(' or ')}`);
  if (method === 'walk' && x.verify !== undefined) fail(`fidelity.${L}.verify: only for method root`);
  return { dirs: num(x.dirs, `fidelity.${L}.dirs`, (v) => Number.isInteger(v) && v >= 0), seed: num(x.seed, `fidelity.${L}.seed`, (v) => Number.isInteger(v) && v >= 1 && v < 2147483647),
    refine: num(x.refine, `fidelity.${L}.refine`, (v) => Number.isInteger(v) && v >= 0), method,
    ...(method === 'root' ? { verify: num(x.verify ?? 0.25, `fidelity.${L}.verify`, (v) => v > 0 && v <= 1.5) } : {}) };
}

// screen and certify always; proxy (the funnel's search level) when given.
function fidelity(f, strategy) {
  only(f, [...LEVELS, 'proxy'], 'fidelity');
  const out = Object.fromEntries(LEVELS.map((L) => [L, level(f[L] ?? fail(`fidelity.${L}: missing`), L)]));
  if (f.proxy) out.proxy = level(f.proxy, 'proxy');
  // the certificate bounds a screened design's certify Q through its screen
  // rays (certify.mjs): the certify rays must contain them, sampled the same
  // way, and bisect at least as finely (continuing the screen's halvings)
  const [S, C] = [out.screen, out.certify];
  if (S.seed !== C.seed || S.method !== C.method || S.verify !== C.verify || C.dirs < S.dirs || C.refine < S.refine) {
    fail('fidelity.certify: want the screen\'s seed, method and verify, and at least its dirs and refine');
  }
  if (strategy === 'funnel' && !out.proxy) fail('search.strategy funnel: needs fidelity.proxy');
  return out;
}

function searchOf(x, nFree) {
  const strategy = x.strategy ?? 'fibonacci';
  if (!STRATEGIES.includes(strategy)) fail(`search.strategy ${strategy}: want ${STRATEGIES.join(', ')}`);
  if (strategy !== 'funnel') {
    only(x, ['strategy'], `search (${strategy})`);
    if (nFree !== 1) fail(`search.strategy ${strategy}: exactly one free variable (more: funnel)`);
    return { strategy };
  }
  only(x, ['strategy', 'top', 'margin', 'calibrate'], 'search');
  const calibrate = x.calibrate ?? 'axes';
  if (!CALIBRATE.includes(calibrate)) fail(`search.calibrate ${calibrate}: want ${CALIBRATE.join(' or ')}`);
  return { strategy, top: num(x.top ?? 8, 'search.top', (v) => Number.isInteger(v) && v >= 1),
    margin: num(x.margin ?? 0.05, 'search.margin', (v) => v >= 0 && v < 1), calibrate };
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
  const run = only(raw.run ?? {}, ['workers'], 'run');
  const des = design(raw.design, built), search = searchOf(raw.search ?? {}, Object.keys(des.free).length);
  return {
    name: raw.name,
    notes: raw.notes ?? '',
    design: des,
    task: { half, clear: num(task.clear ?? 1.5, 'task.clear', (v) => v >= 0) },
    fidelity: fidelity(raw.fidelity ?? {}, search.strategy),
    objective: { baseline: baseline === 'built' ? 'built' : { ...built, ...baseline } },
    decision: { tie: num(dec.tie ?? 0.02, 'decision.tie', (v) => v >= 0 && v < 1) },
    search,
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

// Key of a design (every parameter, 6 decimals: the lattice resolution; ops.mjs keyValue).
export const designKey = (d) => Object.keys(d).filter((k) => PARAMS.includes(k)).sort()
  .map((k) => { num(d[k], `design ${k}`); return `${k}=${keyValue(d[k])}`; }).join('/');
