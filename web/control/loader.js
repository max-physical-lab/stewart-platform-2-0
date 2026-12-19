// The control page's startup bar (web/control.html runs it first, ahead of the
// page's own code, so it draws while that code downloads): startup.js's
// stages in #loading — the total bar, the stage under way with its bytes or
// steps, each stage's time, a failure in red, a stall in amber. Page code:
// the files the browser has fetched so far, counted and summed (resource
// timing; no total: the module graph is not known ahead). Drawn once per
// animation frame, and every policy.loader.poll (a stall's clock runs while nothing
// arrives); finish() logs each stage's time and takes the bar away.
import { setVar } from './style.js';
import { policy } from './policy.js';
import { el } from 'hwc/ui/dom.js'; // the kit's plumbing only (dom.js, format.js; never ui.js): this file draws before the page's own code loads
import { num } from 'hwc/ui/format.js';
import { makeStartup, mb } from './startup.js';

export const startup = makeStartup();
const root = document.getElementById('loading');
const fill = /** @type {HTMLElement} */ (root.querySelector('.ld-bar i')), line = root.querySelector('.ld-now'), list = root.querySelector('.ld-stages');
// the stage rows, built once here at setup (the page's DOM is there: loader.js runs in the page before its own code)
const rows = new Map(startup.view().stages.map((s) => {
  const label = el('span', {}, s.label), detail = el('span', { class: 'ld-detail' }), time = el('span', { class: 'ld-time' });
  const li = el('li', {}, label, detail, time);
  list.append(li);
  return [s.id, { li, detail, time }];
}));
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
  line.textContent = v.error ? `${v.error.label} failed: ${v.error.message}`
    : v.stalled ? `${c.label}: no progress for ${Math.round(v.stalled / 1000)} s · ${c.detail}`
      : c ? `${c.label}${c.detail ? ` · ${c.detail}` : ''}` : '';
  for (const s of v.stages) {
    const r = rows.get(s.id);
    r.li.dataset.state = s.state;
    r.detail.textContent = s.detail;
    r.time.textContent = s.ms === null ? '' : `${num(s.ms / 1000, 2)} s`;
  }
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
  root.remove();
}
