// The machine switcher (web/control/hubswitch.js): each hub's words, and only a running hub that is not this tab's is a link.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';

install();
document.body.replaceChildren();
const { hubSwitch, hubView, inPage } = await import('../web/control/hubswitch.js');

const DOC = { hubs: [
  { name: 'sim', url: 'http://h:8730/control.html', self: true, up: true, kind: 'sim' },
  { name: 'real', url: 'http://h:8731/control.html', self: false, up: true, kind: 'real', power: 'off' }] };

test('a hub says whether it runs, whose tab it is, and an emulator behind the real hub', () => {
  assert.deepEqual(hubView(DOC.hubs[0]), { label: 'SIM', state: 'this tab', tone: 'self' });
  assert.deepEqual(hubView(DOC.hubs[1]), { label: 'REAL', state: 'drives off', tone: 'up' });
  assert.equal(hubView({ name: 'real', up: false }).state, 'not running');
  assert.equal(hubView({ name: 'real', up: true, kind: 'emu' }).label, 'REAL · emu');
});

test('only a running hub other than this tab is a link', () => {
  const s = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, here: { port: () => 8730, served: (h) => h.port === 8730, origin: () => '' } });
  s.paint(DOC);
  const [sim, real] = s.root.children;
  assert.equal(sim.getAttribute('href'), null);
  assert.equal(real.getAttribute('href'), 'http://h:8731/control.html');
  s.paint({ hubs: [DOC.hubs[0], { ...DOC.hubs[1], up: false }] });
  assert.equal(real.getAttribute('href'), null, 'a hub that stopped answering is no link');
});

test('a press on a machine of the page\'s build moves the line, not the page; another build or a modifier loads its page', () => {
  const sim = { ...DOC.hubs[0], port: 8730, sha: 'a' }, real = { ...DOC.hubs[1], port: 8731, sha: 'a' };
  assert.equal(inPage(real, sim), true);
  assert.equal(inPage({ ...real, sha: 'b' }, sim), false, 'another build may not speak this page\'s protocol');
  assert.equal(inPage({ ...real, sha: null }, sim), false);
  assert.equal(inPage({ ...real, up: false }, sim), false);
  assert.equal(inPage(real, null), false, 'a page no hub served (the dev server) loads the hub\'s page');
  let port = 8730;
  const moved = [];
  const s = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, here: { port: () => port, served: (h) => h.port === 8730, origin: () => '' },
    onSwitch: (h) => { moved.push(h.name); port = h.port; } });
  s.paint({ hubs: [sim, real] });
  const [a, b] = s.root.children;
  assert.equal(a.getAttribute('aria-current'), 'page');
  assert.match(b.title, /^switch this tab to REAL/, 'a hub the press switches to in place says so');
  const press = (node, init = {}) => { const e = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init }); node.dispatchEvent(e); return e.defaultPrevented; };
  assert.equal(press(b, { metaKey: true }), false, '⌘-click: a new tab, the browser\'s');
  assert.deepEqual(moved, []);
  assert.equal(press(b), true);
  assert.deepEqual(moved, ['real']);
  assert.equal(b.getAttribute('aria-current'), 'page');
  assert.equal(b.getAttribute('href'), null, 'this tab\'s machine is no link');
  assert.equal(a.getAttribute('href'), 'http://h:8730/control.html', 'and the page\'s own hub is one again');
  s.paint({ hubs: [sim, { ...real, sha: 'b' }] });
  assert.equal(press(a), true, 'back to the page\'s own hub: its build');
  assert.deepEqual(moved, ['real', 'sim']);
  assert.match(b.title, /^open REAL/, 'a hub of another build loads its page, and says so');
});

// #409: the page's hub served the page; the line (and so the switcher's poll) may be on its sibling
test('once the line is on the sibling, the page\'s own hub is the row it was served from (its build as first seen), not the answering hub\'s `self`', () => {
  let origin = '';
  const doc = (self, sim = {}, real = {}) => ({ hubs: [{ name: 'sim', port: 8730, url: 'http://h:8730/control.html', up: true, kind: 'sim', sha: 'a', ...sim, self: self === 'sim' },
    { name: 'real', port: 8731, url: 'http://h:8731/control.html', up: true, kind: 'real', sha: 'a', ...real, self: self === 'real' }] });
  let port = 8730;
  const moved = [];
  const s = hubSwitch({ get: () => new Promise(() => {}), every: () => 0, here: { port: () => port, served: (h) => h.port === 8730, origin: () => origin },
    onSwitch: (h) => { port = h.port; origin = `http://h:${h.port}`; moved.push(h.name); } });
  s.paint(doc('sim'));
  const [a, b] = s.root.children;
  b.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 })); // the line moves to REAL
  assert.deepEqual(moved, ['real']);
  s.paint(doc('real', { up: false, sha: undefined })); // the page's hub (a SIM deploy) is down; REAL answers, and its `self` is REAL's
  assert.equal(b.getAttribute('aria-current'), 'page');
  assert.equal(a.dataset.tone, 'down');
  s.paint(doc('real')); // back up, same build
  assert.match(a.title, /^switch this tab to SIM/, 'its link moves the line: the page\'s build was kept while it was away');
  s.paint(doc('real', {}, { sha: 'b' })); // REAL redeployed: the doc's own row is not the page's build
  assert.match(a.title, /^switch this tab to SIM/, 'the page is still the build it was served by');
  assert.match(b.title, /^REAL: this tab/);
  s.paint(doc('real', { sha: 'b' })); // the page's hub redeployed: the tab still runs the old build
  assert.match(a.title, /^open SIM/, 'a hub of another build loads its page');
});

test('by default the switcher fetches /api/hubs from the hub the line is on', async () => {
  const asked = [];
  globalThis.fetch = (u) => { asked.push(u); return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ hubs: [] }) }); };
  hubSwitch({ every: () => 0, here: { port: () => 8731, served: () => false, origin: () => 'http://h:8731' } });
  hubSwitch({ every: () => 0, here: { port: () => 8730, served: () => false, origin: () => '' } });
  assert.deepEqual(asked, ['http://h:8731/api/hubs', '/api/hubs']);
});

test('a slow poll landing after a newer one does not repaint or mark stale: only the newest poll speaks (#1701)', async () => {
  const pending = [];
  const get = () => new Promise((res, rej) => pending.push({ res, rej }));
  let pollNow = null;
  const s = hubSwitch({ get, every: (fn) => { pollNow = fn; return 0; }, here: { port: () => 8730, served: (h) => h.port === 8730, origin: () => '' } });
  const tick = () => new Promise((r) => setTimeout(r, 0));
  pollNow(); // a second poll while the first (from construction) is still out
  pending[1].res(DOC); // the newer poll answers first
  await tick();
  assert.equal(s.root.dataset.stale, undefined);
  const real = [...s.root.children].find((a) => a.dataset.hub === 'real');
  assert.equal(real.getAttribute('href'), 'http://h:8731/control.html');
  pending[0].rej(new Error('slow down')); // the older poll fails, late
  await tick();
  assert.equal(s.root.dataset.stale, undefined, 'a late failure of an older poll does not mark a switcher a newer poll just painted');
  assert.equal(real.dataset.tone, 'up');
  pollNow(); pollNow(); // two more overlapping polls
  pending[3].res({ hubs: [DOC.hubs[0], { ...DOC.hubs[1], up: false }] }); // the newer answers: REAL down
  await tick();
  assert.equal(real.getAttribute('href'), null);
  pending[2].res(DOC); // the older answers late, saying REAL up
  await tick();
  assert.equal(real.getAttribute('href'), null, 'a late success of an older poll does not overwrite the newer paint');
});

test('a failed poll keeps the last paint, marked stale; the next answer clears the mark', async () => {
  let fail = false, pollNow = null;
  const s = hubSwitch({ get: () => (fail ? Promise.reject(new Error('down')) : Promise.resolve(DOC)),
    every: (fn) => { pollNow = fn; return 0; }, here: { port: () => 8730, served: (h) => h.port === 8730, origin: () => '' } });
  const tick = () => new Promise((r) => setTimeout(r, 0));
  await tick();
  assert.equal(s.root.dataset.stale, undefined, 'a answered poll is not stale');
  fail = true;
  pollNow();
  await tick();
  assert.equal(s.root.dataset.stale, 'true', 'an unanswered poll marks the switcher stale, not silently kept');
  const real = [...s.root.children].find((a) => a.dataset.hub === 'real');
  assert.equal(real.dataset.tone, 'down', 'the kept words wear the down tone while stale');
  assert.equal(real.getAttribute('href'), 'http://h:8731/control.html', 'the last paint stays');
  fail = false;
  pollNow();
  await tick();
  assert.equal(s.root.dataset.stale, undefined, 'the next answer clears the stale mark');
  assert.equal(real.dataset.tone, 'up');
});
