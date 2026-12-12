// The real-browser colour check (npm run test:theme; not in the lint gate, like test:smoke): every text the pages show reads at WCAG AA (4.5:1) on the
// surface behind it, in BOTH themes, in the states a user reaches: at rest, the Components menu open with every row (chosen and not), each control
// hovered and keyboard-focused, and a live switch between the themes (the system's colour scheme flipped under the open page, and the page's own
// data-theme pin). The measuring is contrastsweep.mjs (in the page); the token side is hw-console's own theme-contrast test and this repo's
// tests/theme_rules.test.mjs, which run without a browser.
// Env: THEMECHECK_BASE (a running host, e.g. http://127.0.0.1:8741); unset: an own emu host on THEMECHECK_PORT (default 8798). THEMECHECK_SHOTS=<dir>
// writes a JPEG per theme and page. Exit 0 = pass or SKIP (no system Chrome); 1 = a text under 4.5:1 or a page error; 2 = the host did not start.
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { sweep } from './contrastsweep.mjs';
import { powerStepInPage } from './powerstep.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PORT = Number(process.env.THEMECHECK_PORT ?? 8798);
const BASE = process.env.THEMECHECK_BASE ?? `http://127.0.0.1:${PORT}`;
const SHOTS = process.env.THEMECHECK_SHOTS ?? null;
const PAGES = ['/control.html', '/script.html', '/index.html', '/replay.html'];
const PRESSABLE = 'button, a[href], summary, [role="tab"], [role="switch"], select, input';

let browser;
try { browser = await chromium.launch({ channel: 'chrome', headless: true }); }
catch (e) {
  const msg = String(e?.message ?? e).split('\n')[0];
  if (/Executable doesn't exist|Failed to launch|not found|channel/i.test(msg)) { console.log(`SKIP test:theme: no system Chrome (${msg})`); process.exit(0); }
  console.error(`FAIL test:theme: Chrome failed to launch: ${msg}`); process.exit(1);
}
let host = null, hostDied = false, hostErr = '';
if (!process.env.THEMECHECK_BASE) {
  host = spawn('uv', ['run', 'python', '-m', 'host.server', String(PORT), '127.0.0.1', '--machine', 'emu', '--powered'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  host.stderr.on('data', (d) => { hostErr += d; });
  host.on('exit', () => { hostDied = true; });
}
const done = async (code) => { if (host) host.kill('SIGTERM'); await browser.close(); process.exit(code); };
for (let i = 0; ; i += 1) {
  if (hostDied || i > 240) { console.error(hostErr.split('\n').slice(-6).join('\n')); await done(2); }
  try { if ((await fetch(`${BASE}/control.html`)).ok) break; } catch { /* not yet */ }
  await new Promise((r) => setTimeout(r, 1000));
}

const problems = [];
const note = (where, r) => { for (const b of r.bad) problems.push(`${where}: ${b.ratio}:1 "${b.text}" ${b.fg} on ${b.bg}  [${b.path}]`); };
const theme = (page) => page.evaluate(() => `${matchMedia('(prefers-color-scheme: dark)').matches ? 'system dark' : 'system light'}${document.documentElement.dataset.theme ? ` pinned ${document.documentElement.dataset.theme}` : ''}`);
const shot = async (page, name) => { if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: join(SHOTS, `${name}.jpg`), type: 'jpeg', quality: 80 }); } };

// every pressable control: hovered, then focused by the keyboard route, judged on its own subtree plus the row it sits in
async function states(page, where) {
  const n = await page.locator(PRESSABLE).count();
  for (let i = 0; i < n; i += 1) {
    const c = page.locator(PRESSABLE).nth(i);
    if (!(await c.isVisible())) continue;
    await c.evaluate((el, k) => el.setAttribute('data-tc', String(k)), i);
    for (const how of ['hover', 'focus']) {
      if (how === 'hover') await c.hover({ timeout: 1000, force: true }).catch(() => {}); else await c.focus({ timeout: 1000 }).catch(() => {});
      await page.waitForTimeout(170); // the kit's 120 ms colour transition (components.css .opt) has run: the rested colour is judged
      note(`${where} ${how} #${i}`, await page.evaluate(sweep, { root: `[data-tc="${i}"]` }));
    }
    await c.evaluate((el) => el.removeAttribute('data-tc'));
  }
  await page.mouse.move(0, 0);
}

for (const scheme of ['light', 'dark']) {
  const ctx = await browser.newContext({ viewport: { width: 1500, height: 950 }, colorScheme: scheme });
  for (const path of PAGES) {
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(`${BASE}${path}`);
    if (path === '/control.html') {
      await page.waitForFunction(() => document.querySelectorAll('section.win').length > 0 && !document.body.innerText.includes('the host went away'), null, { timeout: 120000 });
      await page.waitForTimeout(1500);
      await page.locator('.lib-fab').click();
      await page.waitForSelector('#lib-pop:not([hidden]) .libitem');
      await page.waitForTimeout(400); // the fab's 120 ms fill transition has run
    } else await page.waitForTimeout(1500);
    const where = `${scheme} ${path}`;
    note(`${where} rest`, await page.evaluate(sweep, {}));
    await shot(page, `${scheme}-${path.slice(1, -5)}`);
    await states(page, where);
    // a live switch: the system flips under the open page, then the page's own pin takes it back; every flip is judged again
    const other = scheme === 'light' ? 'dark' : 'light';
    await page.emulateMedia({ colorScheme: other });
    await page.waitForTimeout(400); // transitions settled
    note(`${where} -> system ${other} (${await theme(page)})`, await page.evaluate(sweep, {}));
    await shot(page, `${scheme}-then-${other}-${path.slice(1, -5)}`);
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, scheme);
    await page.waitForTimeout(400);
    note(`${where} -> pinned ${scheme} (${await theme(page)})`, await page.evaluate(sweep, {}));
    if (path === '/control.html') { // the Script mode: the dark Script segment chosen, the Script card's Run (a cold machine is enabled first)
      await page.keyboard.press('Escape');
      const chosen = () => page.evaluate(() => document.querySelector('[data-mode="script"]')?.getAttribute('aria-pressed') === 'true'); // a host a run before left in Script
      if (!(await chosen())) {
        await page.waitForFunction(powerStepInPage, null, { timeout: 60000 });
        if (await page.evaluate(powerStepInPage) === 'enable') await page.locator('button[data-verb="power.enable"]').click();
        await page.waitForFunction(() => document.querySelector('[data-mode="script"]')?.getAttribute('aria-disabled') !== 'true', null, { timeout: 60000 });
        await page.locator('[data-mode="script"]').click();
      }
      await page.waitForTimeout(1500);
      note(`${where} script mode`, await page.evaluate(sweep, {}));
      await shot(page, `${scheme}-control-script`);
      await states(page, `${where} script mode`);
    }
    for (const e of errors) problems.push(`${where}: page error ${e}`);
    await page.close();
  }
  await ctx.close();
}
if (problems.length) { console.error(`FAIL test:theme: ${problems.length} problem(s)\n${[...new Set(problems)].join('\n')}`); await done(1); }
console.log('PASS test:theme: every text reads at 4.5:1 in light and dark, at rest, hovered, focused and across a live switch');
await done(0);
