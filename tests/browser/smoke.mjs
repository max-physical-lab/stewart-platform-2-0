// The real-browser smoke (npm run test:smoke; run on felix via tools/run.sh, never in the default push gate).
// Starts the SIM host (the emulator, `python -m host.server`) on a local port, loads /control.html in the system Chrome through
// playwright-core (no browser download: channel 'chrome'), and asserts: the hello arrives (the live-session banner clears); every
// desk window of the registry (DESK_IDS) is on the page, and shown or hidden for a reason the page's Components menu states (deskcheck.mjs,
// unit-pinned by deskcheck.test.mjs); one Run press gives its first visible change within one animation
// frame of the press (the page's own rAF clock). The planning-percent timeline of that Run is recorded.
// Exit codes: 0 = pass, or SKIP with a printed reason when no Chrome exists (no browser here: nothing to test); 1 = the page or the host
// failed (a real failure, never a skip); 2 = the host could not start (stale assets, port in use): see its own log.
// Env: SMOKE_PORT (default 8799), SMOKE_RECORD=<dir> writes the measurement JSON and a screenshot there (felix: docs/process).
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { defaultOf, layoutOf, WINDOW_IDS } from '../../web/control/window/registry.js';
import { classifyDesk, summarize } from './deskcheck.mjs';
import { powerStepInPage } from './powerstep.mjs';
const DESK_IDS = WINDOW_IDS.filter((id) => layoutOf(id)); // the desk's windows (a registry window with a layout)

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PORT = Number(process.env.SMOKE_PORT ?? 8799);
const BASE = `http://127.0.0.1:${PORT}`;
const RECORD = process.env.SMOKE_RECORD ?? null;

function skip(reason) { console.log(`SKIP test:smoke: ${reason}`); process.exit(0); }
function fail(code, msg) { console.error(`FAIL test:smoke: ${msg}`); process.exit(code); }

// 1. a Chrome to drive: the system install only (channel 'chrome'); none here is a skip, not a failure
let browser;
try { browser = await chromium.launch({ channel: 'chrome', headless: true }); }
catch (e) {
  const msg = String(e?.message ?? e).split('\n')[0];
  if (/Executable doesn't exist|Failed to launch|not found|channel/i.test(msg)) skip(`no system Chrome (${msg})`);
  fail(1, `Chrome failed to launch: ${msg}`);
}

// 2. the SIM host: the emulator, on the port the dev uses for it (tools/run.sh runs this same command on felix)
const host = spawn('uv', ['run', 'python', '-m', 'host.server', String(PORT), '127.0.0.1', '--machine', 'emu', '--powered'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
let hostErr = '';
host.stderr.on('data', (d) => { hostErr += d; });
let hostDied = false;
host.on('exit', () => { hostDied = true; });
const stop = async () => { host.kill('SIGTERM'); await browser.close(); };
const up = async () => {
  for (let i = 0; i < 240 && !hostDied; i += 1) {
    try { if ((await fetch(`${BASE}/control.html`)).ok) return true; } catch { /* not yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
};
if (!(await up())) { await stop(); console.error(hostErr.split('\n').slice(-6).join('\n')); process.exit(2); }

const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const pageErrors = [];
page.on('pageerror', (e) => pageErrors.push(String(e)));
try {
  await page.goto(`${BASE}/control.html`);
  // 3. hello: the live-session banner is gone and the desk is built
  await page.waitForFunction(() => !document.body.innerText.includes('the host went away') && document.querySelectorAll('section.win').length > 0, null, { timeout: 180000 });

  // 3b. the console's two live nodes (the lock line: polite; the say line: assertive) are in the accessibility tree from load: none hidden by
  // display, visibility or the hidden attribute (a collapsed line keeps its node; web/look/console.css)
  const liveNodes = await page.evaluate(() => ['status', 'alert'].map((role) => {
    const n = document.querySelector(`nav.console .status[role="${role}"]`);
    if (!n) return { role, present: false };
    const hiddenUp = !!n.closest('[hidden]');
    const cs = getComputedStyle(n);
    return { role, present: true, inTree: !hiddenUp && cs.display !== 'none' && cs.visibility !== 'hidden' };
  }));
  const absent = liveNodes.filter((n) => !n.present || !n.inTree).map((n) => n.role);
  if (absent.length) throw new Error(`console live node(s) not in the accessibility tree: ${absent.join(', ')}`);

  // 4. every desk window of the registry is on the page; shown, or hidden for a reason the page's own Components menu states (deskcheck.mjs)
  const windows = await page.evaluate((ids) => ids.map((id) => {
    const s = document.getElementById(`win-${id}`);
    return { id, title: s?.querySelector('.head .name')?.textContent ?? null, present: !!s, shown: !!s && !s.hidden && s.getBoundingClientRect().width > 0 };
  }), DESK_IDS);
  await page.locator('.lib-fab').click(); // the Components menu: its rows carry each hidden window's reason (library.js: waits / off / not offered)
  await page.waitForSelector('#lib-pop:not([hidden])', { timeout: 10000 });
  const rows = await page.evaluate(() => [...document.querySelectorAll('#lib-pop button.libitem')].map((b) => {
    const wait = b.querySelector('.wait')?.textContent ?? '';
    return { name: (b.textContent ?? '').replace(wait, '').trim(), pressed: b.getAttribute('aria-pressed') === 'true', na: b.classList.contains('na'), wait: wait.replace(/^waits:\s*/, ''), hidden: b.hidden };
  }));
  await page.locator('.lib-fab').click(); // the menu closed again (its disclosure: the Run button is under it while it is open)
  await page.waitForSelector('#lib-pop', { state: 'hidden', timeout: 10000 });
  const { table, problems } = classifyDesk(windows, rows, defaultOf());
  if (problems.length) throw new Error(`desk check: ${problems.join('; ')}`);
  const desk = summarize(table);

  // 5. one Run press: the first visible change, in frames of the page's own rAF clock
  await page.evaluate(() => {
    window.__frame = 0;
    const tick = () => { window.__frame += 1; requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    window.__first = null; window.__timeline = [];
    new MutationObserver(() => { if (window.__first == null && window.__press) window.__first = { frame: window.__frame - window.__press.frame, ms: performance.now() - window.__press.ms }; })
      .observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true });
  });
  // Run is the Script mode's control, and Script is locked while the power is off (the mode's title says so): enable the drives (the emulator,
  // which starts cold: `--booted` is not passed), then choose Script; Run shows after that (the desk check above is unchanged)
  let powerFrom = null; // 'enable' (a cold machine was enabled) | 'on' (already on): reported by the PASS line
  // The power step waits for the page's own readiness (the gate's enabled controls: powerstep.mjs), bounded: a host that never reaches the page
  // fails here with what the controls said, not with a click on a control that was not yet enabled
  const step = await page.waitForFunction(powerStepInPage, null, { timeout: 60000 }).catch(async (e) => {
    const why = await page.evaluate(() => {
      const en = document.querySelector('button[data-verb="power.enable"]'), sc = document.querySelector('[data-mode="script"]');
      return `Enable aria-disabled=${en?.getAttribute('aria-disabled')} "${en?.title ?? ''}", Script aria-disabled=${sc?.getAttribute('aria-disabled')}`;
    });
    throw new Error(`the page offered neither Enable nor Script within 60 s (${why}): the host's readiness did not reach the page (${String(e.message).split('\n')[0]})`);
  });
  powerFrom = await step.jsonValue();
  if (powerFrom === 'enable') {
    await page.locator('button[data-verb="power.enable"]').click({ timeout: 10000 });
    await page.waitForFunction(() => document.querySelector('[data-mode="script"]')?.getAttribute('aria-disabled') !== 'true', null, { timeout: 90000 }).catch(async () => {
      const why = await page.evaluate(() => {
        const of = (q) => { const e = document.querySelector(q); return e ? `aria-disabled=${e.getAttribute('aria-disabled')} "${e.title}"` : 'absent'; };
        const said = [...document.querySelectorAll('[role="status"], [role="alert"]')].map((e) => e.textContent.trim()).filter(Boolean).join(' | ');
        return `Script ${of('[data-mode="script"]')}, Enable ${of('button[data-verb="power.enable"]')}; the page says: ${said.slice(0, 600)}`;
      });
      throw new Error(`Script stayed locked 90 s after Enable (${why})`);
    });
  }
  await page.locator('[data-mode="script"]').click({ timeout: 10000 });
  const run = page.locator('button[data-widget="script.run"]');
  await run.waitFor({ state: 'visible', timeout: 30000 }).catch((e) => { throw new Error(`the Run button is not visible (desk: ${desk}): ${String(e.message).split('\n')[0]}`); });
  await page.evaluate(() => { window.__press = { frame: window.__frame, ms: performance.now() }; });
  await run.click();
  // the planning timeline: the Run button's label and any progress meter, once per frame for up to 12 s
  await page.evaluate(() => new Promise((resolve) => {
    const start = window.__frame, t0 = performance.now();
    const sample = () => {
      const btn = document.querySelector('button[data-widget="script.run"]');
      const meter = document.querySelector('progress');
      window.__timeline.push({ frame: window.__frame - window.__press.frame, ms: Math.round(performance.now() - window.__press.ms), label: btn?.textContent ?? null, progress: meter ? meter.value : null });
      if (performance.now() - t0 < 12000 && window.__frame - start < 100000) requestAnimationFrame(sample); else resolve();
    };
    requestAnimationFrame(sample);
  }));
  // 6. a second page on the same host, opened after this one entered Script mode, gets its first frame (#179: the page read a frame key
  // no frame carried, so every page after a Script mode failed its first frame): the loader is removed (the first frame is up) and no page error
  const ctx2 = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
  const page2 = await ctx2.newPage();
  const errors2 = [];
  page2.on('pageerror', (e) => errors2.push(String(e)));
  await page2.goto(`${BASE}/control.html`);
  await page2.waitForFunction(() => !document.getElementById('loading'), null, { timeout: 180000 }).catch(async (e) => {
    const failed = await page2.evaluate(() => document.getElementById('loading')?.innerText ?? '');
    throw new Error(`the second page's first frame never came up (${String(e.message).split('\n')[0]}): ${failed.replace(/\s+/g, ' ').slice(0, 200)}`);
  });
  await ctx2.close();
  if (errors2.length) throw new Error(`second page errors: ${errors2.slice(0, 3).join(' | ')}`);
  // 7. at 800x600 the top bar and the desk do not cover each other (#181, #182): Components, the switcher, the console and every shown
  // window (a collapsed one is its title alone) are clear of one another, 2 px of slack. The default desk has Pitcher and Disturb on it
  await page.setViewportSize({ width: 800, height: 600 });
  await page.waitForTimeout(1500); // the desk relayouts after a resize (desk.js later(): a task, then the frame)
  const rects = await page.evaluate(() => {
    const out = [];
    const add = (name, el) => {
      if (!el || el.hidden) return;
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) out.push({ name, x0: r.left, y0: r.top, x1: r.right, y1: r.bottom });
    };
    add('components', document.querySelector('.lib-fab'));
    add('switcher', document.querySelector('.hubs'));
    add('console', document.querySelector('nav.console'));
    for (const s of document.querySelectorAll('section.win')) if (s.dataset.size !== 'c') add(s.id, s);
    return out;
  });
  const cover = [];
  for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
    const a = rects[i], b = rects[j], slack = 2;
    if (a.x0 < b.x1 - slack && b.x0 < a.x1 - slack && a.y0 < b.y1 - slack && b.y0 < a.y1 - slack) cover.push(`${a.name} / ${b.name}`);
  }
  if (cover.length) throw new Error(`at 800x600 the top bar or the desk covers itself: ${cover.join('; ')}`);
  // the switch's labels and states are one line each, and the Pitcher's controls are inside its window (#225): the layout does not wrap or clip
  const fit = await page.evaluate(() => {
    const lines = (el) => { const r = document.createRange(); r.selectNodeContents(el); return new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size; };
    const wrapped = [...document.querySelectorAll('nav.hubs .hub')].flatMap((a) => [['label', a.querySelector('b')], ['state', a.querySelector('.hstate')]]
      .filter(([, el]) => el && lines(el) > 1).map(([what]) => `${a.dataset.hub} ${what}`));
    // the pick row's controls neither overlap one another nor run past the window's edge (a select's text is clipped under a control on it)
    const pit = document.getElementById('win-pitcher');
    const name = (c) => (c.textContent || c.title || c.tagName).trim().slice(0, 24);
    const ctl = pit && !pit.hidden ? [...pit.querySelectorAll('.cells.pick select, .cells.pick button')] : [];
    const edge = pit ? pit.getBoundingClientRect().right : 0;
    const outside = ctl.filter((c) => c.getBoundingClientRect().right > edge + 1).map(name);
    const overlap = [];
    for (let i = 0; i < ctl.length; i++) for (let j = i + 1; j < ctl.length; j++) {
      const a = ctl[i].getBoundingClientRect(), b = ctl[j].getBoundingClientRect();
      if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) overlap.push(`${name(ctl[i])} / ${name(ctl[j])}`);
    }
    return { wrapped, outside, overlap };
  });
  if (fit.wrapped.length) throw new Error(`at 800x600 the switch wraps: ${fit.wrapped.join(', ')}`);
  if (fit.outside.length) throw new Error(`at 800x600 the Pitcher's row runs past its window: ${fit.outside.join(', ')}`);
  if (fit.overlap.length) throw new Error(`at 800x600 the Pitcher's pick row overlaps itself: ${fit.overlap.join('; ')}`);
  await page.setViewportSize({ width: 1600, height: 1000 });
  const { first, timeline } = await page.evaluate(() => ({ first: window.__first, timeline: window.__timeline }));
  if (!first) throw new Error('no visible change after the Run press');
  if (first.frame > 1) throw new Error(`first visible feedback ${first.frame} frames after the press (limit 1)`);
  console.log(`PASS test:smoke: power ${powerFrom === 'enable' ? 'enabled from cold' : 'already on'}; Run -> first visible feedback at frame +${first.frame} (${first.ms.toFixed(0)} ms); ${DESK_IDS.length} desk windows: ${desk}; ${pageErrors.length} page errors`);
  if (RECORD) {
    mkdirSync(RECORD, { recursive: true });
    writeFileSync(join(RECORD, 'desk.json'), JSON.stringify({ table, rows }, null, 2));
    writeFileSync(join(RECORD, 'run-feedback.json'), JSON.stringify({ first, timeline, pageErrors }, null, 2));
    await page.screenshot({ path: join(RECORD, 'run-feedback.jpg'), type: 'jpeg', quality: 80 });
  }
  if (pageErrors.length) throw new Error(`page errors: ${pageErrors.slice(0, 3).join(' | ')}`);
  await stop();
  process.exit(0);
} catch (e) {
  await stop().catch(() => {});
  const tail = hostErr.split("\n").filter(Boolean).slice(-2).join(" | ");
  fail(1, `${e?.message ?? e}${tail ? `; host: ${tail.slice(0, 300)}` : ""}`);
}
