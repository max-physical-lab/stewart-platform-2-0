// A study, not part of any page: the ghost's drag → answer latency if it
// asked the host for every slider pose (host/rules/place.py over the network),
// paced as a drag would be (tools/pace.js: ≤ 30 Hz, the latest wins,
// each from the last answer). Node, against a host that serves the pages
// (npm run serve; another computer over the network):
//   HOST=http://<host running npm run serve>:<dev port> node tools/ghostlat.mjs 20   # seconds
// or `const { run } = await import('./tools/ghostlat.mjs'); await run({ seconds: 20 })`.
// A slider swept at `hz` input events a second (axis `axis`, ±amp about
// `home`, default pose 0, one sine per `period` s) -> {inputs, answers, lag:
// {p50, p90, max} ms from the input to its answer (pace.js: from the latest
// input it answers, a lower bound; drawing adds the next animation frame),
// rtt: one question at a time, the same stats}.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { makePacer } from './pace.js';

// The dev hub's port: the one table (deploy/endpoints.json), not a copy of it.
const devPort = JSON.parse(readFileSync(new URL('../deploy/endpoints.json', import.meta.url), 'utf8')).services.dev.port;
const HOST = process.env.HOST ?? `http://127.0.0.1:${devPort}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// The page's question (web/shared/inspect.js ask, with the host's URL): GET with no body, else POST of JSON.
async function ask(what, body) {
  const r = await fetch(`${HOST}/api/${what}`, body === undefined ? {}
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const out = await r.json();
  if (!r.ok) throw new Error(out.error ?? `HTTP ${r.status}`);
  return out;
}

function stats(xs) {
  if (!xs.length) return { n: 0 };
  const s = [...xs].sort((a, b) => a - b), at = (q) => s[Math.min(s.length - 1, Math.floor(q * s.length))];
  return { n: s.length, p50: +at(0.5).toFixed(1), p90: +at(0.9).toFixed(1), max: +s[s.length - 1].toFixed(1) };
}

export async function run({ seconds = 20, hz = 60, axis = 1, amp = 20, period = 2, home = null } = {}) {
  const base = home ?? [0, 0, 0, 0, 0, 0];
  await ask('place', { pose: base }); // unmeasured: a fresh server builds its Platform (~0.5 s) on the first
  const lags = [];
  let last = null;
  const pacer = makePacer((pose) => ask('place', last ? { pose, from: last } : { pose }),
    (a, pose, lag) => { if (a.ok) last = { pose, joints: a.joints }; lags.push(lag); });
  const t0 = performance.now();
  let k = 0;
  while (performance.now() - t0 < seconds * 1000) {
    const pose = [...base];
    pose[axis] += amp * Math.sin((2 * Math.PI * k) / hz / period);
    pacer.want(pose);
    k++;
    await sleep(Math.max(0, t0 + (k * 1000) / hz - performance.now()));
  }
  while (pacer.busy()) await sleep(10);
  const rtt = [];
  for (let i = 0; i < 100; i++) {
    const t = performance.now();
    await ask('place', { pose: base });
    rtt.push(performance.now() - t);
  }
  return { inputs: k, answers: lags.length, lag: stats(lags), rtt: stats(rtt) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  console.log(JSON.stringify(await run({ seconds: +(process.argv[2] ?? 20) }), null, 2));
}
