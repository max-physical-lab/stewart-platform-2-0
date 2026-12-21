// The Calibrate panel's own reads (web/control/calibrate/panel.js: cal status, job, history, polled while the window is on). Before the
// first hello there is no verb row to build from, so the reads are quiet. After it, a read whose row is missing (the host's rows lack
// it) says so once on the window's own status line: it is not sent to the page's refusal sink, which would alert the Now panel again
// every POLL_MS.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { setVerbs } from '../web/control/verbmsg.js';
import { cmd } from '../web/control/proto/cmd.js';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
globalThis.requestAnimationFrame ??= () => 0;
const { calibratePanel } = await import('../web/control/calibrate/panel.js');

const without = (type, action = null) => VERB_ROWS.filter((r) => !(r.type === type && (r.action ?? null) === action));
const all = (roots) => roots.flatMap((n) => [n, ...n.querySelectorAll("*")]);
const lineOf = (cfg) => all(cfg.body).find((n) => n.textContent === 'not on this machine');

// a panel on these rows; the poll timer and the sink are put back when the test ends (a poll left running keeps the process alive)
function panelWith(t, rows) {
  setVerbs(rows);
  let cfg = null;
  const sent = [];
  const alerts = [];
  cmd.setRefusalSink((r) => alerts.push(r)); // the Now panel's path: a read must not reach it
  const p = calibratePanel({ add: (c) => { cfg = c; return { root: document.createElement('section') }; } }, { send: (m) => sent.push(m) });
  t.after(() => { p.active(false); cmd.setRefusalSink(null); });
  return { p, cfg: () => cfg, sent, alerts };
}

test('after the first hello, a poll whose cal status row is missing says it on the window, once, and sends nothing', (t) => {
  const w = panelWith(t, without('cal', 'status'));
  w.p.active(true);
  assert.ok(lineOf(w.cfg()), 'the refusal is on the window\'s status line');
  w.p.active(false);
  w.p.active(true); // the next poll: the same refusal, not a second one
  assert.equal(w.alerts.length, 0, 'the Now panel sink is not used for a poll');
  assert.equal(w.sent.filter((m) => m.type === 'cal' && m.action === 'status').length, 0);
});

test('before the first hello (no verb rows), the same reads are quiet: nothing is shown and nothing throws', (t) => {
  const w = panelWith(t, []);
  assert.doesNotThrow(() => w.p.active(true));
  assert.equal(lineOf(w.cfg()), undefined);
  assert.equal(w.alerts.length, 0);
});

test('a reply from the host clears the window\'s refusal line', (t) => {
  const w = panelWith(t, without('cal', 'status'));
  w.p.active(true);
  assert.ok(lineOf(w.cfg()));
  w.p.reply({ type: 'cal', action: 'status', data: { rev: 1, legmap: [], zero: [], turns: [], current_ma: [] } });
  assert.equal(lineOf(w.cfg()), undefined);
});

test('a reply to another read does not clear the refusal of the status row: the line clears for its own action only', (t) => {
  const w = panelWith(t, without('cal', 'status'));
  w.p.active(true);
  assert.ok(lineOf(w.cfg()));
  w.p.reply({ type: 'cal', action: 'job', data: null }); // the job poll's answer, in the same tick
  assert.ok(lineOf(w.cfg()), 'the status refusal stays: no set/clear flicker per poll');
  w.p.reply({ type: 'cal', action: 'status', data: { rev: 1, legmap: [], zero: [], turns: [], current_ma: [] } });
  assert.equal(lineOf(w.cfg()), undefined);
});

test('a Vision poll whose cal vision row is missing says it on the window’s line, and never on the Now panel sink', (t) => {
  globalThis.localStorage = { getItem: () => 'vision', setItem() {} }; // the mode the page remembers
  t.after(() => { delete globalThis.localStorage; });
  const w = panelWith(t, VERB_ROWS);
  w.p.hello({ verbs: VERB_ROWS }); // this machine has the vision calibration (hello.verbs)
  setVerbs(without('cal', 'vision')); // the poll then asks with the row missing
  w.p.active(true);
  w.p.active(false);
  w.p.active(true); // the next poll: the same refusal
  assert.ok(lineOf(w.cfg()), 'the refusal is on the window\'s status line');
  assert.equal(w.alerts.length, 0, 'the Now panel sink is not used for a poll');
});

test('the remembered Vision mode survives the first paint: it is shown and polled once the hello has the camera', (t) => {
  globalThis.localStorage = { getItem: () => 'vision', setItem() {} }; // the page remembers Vision
  t.after(() => { globalThis.localStorage = undefined; });
  const w = panelWith(t, without('cal', 'vision'));
  w.p.hello({ verbs: without('cal', 'vision') }); // the simulation: no camera, Manual is shown
  setVerbs(VERB_ROWS);
  w.p.hello({ verbs: VERB_ROWS }); // then the real machine's hello
  w.p.active(true);
  assert.ok(w.sent.some((m) => m.type === 'cal' && m.action === 'vision'), 'the Vision mode polls cal.vision');
});

// the window's line is shown: no hidden node on its way up (the Manual section is hidden in Vision mode; the Vision card's own line is)
const shownNode = (n) => { for (let x = n; x; x = x.parentNode) if (x.hidden) return false; return true; };

test('a refused Vision poll is visible in Vision mode (its own line, not the hidden Manual section)', (t) => {
  globalThis.localStorage = { getItem: () => 'vision', setItem() {} };
  t.after(() => { globalThis.localStorage = undefined; });
  const w = panelWith(t, VERB_ROWS);
  w.p.hello({ verbs: VERB_ROWS });
  setVerbs(without('cal', 'vision')); // the poll then asks with the row missing
  w.p.active(true);
  const line = lineOf(w.cfg());
  assert.ok(line, 'the refusal is on a line');
  assert.ok(shownNode(line), 'the line is shown in Vision mode');
});

test('a remembered Vision mode with a camera-less hello shows Manual and polls no vision read', (t) => {
  globalThis.localStorage = { getItem: () => 'vision', setItem() {} };
  t.after(() => { globalThis.localStorage = undefined; });
  const w = panelWith(t, without('cal', 'vision'));
  w.p.hello({ verbs: without('cal', 'vision') });
  w.p.active(true);
  const reads = w.sent.filter((m) => m.type === 'cal').map((m) => m.action);
  assert.ok(reads.includes('status') && reads.includes('job'), 'Manual reads are polled');
  assert.ok(!reads.some((a) => String(a).startsWith('vision')), 'no vision read');
});

test('two refused reads keep the line until both have replied: a reply to one does not blank it', (t) => {
  const w = panelWith(t, without('cal', 'status').filter((r) => !(r.type === 'cal' && r.action === 'job')));
  w.p.active(true);
  assert.ok(lineOf(w.cfg()));
  w.p.reply({ type: 'cal', action: 'job', data: null }); // the last refused read answers: status is still refused
  assert.ok(lineOf(w.cfg()), 'the line stays while status is refused');
  w.p.reply({ type: 'cal', action: 'status', data: { rev: 1, legmap: [], zero: [], turns: [], current_ma: [] } });
  assert.equal(lineOf(w.cfg()), undefined);
});

// Round 5 (review): the window's line shows the last refused read still refused (not blank, not a recovered read's stale text); a hello
// forgets the refusals of reads it no longer polls; a Vision press clears its own refusal and not the poll's.
const leafOf = (w) => all(w.cfg().body).map((n) => String(n.textContent ?? '')).filter((t) => /not on this machine|limit/.test(t))
  .sort((a, b) => a.length - b.length)[0] ?? ''; // the shortest text that holds the message is the line itself (its parents hold more)
const bounded = (rows) => rows.map((r) => (r.type === 'cal' && r.action === 'history' ? { ...r, bounds: { limit: [1, 10] } } : r));

test('a reply to the last refused read leaves the line on the other refused read\'s text, not blank', (t) => {
  const w = panelWith(t, bounded(without('cal', 'status')));
  w.p.active(true);
  assert.match(leafOf(w), /limit/, 'history is the last refused read: its text is shown');
  w.p.reply({ type: 'cal', action: 'history', data: [] });
  assert.equal(leafOf(w), 'not on this machine', 'the status refusal, still refused, is shown');
});

test('a hello forgets the refusals: a read that has its row now leaves no refusal on the line', (t) => {
  const w = panelWith(t, without('cal', 'status'));
  w.p.active(true);
  assert.equal(leafOf(w), 'not on this machine');
  setVerbs(VERB_ROWS); // the host now has the row (the verbs step's job, before the panel's hello)
  w.p.hello({ verbs: [] }); // the hello itself forgets, whatever it carries
  assert.equal(leafOf(w), '', 'the stale refusal is gone with the hello');
});

test('a Vision press clears its own refusal, not the poll\'s refusal on the same line', (t) => {
  globalThis.localStorage = { getItem: () => 'vision', setItem() {} };
  t.after(() => { globalThis.localStorage = undefined; });
  const w = panelWith(t, VERB_ROWS);
  w.p.hello({ verbs: VERB_ROWS });
  setVerbs(without('cal', 'vision')); // the poll then asks with the row missing
  w.p.active(true);
  assert.equal(leafOf(w), 'not on this machine', 'the poll is refused');
  const measure = all(w.cfg().body).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Measure');
  assert.ok(measure, 'the Measure button is on the card');
  measure.dispatchEvent(new Event('click'));
  assert.ok(w.sent.some((m) => m.action === 'vision.measure'), 'the press was sent');
  assert.equal(leafOf(w), 'not on this machine', 'the press did not blank the poll\'s refusal');
});

test('a mode change forgets the refusals: the Manual line is blank once the window shows Vision', (t) => {
  globalThis.localStorage = { getItem: () => 'manual', setItem() {} };
  t.after(() => { globalThis.localStorage = undefined; });
  const w = panelWith(t, without('cal', 'status'));
  w.p.hello({ verbs: VERB_ROWS });
  w.p.active(true);
  assert.equal(leafOf(w), 'not on this machine', 'Manual\'s status read is refused');
  const vision = all(w.cfg().body).find((n) => n.getAttribute?.('data-mode') === 'vision');
  assert.ok(vision, 'the Vision mode is on the card');
  vision.dispatchEvent(new Event('click'));
  assert.equal(leafOf(w), '', 'the Manual refusal is not kept once Vision is shown');
});
