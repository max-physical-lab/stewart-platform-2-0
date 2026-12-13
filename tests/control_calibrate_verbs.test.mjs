// Every message the Calibrate workspace and the power card send is verbMsg's output for the host's row (hello.verbs, tests/verb_rows.json):
// the page keeps no copy of the host's verbs, bounds, defaults or enum values. Runs on tests/dom.mjs (happy-dom) (no layout).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { install } from './dom.mjs';
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
globalThis.requestAnimationFrame ??= () => 0;
const { setVerbs, rowOf, verbMsg } = await import('../web/control/verbmsg.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const ROWS = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
setVerbs(ROWS);
const { legsCard } = await import('../web/control/calibrate/legs.js');
const { historyCard } = await import('../web/control/calibrate/history.js');
const { jobCard } = await import('../web/control/calibrate/job.js');
const { visionCal } = await import('../web/control/calibrate/vision.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { powerCard } = await import('../web/control/power.js');

const byVerb = (root, verb) => [root, ...root.querySelectorAll("*")].filter((n) => n.getAttribute?.('data-verb') === verb);
const byWidget = (root, widget) => [root, ...root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-widget') === widget);
const byText = (root, text) => [root, ...root.querySelectorAll("*")].find((n) => n.textContent === text);
// the message the host's row builds from these values: what the page must send
const want = (type, action, values = {}) => verbMsg(rowOf(type, action), values);

test('the job card builds the fit from the row: its steps are the row’s enum (geom included), and each step tags its Fit button', () => {
  const sent = [];
  const card = jobCard({ send: (m) => sent.push(m) });
  card.update(null); // the card fills its step list from the row on update
  const fit = rowOf('calrun', 'fit');
  const stepSelect = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.tagName === 'SELECT');
  assert.deepEqual(stepSelect.children.map((o) => o.getAttribute('value')), fit.choices.step);
  assert.ok(fit.choices.step.includes('baseline'));
  stepSelect.value = 'baseline';
  stepSelect.dispatchEvent(new Event('change'));
  assert.ok(byWidget(card.root, 'cal-fit-baseline'), 'the baseline step tags its Fit button');
  const recs = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute('aria-label') === 'recordings');
  recs.value = 'a,b';
  byVerb(card.root, 'calrun.fit')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[0]), want('calrun', 'fit', { step: 'baseline', recs: 'a,b' }));
  assert.deepEqual(noAsk(sent[0]), { type: 'calrun', action: 'fit', step: 'baseline', recs: 'a,b' });
});

test('the lens record sends the row’s default seconds (120; bounds 1..600 published) and the name it is given', () => {
  const sent = [];
  const card = jobCard({ send: (m) => sent.push(m) });
  const lens = rowOf('calrun', 'lens.record');
  assert.deepEqual(lens.bounds.seconds, [1, 600]);
  assert.equal(lens.defaults.seconds, 120);
  const name = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute('aria-label') === 'lens name');
  name.value = 'lens-a';
  byVerb(card.root, 'calrun.lens.record')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[0]), want('calrun', 'lens.record', { name: 'lens-a' }));
  assert.deepEqual(noAsk(sent[0]), { type: 'calrun', action: 'lens.record', name: 'lens-a', seconds: 120 });
});

test('the legs card’s status read is the row’s message', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  byWidget(card.root, 'cal-header').dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[0]), want('cal', 'status'));
});

test('the history card’s reads, diff and restore are the rows’ messages', () => {
  const sent = [];
  const card = historyCard({ send: (m) => sent.push(m), rev: () => 7 });
  byWidget(card.root, 'cal-history').dispatchEvent(new Event('click')); // Reload
  assert.deepEqual(noAsk(sent[0]), want('cal', 'history', { limit: 50 }));
  card.set([{ rev: 6, reason: 'zero', keys: ['zero'] }, { rev: 7, reason: 'trim', keys: ['trim_pending'] }]);
  byVerb(card.root, 'cal.diff')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[1]), want('cal', 'diff', { a: 6, b: 7 }));
  const restore = byVerb(card.root, 'calrun.restore')[0];
  restore.dispatchEvent(new Event('click'));
  restore.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[2]), want('calrun', 'restore', { rev: 7, expect_rev: 7 }));
});

test('a restore with no revision yet is not sent: the card says why', () => {
  const sent = [];
  const card = historyCard({ send: (m) => sent.push(m), rev: () => undefined });
  card.set([{ rev: 7, reason: 'trim', keys: [] }]);
  const restore = byVerb(card.root, 'calrun.restore')[0];
  restore.dispatchEvent(new Event('click'));
  restore.dispatchEvent(new Event('click'));
  assert.equal(sent.filter((m) => m.action === 'restore').length, 0);
  assert.match(card.root.textContent, /calrun\.restore: expect_rev is needed/);
});

test('the vision card’s messages are the rows’: Live, Follow, Measure, Calibrate, τ and the rows read', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  byVerb(v.root, 'cal.vision.measure')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), want('cal', 'vision.measure'));
  byVerb(v.root, 'calrun.vision.follow')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), want('calrun', 'vision.follow', { on: true }));
  byVerb(v.root, 'cal.vision.tau')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), want('cal', 'vision.tau'));
  byVerb(v.root, 'calrun.vision.apply')[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), want('calrun', 'vision.apply'));
  v.read();
  assert.deepEqual(noAsk(sent.at(-1)), want('cal', 'vision'));
  // the switch is Off here (the host's state, from the first update): pressing its Live side asks the host for Live
  v.update({ live: false, busy: false, last: null, rows: [], trust_px: 2 });
  byVerb(v.root, 'cal.vision.live')[0].children[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), want('cal', 'vision.live', { on: true }));
  v.update({ live: true, busy: false, last: null, rows: [{ at: 101, ok: false, why: 'x', corners: 0 }], trust_px: 2 });
  v.read();
  assert.deepEqual(noAsk(sent.at(-1)), want('cal', 'vision', { since: 101 }));
});

test('the panel’s polls are the rows’ messages, and a poll before the hello sends nothing', () => {
  const sent = [];
  const desk = { add: () => ({ root: {}, body: [], show() {} }) };
  setVerbs([]); // before the hello: no rows
  try {
    const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
    panel.active(true);
    assert.equal(sent.length, 0, 'no row before the hello: nothing is sent');
    setVerbs(ROWS);
    panel.hello({ verbs: ROWS });
    assert.deepEqual(sent.slice(0, 3).map(noAsk), [want('cal', 'status'), want('cal', 'job'), want('cal', 'history', { limit: 50 })]);
    panel.active(false);
  } finally { setVerbs(ROWS); }
});

test('the power card’s landing confirm (two presses) sends the zero apply the row builds', () => {
  const sent = [];
  const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => 0, later: () => 0 });
  const land = byText(c.root, 'Confirm landing');
  assert.ok(land, 'the landing confirm is on the card');
  land.dispatchEvent(new Event('click'));
  assert.equal(sent.length, 0, 'the first press only arms it');
  land.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[0]), want('calrun', 'zero.apply', { source: 'landing', legs: 'all' }));
});

test('cmd.run: a row not on the machine is reported, not sent', () => {
  const sent = [];
  let said = '';
  assert.equal(cmd.run((m) => sent.push(m), 'calrun', 'nothing', {}, (e) => { said = e.message; }), false);
  assert.equal(sent.length, 0);
  assert.match(said, /not on this machine/);
});

test('a value the row’s bounds refuse is not sent (verbMsg throws; the card says it)', () => {
  assert.throws(() => want('calrun', 'trim', { leg: 0, deg: 9 }), RangeError);
  assert.throws(() => want('calrun', 'lens.record', { name: 'x', seconds: 601 }), RangeError);
});
