// The control page's startup bar (web/control.html runs it first, ahead of the
// page's own code, so it draws while that code downloads): startup.js's
// stages in #loading as one bar and one line — what is loading, why it waits, a failure
// in red, a stall in amber. Each stage's detail and time go to the console. Page code:
// the files the browser has fetched so far, counted and summed (resource
// timing; no total: the module graph is not known ahead). Drawn once per
// animation frame, and every policy.loader.poll (a stall's clock runs while nothing
// arrives); finish() logs each stage's time and takes the bar away.
import { setVar } from 'hwc/control/style.js';
import { policy } from 'hwc/control/policy.js';
import { num } from 'hwc/ui/format.js'; // the kit's plumbing only (never ui.js): this file draws before the page's own code loads
import { makeStartup, mb } from './startup.js';

export const startup = makeStartup();
const root = document.getElementById('loading');
const fill = /** @type {HTMLElement} */ (root.querySelector('.ld-bar i')), line = root.querySelector('.ld-now');
const frame = { queued: false };

function pageCode() { // the page and every file fetched so far: what the page's code took
  const got = /** @type {PerformanceResourceTiming[]} */ (performance.getEntriesByType('resource'));
  const bytes = got.reduce((a, e) => a + (e.decodedBodySize || 0), 0)
    + (/** @type {PerformanceNavigationTiming[]} */ (performance.getEntriesByType('navigation'))[0]?.decodedBodySize ?? 0);
  return `${got.length + 1} files · ${mb(bytes)} MB`;
}
const seen = new PerformanceObserver(() => {
  startup.note('code', pageCode());
  draw();
});
startup.begin('code', pageCode(), 0); // since the page was asked for
seen.observe({ entryTypes: ['resource'] });

export function draw() {
  if (!frame.queued) {
    frame.queued = true;
    requestAnimationFrame(render);
  }
}
const poll = policy.every(render, policy.loader.poll);

function render() {
  frame.queued = false;
  const v = startup.view();
  setVar(fill, '--ld-w', `${num(100 * v.total, 1)}%`);
  root.setAttribute('aria-valuenow', String(Math.round(100 * v.total)));
  root.dataset.state = v.error ? 'failed' : v.stalled ? 'stalled' : 'loading';
  const c = v.current;
  // the failure words go to the loader's own line: web/control.html marks it role="status" (polite), so a failure is said politely, never assertive
  line.textContent = v.error ? 'Couldn\'t load the page'
    : c ? c.why ?? `${c.label}${v.stalled ? ', slower than usual' : ''}` : '';
  if (v.error)
    policy.clear(poll); // it stays: the page went no further
}

// the page's own code has run: its files are all in
export function codeLoaded() {
  seen.disconnect();
  startup.end('code', pageCode());
  draw();
}

export function fail(id, message) {
  startup.fail(id, message);
  render();
}

export function finish() {
  policy.clear(poll);
  seen.disconnect();
  const v = startup.view();
  console.info(`startup (ms): ${JSON.stringify(Object.fromEntries(v.stages.map((s) => [s.id, Math.round(s.ms ?? 0)])))}`);
  console.info(`startup: ${v.stages.filter((s) => s.detail).map((s) => `${s.id} ${s.detail}`).join(', ')}`);
  root.remove();
}
