// The Calibrate panel's own reads (web/control/calibrate/panel.js: cal status, job, history, polled while the window is on). Before the
// first hello there is no verb row to build from, so the reads are quiet. After it, a read whose row is missing (the host's rows lack
// it) says so once on the window's own status line: it is not sent to the page's refusal sink, which would alert the Now panel again
// every POLL_MS.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { VERB_ROWS } from './control_rows.mjs';
import { setVerbs } from '../web/control/verbmsg.js';
import { cmd } from '../web/control/proto/cmd.js';

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
globalThis.requestAnimationFrame ??= () => 0;
const { calibratePanel } = await import('../web/control/calibrate/panel.js');

const without = (type, action = null) => VERB_ROWS.filter((r) => !(r.type === type && (r.action ?? null) === action));
const all = (roots) => roots.flatMap((n) => [n, ...n.all()]);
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
