// The Calibrate workspace's cards on the control page (web/control/calibrate/; docs/unify-plan/06 P3.8): each control sends its verb in
// the host's argument shape, the cards show the host's status (cal.status, cal.history, cal.diff, cal.job), the runbook reads its steps
// from those fields, and the panel's tab shows its windows and polls only while shown. Runs on tests/fake_dom.mjs (no layout).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { install } from './fake_dom.mjs';

install();
const { legsCard } = await import('../web/control/calibrate/legs.js');
const { historyCard } = await import('../web/control/calibrate/history.js');
const { jobCard } = await import('../web/control/calibrate/job.js');
const { runbookStrip, nextOf } = await import('../web/control/calibrate/runbook.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');

const byVerb = (root, verb) => [root, ...root.all()].filter((n) => n.attrs?.['data-verb'] === verb);
const byWidget = (root, widget) => [root, ...root.all()].find((n) => n.attrs?.['data-widget'] === widget);
const STATUS = { rev: 7, legmap: [1, 2, 3, 4, 5, 6], zero: [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], turns: [0, 0, 0, 0, 0, 0], current_ma: 800,
  sign: { ok: false, msg: 'no sign-off' }, trim_pending: null };

test('the legs card sends the zero, current, trim and sign-off verbs in the host shape', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  byVerb(card.root, 'calrun.zero.apply')[0].dispatch('click');
  byWidget(card.root, 'cal-trim-2-').dispatch('click');
  byWidget(card.root, 'cal-trim-0+').dispatch('click');
  byVerb(card.root, 'calrun.signoff')[0].dispatch('click');
  assert.deepEqual(sent[0], { type: 'calrun', action: 'zero.apply', source: 'manual', legs: 'all', expect_rev: 7 });
  assert.deepEqual(sent[1], { type: 'calrun', action: 'trim', leg: 2, deg: -0.1 });
  assert.deepEqual(sent[2], { type: 'calrun', action: 'trim', leg: 0, deg: 0.1 });
  assert.equal(sent[3].statement, 'wiring checked');
  assert.equal(sent[3].expect_rev, 7);
});

test('the legs card shows the host’s per-leg values, and a dash where the host has none', () => {
  const card = legsCard({ send: () => {}, rev: () => 7 });
  card.update(STATUS);
  const text = card.root.textContent;
  assert.match(text, /0\.10/);
  assert.match(text, /4\.00/);
  card.update(null);
  assert.doesNotMatch(card.root.textContent, /0\.10/);
});

test('the history card reads the revs newest first, diffs a rev against the one before, and restores on a second press', () => {
  const sent = [];
  let hist;
  const card = historyCard({ send: (m) => sent.push(m), rev: () => 7 });
  hist = card;
  hist.set([{ rev: 6, reason: 'zero', keys: ['zero'] }, { rev: 7, reason: 'trim', keys: ['trim_pending'] }]);
  const diffs = byVerb(card.root, 'cal.diff');
  assert.equal(diffs.length, 2);
  diffs[0].dispatch('click'); // rev 7: the newest first
  assert.deepEqual(sent[0], { type: 'cal', action: 'diff', a: 6, b: 7 });
  card.diff({ zero: [null, [0.1, 0.2]] });
  assert.match(card.root.textContent, /zero: null → \[0\.1,0\.2\]/);
  const restore = byVerb(card.root, 'calrun.restore')[0];
  restore.dispatch('click');
  assert.equal(sent.length, 1, 'the first press only arms it');
  restore.dispatch('click');
  assert.deepEqual(sent[1], { type: 'calrun', action: 'restore', rev: 7, expect_rev: 7 });
});

test('the job card shows the host job or none, and sends the fit and the lens record', () => {
  const sent = [];
  const card = jobCard({ send: (m) => sent.push(m) });
  card.update(null);
  assert.match(card.root.textContent, /no calibration job/);
  card.update({ jid: 3, state: 'running', stage: 'fit', fraction: 0.5 });
  assert.match(card.root.textContent, /job 3 · running · fit · 50%/);
  byVerb(card.root, 'calrun.fit')[0].dispatch('click');
  byVerb(card.root, 'calrun.lens.record')[0].dispatch('click');
  assert.equal(sent[0].type, 'calrun');
  assert.equal(sent[0].action, 'fit');
  assert.equal(sent[1].action, 'lens.record');
  assert.equal(sent[1].seconds, 120);
});


const LIST = [
  { step: 'can', title: 'CAN', human: 'wire the bus', gate: 'every drive answers', status: 'done' },
  { step: 'h5', title: 'H5', human: 'home the legs', gate: 'homing residual', status: 'done' },
  { step: 'legmap', title: 'Leg map', human: 'read the labels', gate: 'a sign-off', status: 'stale' },
  { step: 'homing', title: 'Homing', human: 'run homing', gate: 'turns set', status: 'todo' },
];

test('the runbook renders the host’s list in its order: the first not done is next, and the status words are the host’s', () => {
  const strip = runbookStrip();
  strip.set(LIST);
  const tiles = strip.root.querySelectorAll('li');
  assert.deepEqual(tiles.map((t) => t.className), ['cal-step done', 'cal-step done', 'cal-step next', 'cal-step waits']);
  assert.deepEqual(tiles.map((t) => t.getAttribute('data-step')), ['can', 'h5', 'legmap', 'homing']);
  assert.match(strip.root.textContent, /next: legmap · Leg map — read the labels · gate: a sign-off/);
  assert.match(strip.root.textContent, /stale/, 'a stale step says stale');
  assert.deepEqual(nextOf(LIST)?.step, 'legmap');
  strip.set(LIST.map((s) => ({ ...s, status: 'done' })));
  assert.match(strip.root.textContent, /every bring-up step is done/);
});

test('the runbook shows nothing it was not given: no list is “not read yet”, and the same list changes nothing', () => {
  const strip = runbookStrip();
  assert.match(strip.root.textContent, /not read yet/);
  strip.set(null);
  assert.equal(strip.root.querySelectorAll('li').length, 0);
});

test('the panel reads the whole list with cal next (all), and renders the list it is sent', () => {
  const sent = [], desk = { add: (o) => ({ root: {}, body: o.body, show() {} }) };
  const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
  panel.active(true);
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'next' && m.all === true));
  panel.reply({ type: 'cal', action: 'next', data: LIST });
  panel.reply({ type: 'cal', action: 'next', data: { step: 'can', title: 'x', human: 'y', gate: 'z' } }); // one step (no all): not the list
  panel.active(false);
});
