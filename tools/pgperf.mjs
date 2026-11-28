// Playground performance harness: drives a fresh headless Chrome (own profile, real GPU through ANGLE/Metal,
// no occlusion throttling: the built-in browser pane of a hidden desktop app runs rAF at 1 Hz) over CDP,
// loads the page with tools/pgperf.js injected before its first script, brings the machine up in a mode,
// then measures it. Light by design (one tab, seconds): oscar is a laptop in use. Usage:
//   node tools/pgperf.mjs [http://<felix>:8730/control.html (default: the sim service in deploy/endpoints.json)] [--size 1024x768] [--dpr 2] [--seconds 6]
//     [--mode script|balance|catch|…|none (script: Run 'sway' in a loop, the default for a steady load)] [--warm 6] [--shot docs/process/NN-x.jpg] [--query 'quality=low']
// Prints one JSON report: tools/pgperf.js's page numbers plus the browser's processes (CPU % of one core, over
// the window, from `ps` cputime deltas: renderer, GPU process, browser), the GPU's utilisation (ioreg, whole
// machine: read against `gpuIdle`, sampled before the page loaded) and the WebGL renderer string.
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const arg = (k, d) => { const i = process.argv.indexOf(`--${k}`); return i < 0 ? d : process.argv[i + 1]; };
const endpoints = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'deploy', 'endpoints.json'), 'utf8'));
const sim = endpoints.services.sim;
const url = process.argv.find((a, i) => i > 1 && /^https?:/.test(a)) ?? `http://${endpoints.hosts[sim.host].ip}:${sim.port}${sim.page}`;
const [W, H] = arg('size', '1024x768').split('x').map(Number);
const DPR = +arg('dpr', 2), SECONDS = +arg('seconds', 6), WARM = +arg('warm', 6), MODE = arg('mode', 'script');
const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const probe = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'pgperf.js'), 'utf8');

const gpu = () => { // whole-machine GPU utilisation (Apple GPUs, ioreg): device, tiler (vertices), renderer (fragments); %
  try {
    const t = execFileSync('ioreg', ['-r', '-d', '1', '-w0', '-c', 'AGXAccelerator'], { encoding: 'utf8' }), n = (k) => +new RegExp(`"${k}"=(\\d+)`).exec(t)?.[1];
    return { dev: n('Device Utilization %'), tiler: n('Tiler Utilization %'), rend: n('Renderer Utilization %') };
  } catch { return { dev: NaN, tiler: NaN, rend: NaN }; }
};
const meanOf = (xs, k) => { const v = xs.map((x) => x[k]).filter((x) => !Number.isNaN(x)); return v.length ? +(v.reduce((a, b) => a + b, 0) / v.length).toFixed(0) : null; };
const secs = (t) => t.split(':').reduce((a, x) => a * 60 + parseFloat(x), 0); // ps cputime [H:]MM:SS.cc
function procs(root) { // cumulative CPU seconds and RSS (MB) of the chrome tree by role
  const rows = execFileSync('ps', ['-axo', 'pid=,ppid=,rss=,cputime=,args='], { encoding: 'utf8' }).split('\n').map((l) => l.trim().split(/\s+/)).filter((r) => r.length > 4);
  const kids = new Set([root]);
  for (let grew = true; grew;) { grew = false; for (const r of rows) if (kids.has(+r[1]) && !kids.has(+r[0])) { kids.add(+r[0]); grew = true; } }
  const out = {};
  for (const r of rows) {
    if (!kids.has(+r[0])) continue;
    const cmd = r.slice(4).join(' '), role = /--type=renderer/.test(cmd) ? 'renderer' : /--type=gpu-process/.test(cmd) ? 'gpu' : /--type=/.test(cmd) ? 'other' : 'browser';
    const o = (out[role] ??= { cpu: 0, rssMB: 0 });
    o.cpu += secs(r[3]); o.rssMB += +r[2] / 1024;
  }
  return out;
}

function selfTime({ nodes, samples, timeDeltas }) { // top self-time functions: ms per second of the window... of the whole profile, and share of non-idle
  const byId = new Map(nodes.map((n) => [n.id, n])), ms = new Map();
  samples.forEach((id, i) => ms.set(id, (ms.get(id) ?? 0) + (timeDeltas[i] ?? 0) / 1000));
  const by = {};
  for (const [id, t] of ms) {
    const { functionName: fn, url, lineNumber: ln } = byId.get(id).callFrame;
    const key = fn === '(idle)' || fn === '(program)' || fn === '(garbage collector)' || fn === '(root)' ? fn : `${fn || '(anon)'} ${url.split('/').slice(-2).join('/')}:${ln + 1}`;
    by[key] = (by[key] ?? 0) + t;
  }
  const total = Object.values(by).reduce((a, b) => a + b, 0), idle = by['(idle)'] ?? 0;
  return { totalMs: Math.round(total), idleMs: Math.round(idle), top: Object.entries(by).filter(([k]) => k !== '(idle)').sort((a, b) => b[1] - a[1]).slice(0, 25).map(([k, v]) => `${v.toFixed(0).padStart(5)} ms  ${k}`) };
}

const dir = mkdtempSync(join(tmpdir(), 'pgperf-'));
const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${dir}`, '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', '--disable-background-networking', `--window-size=${W},${H}`, 'about:blank'], { stdio: 'ignore' });
const cleanup = () => { try { chrome.kill('SIGKILL'); } catch { /* gone */ } rmSync(dir, { recursive: true, force: true }); };
process.on('exit', cleanup);
for (const sig of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(sig, () => process.exit(130)); // a killed harness takes its Chrome with it
try {
  let port = 0;
  for (let i = 0; i < 100 && !port; i++) { await sleep(100); try { port = +readFileSync(join(dir, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch { /* not yet */ } }
  if (!port) throw new Error('chrome did not open a debugging port');
  const tab = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0;
  const waits = new Map(), listeners = new Map();
  ws.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.id && waits.has(m.id)) { const [ok, bad] = waits.get(m.id); waits.delete(m.id); m.error ? bad(new Error(`${m.error.message}`)) : ok(m.result); }
    else if (m.method) listeners.get(m.method)?.forEach((f) => f(m.params));
  };
  const cdp = (method, params = {}) => new Promise((ok, bad) => { const i = ++id; waits.set(i, [ok, bad]); ws.send(JSON.stringify({ id: i, method, params })); });
  const evaluate = async (expression, awaitPromise = true) => {
    const r = await cdp('Runtime.evaluate', { expression, awaitPromise, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  };
  const until = async (expr, what, ms = 60000) => { const t = Date.now(); while (Date.now() - t < ms) { if (await evaluate(expr, false)) return; await sleep(250); } throw new Error(`timeout: ${what}`); };

  listeners.set('Runtime.exceptionThrown', [(p) => console.error('page exception:', p.exceptionDetails.exception?.description ?? p.exceptionDetails.text)]);
  await cdp('Runtime.enable');
  await cdp('Page.enable');
  await cdp('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: DPR, mobile: false });
  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: probe });
  const idle = [];
  for (let i = 0; i < 4; i++) { idle.push(gpu()); await sleep(250); }
  const q = arg('query', '');
  await cdp('Page.navigate', { url: q ? `${url}${url.includes('?') ? '&' : '?'}${q}` : url });
  await until(`!!document.querySelector('.desk') && !document.getElementById('loading')`, 'the page up');
  if (MODE !== 'none') { // power on, then the mode (buttons by their words)
    const click = (word) => evaluate(`(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === ${JSON.stringify(word)} && !x.disabled); if (b) b.click(); return !!b; })()`, false);
    await until(`document.querySelector('.pword')?.textContent === 'on' || [...document.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Enable' && !b.disabled)`, 'power controls');
    if ((await evaluate(`document.querySelector('.pword')?.textContent`, false)) !== 'on') { await click('Enable'); await until(`document.querySelector('.pword')?.textContent === 'on'`, 'power on', 90000); }
    const label = MODE[0].toUpperCase() + MODE.slice(1);
    await until(`[...document.querySelectorAll('.mode button')].some((b) => b.textContent.trim() === ${JSON.stringify(label)} && !b.disabled)`, `${label} pill`);
    await click(label);
    if (MODE === 'script') { // a looping script keeps the platform moving: the same load every run
      await sleep(500);
      await evaluate(`(() => { const c = [...document.querySelectorAll('label')].find((l) => l.textContent.trim() === 'loop')?.querySelector('input'); if (c && !c.checked) c.click(); })()`, false);
      await click('Run');
    }
  }
  await sleep(WARM * 1000); // shaders, the ball's first frames, caches
  const chrome0 = procs(chrome.pid), t0 = Date.now(), g = [];
  const timer = setInterval(() => { g.push(gpu()); }, 400);
  const skip = arg('skip', ''); // experiment: draw calls into a viewport WxH (a regexp on fboN:WxH, comma-separated) are not issued, to attribute GPU cost to a pass
  if (skip) await evaluate(`window.__pgskip = (gl) => { const v = gl.__pgv ?? [], k = 'fbo' + (gl.__pgfb ?? 0) + ':' + v[2] + 'x' + v[3]; return ${JSON.stringify(skip.split(','))}.some((p) => new RegExp(p).test(k)); }`, false);
  const profiling = process.argv.includes('--profile'); // main-thread self time by function (CDP Profiler, 0.5 ms sampling)
  if (profiling) { await cdp('Profiler.enable'); await cdp('Profiler.setSamplingInterval', { interval: 500 }); await cdp('Profiler.start'); }
  const report = await evaluate(`pgperf({ seconds: ${SECONDS}, warm: 0 })`);
  clearInterval(timer);
  if (profiling) report.profile = selfTime((await cdp('Profiler.stop')).profile);
  const wall = (Date.now() - t0) / 1000, chrome1 = procs(chrome.pid);
  report.process = Object.fromEntries(Object.keys(chrome1).map((k) => [k, { cpuPct: +(((chrome1[k].cpu - (chrome0[k]?.cpu ?? 0)) / wall) * 100).toFixed(0), rssMB: Math.round(chrome1[k].rssMB) }]));
  report.gpu = { utilPct: meanOf(g, 'dev'), tilerPct: meanOf(g, 'tiler'), rendererPct: meanOf(g, 'rend'), idlePct: meanOf(idle, 'dev'), idleTilerPct: meanOf(idle, 'tiler'), idleRendererPct: meanOf(idle, 'rend'), samples: g.length };
  report.glRenderer = await evaluate(`(() => { const gl = document.createElement('canvas').getContext('webgl2'); const e = gl.getExtension('WEBGL_debug_renderer_info'); return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : 'n/a'; })()`, false);
  report.run = { url, size: [W, H], dpr: DPR, mode: MODE, chrome: execFileSync(CHROME, ['--version'], { encoding: 'utf8' }).trim() };
  const shot = arg('shot', '');
  if (shot) writeFileSync(shot, Buffer.from((await cdp('Page.captureScreenshot', { format: 'jpeg', quality: 80 })).data, 'base64'));
  console.log(JSON.stringify(report, null, 1));
  ws.close();
} finally { cleanup(); }
