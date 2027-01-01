// A comparison on the replay page: ?run=A&vs=B plays A and draws B's setpoint as a second ghost, at B's
// own time (linear in the time shown, clamped at both ends), with the two runs' statistics side by side. B is read from ./runs/ through
// the one HTTP wrapper (web/shared/fetch.js, loadVs's default reader; tests inject their own) and checked with hwc's runProblem like A;
// a B that is not playable is reported on the facts line and A plays on. A warning says when
// the two runs were not given the same command (their command roots differ: the same rule as legs/gap). The page keeps no copy of ?vs=: it reads the URL as it is.
import { getJson } from 'hwc/shared/fetch.js';

const NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

export function vsName(search) {
  const v = new URLSearchParams(search).get('vs');
  return v && NAME.test(v) ? v : null;
}

// the rows (one per sample of t) sampled at time x: linear between the two samples either side of x, clamped at both ends.
// Rows may be nested (6 × 6 joints): the result has the same shape.
export function sampleAt(x, ts, rows) {
  const n = ts.length;
  if (x <= ts[0])
    return rows[0];
  if (x >= ts[n - 1])
    return rows[n - 1];
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (ts[mid] <= x)
    lo = mid; else
    hi = mid;
  }
  const w = (x - ts[lo]) / (ts[hi] - ts[lo]);
  const mix = (a, b) => (Array.isArray(a) ? a.map((v, k) => mix(v, b[k])) : a + (b - a) * w);
  return mix(rows[lo], rows[hi]);
}

// B's statistics less A's (meta.stat of each, delay ms, rms, max deg); null for a run too slow to have a delay, with a failed stat, or with no stat
export function deltas(a, b) {
  const sa = a?.meta?.stat, sb = b?.meta?.stat;
  if (!sa || !sb || sa.slow || sb.slow || sa.error || sb.error)
    return null;
  return { delay_ms: sb.delay_ms - sa.delay_ms, rms: sb.rms - sa.rms, max: sb.max - sa.max };
}

// whether two runs were given the same command (the roots of their identities); null when one of them has no identity (a sim run)
export function sameCommand(a, b) {
  const ra = a?.meta?.identity?.cmd_root, rb = b?.meta?.identity?.cmd_root;
  return ra === undefined || rb === undefined ? null : ra === rb;
}

// the facts line's words about B: its differences from A, and a warning when the commands differ
export function compareWords(name, a, b) {
  const d = deltas(a, b);
  const same = sameCommand(a, b);
  const parts = [`vs ${name}`];
  if (d)
    parts.push(`Δdelay ${d.delay_ms >= 0 ? '+' : ''}${d.delay_ms.toFixed(2)} ms`, `Δrms ${d.rms >= 0 ? '+' : ''}${d.rms.toFixed(3)}°`,
    `Δmax ${d.max >= 0 ? '+' : ''}${d.max.toFixed(3)}°`);
  if (same === false)
    parts.push('not the same command');
  return parts.join(' · ');
}

// B as the page plays it: fetched, checked; {run} or {problem} (a reason, one sentence)
export async function loadVs(name, { fetchJson = getJson, base = './runs/', robot, runProblem, rerecord = null }) {
  let run;
  try {
    run = await fetchJson(`${base}${encodeURIComponent(name)}.json`);
  } catch (e) {
    return { problem: `could not read ${name}: ${e.message}` };
  }
  const problem = runProblem(run, robot, { rerecord });
  return problem ? { problem: `${name}: ${problem}` } : { run };
}
