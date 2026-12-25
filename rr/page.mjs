// The operator page itself (web/control.html) in a real browser while its hub is killed and started again: `node page.mjs BASE DIR`.
// It sets the target 10 mm up, presses Go, and writes down (DIR/page.json) every change of what the Move row and the lines of the page say,
// and every message type the page sends and gets. DIR/going appears once the page says it moves; it ends when DIR/stop exists.
import { existsSync, writeFileSync } from 'node:fs';
import { chromium } from 'playwright-core';

const [BASE, DIR] = process.argv.slice(2);
const t0 = Date.now(), at = () => (Date.now() - t0) / 1000;
const out = { shown: [], sent: [], got: [], errors: [] };
const save = () => writeFileSync(`${DIR}/page.json`, JSON.stringify(out, null, 1));
const nap = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = await chromium.launch(process.env.RR_CHROME ? { executablePath: process.env.RR_CHROME, headless: true, args: ['--no-sandbox', '--use-gl=swiftshader'] } : { channel: 'chrome', headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.on('pageerror', (e) => out.errors.push(String(e)));
  page.on('websocket', (ws) => {
    out.sent.push({ at: at(), open: ws.url().replace(/^.*\/ws/, '/ws') });
    ws.on('framesent', (f) => { try { const m = JSON.parse(f.payload); out.sent.push({ at: at(), type: m.type, action: m.action, target: m.target }); } catch { /* not JSON */ } });
    ws.on('framereceived', (f) => { try { const m = JSON.parse(f.payload); if (['hello', 'planned', 'refused', 'error', 'job'].includes(m.type)) out.got.push({ at: at(), type: m.type, job: m.job, message: m.message, T: m.T }); } catch { /* binary */ } });
  });
  await page.goto(`${BASE}/control.html`);
  await page.waitForFunction(() => document.querySelectorAll('section.win').length > 0 && !document.getElementById('loading'), null, { timeout: 150000 });
  await page.locator('[data-mode="move"]').click({ timeout: 30000 });
  await page.waitForTimeout(1000);
  const setZ = await page.evaluate(() => {
    const go = document.querySelector('[data-widget="move.go"]'), win = go.closest('section.win');
    const ranges = [...win.querySelectorAll('input[type=range], [role=slider]')];
    const name = (e) => (e.getAttribute('aria-label') ?? e.labels?.[0]?.textContent ?? e.closest('label')?.textContent ?? '').trim();
    return { win: win.id, sliders: ranges.map((e) => ({ tag: e.tagName, name: name(e), value: e.value ?? e.getAttribute('aria-valuenow') })) };
  });
  out.sliders = setZ;
  const z = setZ.sliders.findIndex((s) => /^z\b/.test(s.name)), v = setZ.sliders.findIndex((s) => /^speed/i.test(s.name));
  const slider = (i) => page.locator(`#${setZ.win} input[type=range], #${setZ.win} [role=slider]`).nth(i);
  await slider(z).focus();
  for (let i = 0; i < 20; i += 1) await page.keyboard.press('ArrowRight'); // 0.5 mm a press
  await slider(v).focus();
  await page.keyboard.press('Home'); // the slowest: 5 %
  await page.waitForTimeout(1500);
  let last = '';
  const look = async () => {
    const s = await page.evaluate(() => {
      const go = document.querySelector('[data-widget="move.go"]'), win = go.closest('section.win');
      const vis = (e) => e && !e.closest('[hidden]') && e.getBoundingClientRect().width > 0;
      const lines = [...document.querySelectorAll('[role="status"], [role="alert"], .toast, .banner')].filter(vis).filter((e) => e.textContent.trim());
      const words = (seen) => lines.filter((e) => (e.getBoundingClientRect().width > 2) === seen).map((e) => e.textContent.trim());
      // said: lines on the screen; heard: the hidden region a screen reader reads (hwc busy_announce.js)
      return { move: win.innerText.replace(/\s+/g, ' ').trim().slice(-160), said: words(true), heard: words(false), id: /[0-9a-f]{14}-\d+/.test(document.body.innerText) };
    }).catch((e) => ({ gone: String(e).slice(0, 100) }));
    const key = JSON.stringify(s).replace(/\d+(\.\d+)? ?%/g, '%');
    if (key !== last) { last = key; out.shown.push({ at: at(), ...s }); save(); }
    return s;
  };
  await look();
  await page.locator('[data-widget="move.go"]').click({ timeout: 10000 });
  let going = false;
  for (let i = 0; i < 1500 && !existsSync(`${DIR}/stop`); i += 1) {
    const s = await look();
    if (!going && /Moving|Arrived/.test(JSON.stringify(s))) { going = true; writeFileSync(`${DIR}/going`, ''); }
    if (existsSync(`${DIR}/shot`) && !existsSync(`${DIR}/page.jpg`)) await page.screenshot({ path: `${DIR}/page.jpg`, type: 'jpeg', quality: 70 });
    await nap(150);
  }
  out.end_text = await page.evaluate(() => document.body.innerText);
} catch (e) { out.failed = String(e?.message ?? e); }
save();
await browser.close();
