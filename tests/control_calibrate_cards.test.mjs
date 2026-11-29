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
const { runbookStrip, calibrationSteps } = await import('../web/control/calibrate/runbook.js');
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

test('the runbook marks the steps the host’s fields show done, and the first other one as next', () => {
  const strip = runbookStrip();
  strip.set(calibrationSteps(STATUS, null));
  const steps = strip.root.querySelectorAll('li');
  assert.deepEqual(steps.map((s) => s.className), ['cal-step done', 'cal-step done', 'cal-step done', 'cal-step next', 'cal-step waits', 'cal-step waits']);
  strip.set(calibrationSteps({ ...STATUS, sign: { ok: true } }, { state: 'done', stage: 'fit' }));
  assert.equal(strip.root.querySelectorAll('li')[5].className, 'cal-step done');
});

test('the panel reads only while its tab is active, replies reach the cards, and a calrun reply re-reads', () => {
  const added = [], sent = [];
  const desk = { add: (o) => { added.push(o.id); return { root: {}, body: o.body, show() {} }; } };
  const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
  assert.deepEqual(added, ['calibrate', 'runbook'], 'the panel adds its two windows; the tabs show them');
  panel.reply({ type: 'cal', action: 'status', data: STATUS });
  assert.equal(sent.length, 0, 'an inactive tab does not read');
  panel.active(true);
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'status'));
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'history'));
  sent.length = 0;
  panel.reply({ type: 'calrun', action: 'trim', ok: true, data: null });
  assert.ok(sent.some((m) => m.action === 'status'), 'a write is followed by the reads');
  panel.active(false); // off: the poll stops (the test process must not wait on the interval)
  sent.length = 0;
  panel.reply({ type: 'calrun', action: 'trim', ok: true, data: null });
  assert.equal(sent.length, 0);
});

test('the runbook says the host’s next step (cal.next) in words, and the panel asks for it with the other reads', () => {
  const strip = runbookStrip();
  strip.next({ step: 'legmap', title: 'leg map', human: 'read the labels', gate: 'a sign-off' });
  assert.match(strip.root.textContent, /next \(host\): legmap · leg map — read the labels · gate: a sign-off/);
  strip.next(null);
  assert.match(strip.root.textContent, /all steps done \(host\)/);
  const sent = [], desk = { add: (o) => ({ root: {}, body: o.body, show() {} }) };
  const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
  panel.active(true);
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'next'));
  panel.reply({ type: 'cal', action: 'next', data: { step: 'can', title: 'CAN', human: 'h', gate: 'g' } });
  panel.active(false);
});
