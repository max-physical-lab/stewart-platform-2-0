// Visual shots of the Playground (web/control.html) for the process record (docs/process). Not a test: it writes JPEGs and a
// manifest, and checks that the page reaches a ready Script mode (hello, power enable, Script, Run visible) with no page errors.
// ONE page for the whole run: a second page loaded after another page has entered Script mode on the same host fails its first
// frame (host.rules undefined, web/control/panels/instruments.js), so every shot re-themes and resizes the same page (no reload).
// Env: SHOTS_DIR (JPEG output dir), SHOTS_BASE (a running host, e.g. http://127.0.0.1:8720 or the SIM hub URL); unset: own emu host
// on SHOTS_PORT (default 8797).
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const OUT = process.env.SHOTS_DIR ?? join(ROOT, 'docs', 'process', 'shots-tmp');
const PORT = Number(process.env.SHOTS_PORT ?? 8797);
const BASE = process.env.SHOTS_BASE ?? `http://127.0.0.1:${PORT}`;
const OWN = !process.env.SHOTS_BASE;

function skip(reason) { console.log(`SKIP shots: ${reason}`); process.exit(0); }
function fail(code, msg) { console.error(`FAIL shots: ${msg}`); process.exit(code); }

let browser;
try { browser = await chromium.launch({ channel: 'chrome', headless: true }); }
catch (e) {
  const msg = String(e?.message ?? e).split('\n')[0];
  if (/Executable doesn't exist|Failed to launch|not found|channel/i.test(msg)) skip(`no system Chrome (${msg})`);
  fail(1, `Chrome failed to launch: ${msg}`);
}

let host = null, hostErr = '', hostDied = false;
if (OWN) {
  host = spawn('uv', ['run', 'python', '-m', 'host.server', String(PORT), '127.0.0.1', '--machine', 'emu'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
  host.stderr.on('data', (d) => { hostErr += d; });
  host.on('exit', () => { hostDied = true; });
}
const stop = async () => { if (host) host.kill('SIGTERM'); await browser.close(); };
const up = async () => {
  for (let i = 0; i < 240 && !hostDied; i += 1) {
    try { if ((await fetch(`${BASE}/control.html`)).ok) return true; } catch { /* not yet */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
};
if (!(await up())) { await stop(); console.error(hostErr.split('\n').slice(-6).join('\n')); process.exit(2); }

const pageErrors = [];
const manifest = [];
const errors = [];
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light', deviceScaleFactor: 1 });
const page = await ctx.newPage();
page.on('pageerror', (e) => pageErrors.push(String(e)));
mkdirSync(OUT, { recursive: true });

async function shot(name, viewport, scheme) {
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize(viewport);
  await page.waitForTimeout(1500); // the layout and the screenshot lag a frame or two (workflow notes)
  const phone = await page.evaluate(() => document.body.classList.contains('phone'));
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await page.screenshot({ path: join(OUT, `${name}.jpg`), type: 'jpeg', quality: 82 });
  manifest.push({ name, viewport: `${viewport.width}x${viewport.height}`, scheme, phone, bodyBg: bg, pageErrorsSoFar: pageErrors.length });
  console.log(`shot ${name}: ${viewport.width}x${viewport.height} ${scheme} phone=${phone} errors=${pageErrors.length}`);
}
// the Components menu: a window on the desk by its row's label (library.js: aria-pressed true = on the desk)
async function putOnDesk(label) {
  await page.locator('.lib-fab').click();
  await page.waitForSelector('#lib-pop:not([hidden])', { timeout: 10000 });
  const row = page.locator('#lib-pop button.libitem', { hasText: label }).first();
  if ((await row.getAttribute('aria-pressed')) !== 'true') await row.click();
  await page.locator('.lib-fab').click();
  await page.waitForSelector('#lib-pop', { state: 'hidden', timeout: 10000 });
  await page.waitForTimeout(800);
}

try {
  await page.goto(`${BASE}/control.html`);
  await page.waitForFunction(() => !document.body.innerText.includes('the host went away') && document.querySelectorAll('section.win').length > 0, null, { timeout: 180000 });
  await page.locator('button[data-verb="power.enable"]').click({ timeout: 10000 });
  await page.waitForFunction(() => document.querySelector('[data-mode="script"]')?.getAttribute('aria-disabled') !== 'true', null, { timeout: 90000 });
  await page.locator('[data-mode="script"]').click({ timeout: 10000 });
  await page.locator('button[data-widget="script.run"]').waitFor({ state: 'visible', timeout: 30000 });

  const D = { width: 1440, height: 900 }, S = { width: 800, height: 600 }, P = { width: 390, height: 844 };
  await shot('desk-1440-light', D, 'light');
  await shot('desk-1440-dark', D, 'dark');
  await shot('desk-800-light', S, 'light');
  await shot('desk-800-dark', S, 'dark');
  await putOnDesk('Pitcher');
  await putOnDesk('Disturb');
  await shot('pitcher-disturb-800-light', S, 'light');
  await shot('pitcher-disturb-800-dark', S, 'dark');
  await shot('phone-390-light', P, 'light');
  await shot('phone-390-dark', P, 'dark');
} catch (e) {
  errors.push(String(e?.message ?? e).split('\n')[0]);
}
if (pageErrors.length) errors.push(`page errors: ${pageErrors.slice(0, 3).join(' | ')}`);
writeFileSync(join(OUT, 'manifest.json'), JSON.stringify({ base: BASE, shots: manifest, errors }, null, 2));
await stop();
if (errors.length) fail(1, errors.join('; '));
console.log(`PASS shots: ${manifest.length} images in ${OUT}, page errors 0`);
process.exit(0);
