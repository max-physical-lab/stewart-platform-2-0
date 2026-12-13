// The Calibrate workspace's cards on the control page (web/control/calibrate/): each control sends its verb in
// the host's argument shape, the cards show the host's status (cal.status, cal.history, cal.diff, cal.job),
// and the panel's tab shows its windows and polls only while shown. Runs on tests/dom.mjs (happy-dom) (no layout).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { install } from './dom.mjs';
import './control_rows.mjs'; // a fresh in-flight store per test
import { noAsk } from './wire_ask.mjs'; // the wire's ask is not what these assert (web/control/proto/cmd.js)

install();
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} }; // (the vision timeline's charts size themselves with one)
globalThis.requestAnimationFrame ??= () => 0;
const { legsCard } = await import('../web/control/calibrate/legs.js');
const { setVerbs } = await import('../web/control/verbmsg.js');
setVerbs(JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'))); // the host's rows (hello.verbs)
const { historyCard } = await import('../web/control/calibrate/history.js');
const { jobCard } = await import('../web/control/calibrate/job.js');
const { calibratePanel } = await import('../web/control/calibrate/panel.js');
const { visionCal } = await import('../web/control/calibrate/vision.js');

const byVerb = (root, verb) => [root, ...root.querySelectorAll("*")].filter((n) => n.getAttribute?.('data-verb') === verb);
const byWidget = (root, widget) => [root, ...root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-widget') === widget);
const STATUS = { rev: 7, legmap: [1, 2, 3, 4, 5, 6], zero: [0.1, 0.2, 0.3, 0.4, 0.5, 0.6], turns: [0, 0, 0, 0, 0, 0], current_ma: 800,
  trim_pending: null };

test('the legs card sends the zero, current and trim verbs in the host shape', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  byVerb(card.root, 'calrun.zero.apply')[0].dispatchEvent(new Event('click'));
  byWidget(card.root, 'cal-trim-2-').dispatchEvent(new Event('click'));
  byWidget(card.root, 'cal-trim-0+').dispatchEvent(new Event('click'));
  assert.equal(byVerb(card.root, 'calrun.signoff').length, 0, 'no sign-off');
  assert.deepEqual(noAsk(sent[0]), { type: 'calrun', action: 'zero.apply', source: 'manual', legs: 'all', expect_rev: 7 });
  assert.deepEqual(noAsk(sent[1]), { type: 'calrun', action: 'trim', leg: 2, deg: -0.1 });
  assert.deepEqual(noAsk(sent[2]), { type: 'calrun', action: 'trim', leg: 0, deg: 0.1 });
});

test('the legs card shows the host’s per-leg values, and a dash where the host has none', () => {
  const card = legsCard({ send: () => {}, rev: () => 7 });
  card.update(STATUS);
  const text = card.root.textContent;
  assert.match(text, /\+0\.10/); // the zero signed, to 0.01°
  assert.match(text, /\+0\.60/);
  assert.match(text, /800/); // the current, the map and the turns whole
  assert.doesNotMatch(text, /800\.00|4\.00/);
  card.update(null);
  assert.doesNotMatch(card.root.textContent, /0\.10/);
});

test('the legs card says how crooked the IMU sits, with its sds when the record has them, and nothing without an IMU calibration', () => {
  const imu = { board_deg: [0.02, -1.74, -0.12], board_sd_deg: [0.4, 0.38, 0.41], normal_lean_deg: 1.74, total_deg: 1.74, base_level_deg: [1.07, -0.5],
    base_level_sd_deg: [0.6, 0.6], runs: 3, source: 'imu-1211l' };
  const card = legsCard({ send: () => {}, rev: () => 7 });
  card.update({ ...STATUS, imu });
  const say = card.root.querySelector('.cal-imu');
  assert.match(say.textContent, /leans 1\.74° from the plate/);
  assert.match(say.textContent, /y [-−]1\.74±0\.38/);
  assert.match(say.textContent, /base level \+1\.07 [-−]0\.50°.*3 runs, imu-1211l/);
  card.update({ ...STATUS, imu: { ...imu, fresh: { stale: true, fitted_at_rev: 5, changed_after: [{ rev: 6, actor: 'host:rezero', keys: ['zero'] }] } } });
  assert.match(say.textContent, /STALE: zero changed since rev 5/);
  card.update({ ...STATUS, imu: { ...imu, board_sd_deg: null, runs: null } }); // (a section saved before the identification: no sds)
  assert.doesNotMatch(say.textContent, /±/);
  card.update({ ...STATUS, imu: null });
  assert.equal(say.textContent, '');
});

test('the history card reads the revs newest first, diffs a rev against the one before, and restores on a second press', () => {
  const sent = [];
  let hist;
  const card = historyCard({ send: (m) => sent.push(m), rev: () => 7 });
  hist = card;
  hist.set([{ rev: 6, reason: 'zero', keys: ['zero'] }, { rev: 7, reason: 'trim', keys: ['trim_pending'] }]);
  const diffs = byVerb(card.root, 'cal.diff');
  assert.equal(diffs.length, 2);
  diffs[0].dispatchEvent(new Event('click')); // rev 7: the newest first
  assert.deepEqual(noAsk(sent[0]), { type: 'cal', action: 'diff', a: 6, b: 7 });
  // the picked row is marked by aria-current (the kit's state for a row), never a class .on; a second pick moves the mark
  const rows = [card.root, ...card.root.querySelectorAll("*")].filter((n) => n.tagName === 'LI');
  assert.equal(rows[0].getAttribute('aria-current'), 'true', 'rev 7 is marked');
  assert.equal(rows[1].getAttribute('aria-current'), null, 'rev 6 is not');
  assert.equal(rows[0].classList.contains('on'), false, 'no class .on for the picked row');
  card.diff({ zero: [null, [0.1, 0.2]] });
  assert.match(card.root.textContent, /zero: null → \[0\.1,0\.2\]/);
  const restore = byVerb(card.root, 'calrun.restore')[0];
  restore.dispatchEvent(new Event('click'));
  assert.equal(sent.length, 1, 'the first press only arms it');
  restore.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent[1]), { type: 'calrun', action: 'restore', rev: 7, expect_rev: 7 });
});

test('a second pick moves the row mark: the old row loses aria-current, the new one has it', () => {
  const card = historyCard({ send: () => {}, rev: () => 7 });
  card.set([{ rev: 6, reason: 'zero', keys: ['zero'] }, { rev: 7, reason: 'trim', keys: ['trim_pending'] }]);
  const rows = [...card.root.querySelectorAll("*")].filter((n) => n.tagName === 'LI');
  const diffs = byVerb(card.root, 'cal.diff');
  diffs[0].dispatchEvent(new Event('click'));
  diffs[1].dispatchEvent(new Event('click'));
  assert.equal(rows[0].getAttribute('aria-current'), null, 'the mark leaves the row it was on');
  assert.equal(rows[1].getAttribute('aria-current'), 'true', 'and moves to the new pick');
});

test('the job card shows the host job or none, and sends the fit and the lens record', () => {
  const sent = [];
  const card = jobCard({ send: (m) => sent.push(m) });
  card.update(null);
  assert.match(card.root.textContent, /no calibration job/);
  card.update({ jid: 3, state: 'running', stage: 'fit', fraction: 0.5 });
  assert.match(card.root.textContent, /job 3 · running · fit · 50%/);
  byVerb(card.root, 'calrun.fit')[0].dispatchEvent(new Event('click'));
  byVerb(card.root, 'calrun.lens.record')[0].dispatchEvent(new Event('click'));
  assert.equal(sent[0].type, 'calrun');
  assert.equal(sent[0].action, 'fit');
  assert.equal(sent[1].action, 'lens.record');
  assert.equal(sent[1].seconds, 120);
});


test('the page has one Calibrate window and no bring-up list: it reads status and job, not the step list (user 11-30)', () => {
  const sent = [], ids = [], desk = { add: (o) => { ids.push(o.id); return { root: {}, body: o.body, show() {} }; } };
  const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
  assert.deepEqual(ids, ['calibrate']);
  panel.active(true);
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'status') && sent.some((m) => m.type === 'cal' && m.action === 'job'));
  assert.ok(!sent.some((m) => m.action === 'next'), 'the step list is the agent’s');
  panel.active(false);
});

const VISION_VERBS = { verbs: [{ type: 'cal', action: 'vision' }] };
const row = (over = {}) => ({ at: 100, ok: true, why: null, e_deg: [0.1, -0.2, 0, 0.3, 0, -0.1], rms_deg: 0.16, rms_px: 0.6, corners: 40, trusted: true, ...over });

test('Vision is offered only where the machine has it (hello.verbs), and its mode polls cal.vision instead of the file (user 11-30)', () => {
  const sent = [], desk = { add: (o) => ({ root: {}, body: o.body, show() {} }) };
  const panel = calibratePanel(desk, { send: (m) => sent.push(m) });
  const pills = (n) => [...n.querySelectorAll("*")].filter((x) => x.getAttribute?.('data-mode'));
  let body;
  const desk2 = { add: (o) => { body = o.body; return { root: {}, body: o.body, show() {} }; } };
  const p2 = calibratePanel(desk2, { send: (m) => sent.push(m) });
  const vision = pills(body[0]).find((b) => b.getAttribute('data-mode') === 'vision');
  p2.hello({ verbs: [] });
  assert.equal(vision.getAttribute('aria-disabled') === 'true', true, 'the simulation: no camera');
  p2.hello(VISION_VERBS);
  assert.equal(vision.getAttribute('aria-disabled') === 'true', false);
  p2.active(true);
  sent.length = 0;
  vision.dispatchEvent(new Event('click'));
  assert.ok(sent.some((m) => m.type === 'cal' && m.action === 'vision'));
  assert.ok(!sent.some((m) => m.action === 'status'), 'Vision reads its rows, not the file');
  assert.equal(body[1].hidden, true);
  assert.equal(body[2].hidden, false);
  p2.active(false);
  panel.active(false);
});

test('Vision shows when the board is not detected, the per-leg table Off, the timeline Live, and asks the host to switch', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  v.update({ live: false, busy: false, last: row({ ok: false, why: 'board not detected', e_deg: null, corners: 0, trusted: false }), rows: [], trust_px: 2 });
  assert.match(v.root.textContent, /Board not detected/);
  v.update({ live: false, busy: false, last: row(), rows: [row()], trust_px: 2 });
  assert.match(v.root.textContent, /board seen · 40 corners/);
  assert.match(v.root.textContent, /-0\.200/);
  const off = [...v.root.querySelectorAll("*")].find((n) => n.className === 'cal-vision-off'), live = [...v.root.querySelectorAll("*")].find((n) => n.className?.startsWith('cal-vision-live'));
  assert.equal(off.hidden, false);
  assert.equal(live.hidden, true);
  [...v.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'cal.vision.measure').dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'cal', action: 'vision.measure' });
  const sw = [...v.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'cal.vision.live');
  sw.children[0].dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'cal', action: 'vision.live', on: true });
  v.update({ live: true, busy: true, last: row({ at: 101 }), rows: [row({ at: 101 })], trust_px: 2 });
  assert.equal(off.hidden, true);
  assert.equal(live.hidden, false);
  v.read();
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'cal', action: 'vision', since: 101 }, 'the rows after the last one seen');
});

test('Vision says τ (measured, or not, and why a try failed) and each Live row\'s speed, σ and trust; Measure τ asks the host', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  v.update({ live: true, busy: false, last: null, rows: [], trust_px: 2, tau: { s: 0, sd_s: null, lag: null } });
  assert.match(v.root.textContent, /τ not measured/);
  [...v.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'cal.vision.tau').dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'cal', action: 'vision.tau' });
  v.update({ live: true, busy: false, last: null, rows: [], trust_px: 2, tau: { s: 0, sd_s: null, lag: { ok: false, why: 'constant velocity' } } });
  assert.match(v.root.textContent, /last try: constant velocity/);
  const moving = row({ at: 102, sigma_deg: 0.4, speed_deg_s: 12, tau_known: true, trusted: false });
  v.update({ live: true, busy: false, last: moving, rows: [moving], trust_px: 2, tau: { s: 0.0412, sd_s: 0.0008, lag: { ok: true, n: 180 } } });
  assert.match(v.root.textContent, /τ 41\.2 ± 0\.8 ms · from 180 rows/);
  assert.match(v.root.textContent, /12\.0 °\/s · σ 0\.400° · not trusted: σ 0\.400° > the limit/);
});

test('Vision Follow asks the host to trim from Live (calrun.vision.follow) and says its last correction', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  const btn = [...v.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'calrun.vision.follow');
  btn.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'vision.follow', on: true });
  const follow = { on: true, counts: { applied: 2, used: 12 }, events: [{ at: 100, legs: [2, 4], deg: [3.97, -0.31] }] };
  v.update({ live: true, busy: false, last: null, rows: [], trust_px: 2, follow });
  assert.equal(btn.getAttribute('aria-pressed'), 'true');
  assert.match(v.root.textContent, /Follow on · 2 corrections from 12 trusted rows · last: .* L2 \+3\.97° L4 −0\.31°/);
  btn.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'vision.follow', on: false });
});

test('the Fit button\'s widget follows the fit step', () => {
  const card = jobCard({ send: () => {} });
  const all = [card.root, ...card.root.querySelectorAll("*")];
  const sel = all.find((n) => n.getAttribute?.('aria-label') === 'fit step');
  const fit = all.find((n) => n.getAttribute?.('data-verb') === 'calrun.fit');
  // the options are the fit row's enum (the hello's rows, filled by the card's update): a browser selects only an option that is there
  card.update(null);
  for (const s of ['selfcal', 'baseline', 'lens']) {
    sel.value = s;
    sel.dispatchEvent(new Event('change'));
    assert.equal(fit.getAttribute('data-widget'), `cal-fit-${s}`);
  }
});

test('the run current is a number box that keeps what is typed: 1025 is sent as typed, 3500 is refused by the row bounds (verbMsg, page side) and not sent', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  card.update(STATUS); // the hello's row: the bounds (100..3000) and the default (1000)
  const ma = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === 'run current, mA');
  const set = byWidget(card.root, 'cal-current');
  ma.value = '1025';
  ma.dispatchEvent(new Event('change'));
  set.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'current', ma: 1025 });
  ma.value = '3500';
  ma.dispatchEvent(new Event('change'));
  const before = sent.length;
  set.dispatchEvent(new Event('click'));
  assert.equal(sent.length, before, 'out of range: not sent');
  assert.match(card.root.textContent, /ma.*3000/, 'the page says the bound the host gave');
});

test('a running measurement locks Measure and Calibrate with a reason (kit lock, not a disabled property): a click is not sent', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  const measure = byVerb(v.root, 'cal.vision.measure')[0];
  const apply = byVerb(v.root, 'calrun.vision.apply')[0];
  v.update({ live: false, busy: true, last: null, rows: [], trust_px: 2, progress: null });
  assert.equal(measure.getAttribute('aria-disabled'), 'true');
  assert.equal(apply.getAttribute('aria-disabled'), 'true');
  assert.ok(measure.getAttribute('aria-describedby'), 'the reason is named');
  measure.dispatchEvent(new Event('click'));
  assert.equal(sent.filter((m) => m.action === 'vision.measure').length, 0);
  v.update({ live: false, busy: false, last: null, rows: [], trust_px: 2, progress: null });
  assert.equal(measure.getAttribute('aria-disabled'), null, 'unlocked when the host is idle');
  measure.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'cal', action: 'vision.measure' });
});

// the bare kit controls (a hidden label): the root is the input or select itself, with the caller's class and aria-label, and it sits
// directly in its row; the calibrate.css rules (.cal-row, .cal-unit, .cal-field, .cal-field.num, .cal-field.grow) match it as they matched
// the old raw inputs (git show 532c530d^:web/control/calibrate/job.js): no wrapper element between the row and the control
test('the bare calibrate fields: root is the input or select with its class and aria-label, a direct child of its row', () => {
  const find = (root, label) => [root, ...root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === label);
  const legs = legsCard({ send: () => {}, rev: () => 7 });
  const ma = find(legs.root, 'run current, mA');
  assert.equal(ma.tagName, 'INPUT');
  assert.equal(ma.getAttribute('type'), 'number');
  assert.equal(ma.className, 'cal-field num');
  assert.equal(ma.parentNode.className, 'cal-unit', 'the run current sits in its unit span, no label wrapper');
  const job = jobCard({ send: () => {} });
  const step = find(job.root, 'fit step');
  assert.equal(step.tagName, 'SELECT');
  assert.equal(step.className, 'cal-field');
  assert.equal(step.parentNode.className, 'cal-row');
  const recs = find(job.root, 'recordings');
  assert.equal(recs.tagName, 'INPUT');
  assert.equal(recs.className, 'cal-field grow');
  assert.equal(recs.parentNode.className, 'cal-row');
  const name = find(job.root, 'lens name');
  assert.equal(name.tagName, 'INPUT');
  assert.equal(name.className, 'cal-field grow');
  assert.equal(name.parentNode.className, 'cal-row');
  for (const n of [ma, step, recs, name]) assert.ok(!n.parentNode.tagName || n.parentNode.tagName !== 'LABEL', 'no label.field wrapper');
});

test('an emptied run-current box: the Set of a blank entry sends nothing and says the bounds (100..3000)', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  card.update(STATUS);
  const ma = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === 'run current, mA');
  const set = byWidget(card.root, 'cal-current');
  ma.value = '';
  ma.dispatchEvent(new Event('input')); // emptied, no change yet: the blank is known from the typing
  set.dispatchEvent(new Event('click'));
  assert.equal(sent.filter((m) => m.action === 'current').length, 0, 'Set: not sent');
  assert.match(card.root.textContent, /ma 100\.\.3000/, 'Set: the bounds message');
});

test('an emptied run-current box refills on change (the kit paints the value in effect): the bounds message once, nothing sent, and the Set after it sends the refilled value', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  card.update(STATUS);
  const ma = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === 'run current, mA');
  const set = byWidget(card.root, 'cal-current');
  ma.value = '';
  ma.dispatchEvent(new Event('input'));
  ma.dispatchEvent(new Event('change'));
  assert.equal(ma.value, '1000', 'change: the kit refills the box to the value in effect');
  assert.equal(sent.filter((m) => m.action === 'current').length, 0, 'change: not sent');
  assert.match(card.root.textContent, /ma 100\.\.3000/, 'change: the bounds message');
  ma.dispatchEvent(new Event('blur'));
  assert.equal(sent.filter((m) => m.action === 'current').length, 0, 'blur: not sent');
  set.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'current', ma: 1000 }, 'Set after the refill sends the refilled value');
  assert.equal(sent.filter((m) => m.action === 'current').length, 1, 'one current message in all');
});

test('a blank box, then a retyped 500: Set sends 500', () => {
  const sent = [];
  const card = legsCard({ send: (m) => sent.push(m), rev: () => 7 });
  card.update(STATUS);
  const ma = [card.root, ...card.root.querySelectorAll("*")].find((n) => n.getAttribute?.('aria-label') === 'run current, mA');
  const set = byWidget(card.root, 'cal-current');
  ma.value = '';
  ma.dispatchEvent(new Event('input'));
  ma.dispatchEvent(new Event('change'));
  ma.value = '500';
  ma.dispatchEvent(new Event('input'));
  ma.dispatchEvent(new Event('change'));
  set.dispatchEvent(new Event('click'));
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'current', ma: 500 });
});

// the kit's toggle flips aria-pressed on the press; the card puts the host's state back at once: until the host's reply says otherwise the
// press asks for the opposite of the host's state (on: !following) and the button still shows the host's state
test('Vision Follow: a press shows the host state still (the kit flip is reverted at once) and asks for the opposite of it', () => {
  const sent = [];
  const v = visionCal({ send: (m) => sent.push(m) });
  const btn = [...v.root.querySelectorAll("*")].find((n) => n.getAttribute?.('data-verb') === 'calrun.vision.follow');
  assert.equal(btn.getAttribute('aria-pressed'), 'false');
  btn.dispatchEvent(new Event('click'));
  assert.equal(btn.getAttribute('aria-pressed'), 'false', 'press with the host off: still off');
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'vision.follow', on: true });
  v.update({ live: true, busy: false, last: null, rows: [], trust_px: 2, follow: { on: true, counts: { applied: 0, used: 0 }, events: [] } });
  assert.equal(btn.getAttribute('aria-pressed'), 'true');
  btn.dispatchEvent(new Event('click'));
  assert.equal(btn.getAttribute('aria-pressed'), 'true', 'press with the host on: still on');
  assert.deepEqual(noAsk(sent.at(-1)), { type: 'calrun', action: 'vision.follow', on: false });
});

// the fit step list is the row's enum: a new list of the SAME length (other steps) replaces the options and the Fit tag follows the
// first step. The rows are the hello's: each list is set as a hello would (setVerbs), then the card's update reads it.
test('the fit step list refills when its steps change with the same length: options and the Fit tag follow', async () => {
  const { setVerbs: setRows } = await import('../web/control/verbmsg.js');
  const base = JSON.parse(readFileSync(new URL('./verb_rows.json', import.meta.url), 'utf8'));
  const withSteps = (steps) => base.map((r) => (r.type === 'calrun' && r.action === 'fit'
    ? { ...r, choices: { ...r.choices, step: steps } } : r));
  try {
    const card = jobCard({ send: () => {} });
    const all = () => [card.root, ...card.root.querySelectorAll("*")];
    const sel = () => all().find((n) => n.getAttribute?.('aria-label') === 'fit step');
    const fit = () => all().find((n) => n.getAttribute?.('data-verb') === 'calrun.fit');
    setRows(withSteps(['lens', 'baseline']));
    card.update(null);
    assert.deepEqual(sel().children.map((o) => o.value), ['lens', 'baseline']);
    assert.equal(fit().getAttribute('data-widget'), 'cal-fit-lens');
    setRows(withSteps(['selfcal', 'baseline']));
    card.update(null);
    assert.deepEqual(sel().children.map((o) => o.value), ['selfcal', 'baseline'], 'the same length, other steps: the options follow');
    assert.equal(sel().value, 'selfcal');
    assert.equal(fit().getAttribute('data-widget'), 'cal-fit-selfcal', 'the Fit tag follows the new first step');
  } finally {
    setRows(base);
  }
});

// the legs table (the kit's table): a zero that rounds to 0.00 carries no sign (never −0.00 or +0.00), an unknown value is the dash
test('the legs table: a zero that rounds to 0.00 has no sign; unknown values are the dash, never NaN', () => {
  const card = legsCard({ send: () => {}, rev: () => 7 });
  card.update({ rev: 7, legmap: [1, 2, 3, 4, 5, 6], zero: [-0.001, NaN, 'x', 0.004, null, 0.5], turns: [0.4, -0.2, NaN, 0, 0, 0],
    current_ma: [800, 800, 800, 800, 800, 800] });
  const text = card.root.textContent;
  assert.doesNotMatch(text, /[+−-]0\.00|NaN|undefined|Infinity/);
  assert.match(text, /\+0\.50/);
  assert.equal(card.root.querySelectorAll('td')[1].textContent, '0.00', 'leg 0 zero -0.001 shows 0.00');
});
