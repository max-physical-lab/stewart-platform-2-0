import '../web/control/poseaxes.js'; // this machine's pose axes (hwc/control/axes.js)
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
// The busy controls' ends and their words (ui.js busyAnnounce, web/control/proto/inflight.js endWord): each consumer (the lease's Take control, Run,
// Enable, Release, Reboot) says its start once ("<name>: <text>") and its end once with the outcome of its ask: "done" (the host showed
// it), "refused", or "timed out". Also the script's end: a Run that finishes between two frames (it ran, then no script) is confirmed.
import assert from 'node:assert/strict';
import test, { beforeEach, mock } from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, confirmed, POWER_RIG } from './control_rows.mjs';
import { inflight, endWord } from 'hwc/control/proto/inflight.js';
import { policy } from 'hwc/control/policy.js';
import { refuseByHost } from './host_refusals.mjs';

install();
useVerbRows();
beforeEach(() => inflight.clear());
const { makeLease } = await import('hwc/control/lease.js');
const WHO = 'playground'; // this page's claim name (lease.js makeLease's who, as page.js passes it)
const { scriptCard } = await import('hwc/control/scriptcard.js');
const { powerCard } = await import('hwc/control/power.js');
const { ARM_MS } = await import('hwc/control/ui.js');
const { movePanel } = await import('hwc/control/move.js');
const { cmd } = await import('hwc/control/proto/cmd.js');

const region = () => document.body.children.find((c) => c.getAttribute('role') === 'status');
// the page timers run on node's mocked clock (the busy announce writes each message in a later task): a tick runs them, no wall time
mock.timers.enable({ apis: ['setTimeout'] });
/** the region's text settles on `want` (each message is written in a later task) */
function said(want, ticks = 200) {
  for (let i = 0; (region()?.textContent ?? '') !== want; i++) {
    if (i >= ticks) assert.fail(`the region says "${region()?.textContent ?? ''}", not "${want}"`);
    mock.timers.tick(3);
  }
}
const byText = (root, t) => root.querySelectorAll('button').find((b) => b.textContent === t);
const byVerb = (root, v) => root.querySelectorAll('button').find((b) => b.getAttribute('data-verb') === v);
const click = (b) => b.dispatchEvent(new Event('click'));
const busy = (b) => b.getAttribute('aria-busy') === 'true';
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const live = (state, can) => ({ host: { power: P(state) }, power_can: can });
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
const HELLO = { powerWords: {}, verbs: [{ type: 'power', action: 'reboot' }] };
const OUTCOMES = ['shown', 'refused', 'timeout'];

// ---- endWord: the words of the command that just ended
test('endWord: done for a shown command, refused, timed out; the most recent of several keys; done when nothing asked', () => {
  assert.equal(endWord('script'), 'done', 'no entry: done');
  inflight.begin('script', { name: 'a' });
  inflight.resolve('script', 'shown');
  assert.equal(endWord('script'), 'done');
  inflight.begin('script', { name: 'a' });
  inflight.refuse('script', null, inflight.get('script').ask);
  assert.equal(endWord('script'), 'refused');
  inflight.begin('script', { name: 'a' });
  inflight.resolve('script', 'timeout');
  assert.equal(endWord('script'), 'timed out');
  inflight.begin('claim.take', { you: 3 });
  inflight.resolve('claim.take', 'shown');
  assert.equal(endWord('claim', 'claim.take'), 'done', 'the later of the two keys');
});

// ---- the script: a Run that finishes between two frames is confirmed
test('script: a run that ran and is gone from the next frame (it finished between two frames) confirms the Run; a planning frame before the run does not', () => {
  inflight.begin('script', { name: 'routine', routine: 'sway' });
  inflight.frame({ host: { script: null, certifying: { stage: 'certify', percent: 40 } } });
  assert.equal(inflight.asking('script'), true, 'planning, no run yet: still asking');
  inflight.frame({ host: { script: { name: 'routine', elapsed: 5, T: 5 } } });
  assert.equal(inflight.asking('script'), true, 'at its end, not yet shown as one run ended');
  inflight.frame({ host: { script: null } });
  assert.equal(inflight.get('script').state, 'shown', 'it ran, and no script now: shown');
});

test('script: a run whose frame shows elapsed at its end (no script on the next frame) is shown too', () => {
  inflight.begin('script', { name: 'routine', routine: 'sway' });
  inflight.frame({ host: { script: { name: 'routine', elapsed: 5, T: 5 } } });
  inflight.frame({ host: { script: null } });
  assert.equal(inflight.get('script').state, 'shown');
});

test('script: another script\'s frame does not confirm the Run, and a null script with no run is not a confirmation', () => {
  inflight.begin('script', { name: 'routine', routine: 'sway' });
  inflight.frame({ host: { script: { name: 'other', elapsed: 1, T: 5 } } });
  inflight.frame({ host: { script: null } });
  assert.equal(inflight.asking('script'), true, 'the other script ran; the frame after it has no run of ours: a run of ours never showed');
});

// ---- the consumers: start and end words for each outcome
for (const outcome of OUTCOMES) {
  test(`Take control (lease): start "Taking…", end "${outcome}"`, async () => {
    let t = 0;
    const l = makeLease({ who: 'playground', send: () => {}, clock: () => t, every: () => 0 });
    document.body.append(l.root); // the page's control is on the page (a removed one is not announced)
    l.hello({ you: 3, leaseRenewS: 1 });
    const take = l.root.querySelector('button');
    l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
    click(take); t += 100; click(take); // the second press within ARM_MS sends
    assert.equal(busy(take), true);
    said('Take control: Taking…');
    if (outcome === 'shown') { confirmed({ lease: { holder: 3, who: null, ttl: 4 } }); l.frame({ lease: { holder: 3, who: null, ttl: 4 } }); }
    if (outcome === 'refused') refuseByHost({ type: 'claim', action: 'take' });
    if (outcome === 'timeout') inflight.resolve('claim.take', 'timeout');
    said(`Take control ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
    assert.equal(busy(take), false);
    assert.equal(WHO, 'playground');
  });

  test(`Run (script): start "Starting…", end "${outcome}"`, async () => {
    const c = scriptCard(() => {}, undefined, laneFor());
    document.body.append(c.root);
    c.routines([{ name: 'sway', duration_us: 5e6 }]);
    const run = byVerb(c.root, 'script');
    click(run);
    assert.equal(busy(run), true);
    said('Run: Starting…');
    if (outcome === 'shown') { confirmed({ host: { script: { name: 'routine', elapsed: 0, T: 5 } } }); confirmed({ host: { script: null } }); }
    if (outcome === 'refused') inflight.refuse('script', null, inflight.get('script').ask);
    if (outcome === 'timeout') inflight.resolve('script', 'timeout');
    said(`Run ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
    assert.equal(busy(run), false);
  });

  test(`Enable (power): start "Enabling…", end "${outcome}"`, async () => {
    let t = 0;
    const sent = [];
    const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, (m) => sent.push(m), { ...POWER_RIG, clock: () => t, later: () => 0 });
    c.hello(HELLO);
    c.frame(live('off', { ...ON, enable: null }));
    const en = byText(c.root, 'Enable');
    click(en);
    assert.equal(busy(en), true);
    said('Enable: Enabling…');
    if (outcome === 'shown') { confirmed({ host: { power: { state: 'enabling' } } }); c.frame(live('enabling', ON)); }
    if (outcome === 'refused') refuseByHost({ type: 'power', action: 'enable' });
    if (outcome === 'timeout') inflight.resolve('power.enable', 'timeout');
    said(`Enable ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
  });

  test(`Release (power): start "Releasing…", end "${outcome}"`, async () => {
    let t = 0;
    const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, () => {}, { ...POWER_RIG, clock: () => t, later: () => 0 });
    c.hello(HELLO);
    c.frame(live('on', ON));
    const rel = byText(c.root, 'Release');
    click(rel); t += 100; click(rel);
    assert.equal(busy(rel), true);
    said('Release: Releasing…');
    if (outcome === 'shown') { confirmed({ host: { power: { state: 'off' } } }); c.frame(live('off', ON)); }
    if (outcome === 'refused') refuseByHost({ type: 'power', action: 'release' });
    if (outcome === 'timeout') inflight.resolve('power.release', 'timeout');
    said(`Release ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
  });
}

test('Take control of a lapsed lease (its key is claim, not claim.take): the end is refused, named by the key it asked', async () => {
  const l = makeLease({ who: 'playground', send: () => {}, clock: () => 0, every: () => 0 });
  document.body.append(l.root); // the page's control is on the page (a removed one is not announced)
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame(confirmed({ lease: { holder: 7, who: 'bench', ttl: 0 } }));
  take.dispatchEvent(new Event('click'));
  assert.equal(busy(take), true, 'the one press of a lapsed lease asks (claim)');
  said('Take control: Taking…');
  inflight.refuse('claim', null, inflight.get('claim').ask);
  said('Take control refused');
});

// ---- Go across a new connection (#2024): the card is cancelled by the hello; only a Go the host refused is said refused
const PLAN = { T: 1.25, binding: { kind: 'speed', leg: 2 }, job: 'boot-7' };
/** the Move card on the page, its Go sent; `asked`: the jobs it looked up, `line`: the window's status line as [words, tone] */
function moveCard() {
  const asked = [], heard = [], at = { line: ['', ''] };
  const p = movePanel({ reason: laneFor(), running: () => true, getTarget: () => [1, 2, 3, 0, 0, 0],
    go: (target, speed) => cmd.run(() => {}, 'move', null, { target, speed }),
    look: (job) => cmd.run(() => asked.push(job), 'job', null, { job }), tell: (text, tone) => { at.line = [text, tone]; } });
  const go = p.tail[1];
  document.body.append(go);
  click(go);
  said('Go: Planning…');
  return { p, go, asked, heard, line: () => at.line,
    /** what the page's region says from now on, every message once */
    listen() { for (let i = 0; i < 200; i++) { const t = region()?.textContent; if (t && heard.at(-1) !== t) heard.push(t); mock.timers.tick(3); } return heard; } };
}
const NOT_KNOWN = 'Last move: not known how it ended';
// a record as the hub writes it: target and the measured pose are 3 mm apart in x, 1° in yaw
const ended = (outcome, last = {}, rest = {}) => ({ status: 'ended', outcome, target: [0, 0, 0, 0, 0, 0],
  evidence: [{ pose: [3, 0, 0, 0, 0, 1], ...last }], ...rest });

test('Go answered and moving, then a new connection: not said refused; the record it asks for says how it ended', () => {
  for (const [record, want] of [
    [{ status: 'unknown' }, [NOT_KNOWN, 'bad']], [ended('done'), ['Last move arrived', 'ok']],
    [ended('short'), ['Last move did not arrive: 3.0 mm, 1.0° off', 'bad']],
    [ended('short', {}, { stopped: true }), ['Last move did not arrive: stopped', 'bad']],
    [ended('dropped', { why: 'the daemon refused it' }), ['Last move did not arrive: the daemon refused it', 'bad']],
    [ended('stale', { pose: undefined }), ['Last move did not arrive: position not known', 'bad']],
    [{ status: 'not_sent' }, ['Last move was refused', 'bad']]]) {
    const c = moveCard();
    c.p.planned(PLAN);
    c.p.progress({ progress: 0.26 }, null);
    inflight.clear();
    c.p.cancel(); // the hello sets the mode anew (web/control/state/modeController.js)
    c.p.hello();
    assert.equal(busy(c.go), false, 'Go is free again');
    assert.deepEqual(c.asked, ['boot-7'], 'the record is asked for by the id the planned reply gave');
    assert.deepEqual(c.line(), [NOT_KNOWN, 'warn'], 'until it answers');
    c.p.record({ job: 'boot-6', ...ended('done') }); // an earlier Go's answer is not this one's
    c.p.record({ job: 'boot-7', ...record });
    assert.deepEqual(c.line(), want);
    assert.ok(!c.listen().includes('Go refused'), `said: ${c.heard}`);
  }
});

test('Go cut off before the host answered: it has no id to ask for, so how it ended is not known; never refused', () => {
  const c = moveCard();
  inflight.down('link down');
  inflight.clear();
  c.p.cancel();
  c.p.hello();
  assert.equal(c.asked.length, 0);
  assert.deepEqual(c.line(), [NOT_KNOWN, 'bad']);
  assert.ok(!c.listen().includes('Go refused'), `said: ${c.heard}`);
});

test('short, seen to its end on the page: asked once no move is shown, not again while unanswered, again while it says running', () => {
  const c = moveCard();
  c.p.planned(PLAN);
  inflight.reply('move');
  c.p.progress({ progress: 0.8 }, null);
  c.p.progress(null, null);
  c.p.progress(null, null);
  assert.equal(c.asked.length, 1);
  inflight.reply('job');
  c.p.record({ job: 'boot-7', status: 'running' });
  c.p.progress(null, null);
  assert.equal(c.asked.length, 2);
  c.p.record({ job: 'boot-7', ...ended('short') });
  assert.deepEqual(c.line(), ['Last move did not arrive: 3.0 mm, 1.0° off', 'bad']);
});

test('a refused ask leaves it not known and is not asked again; the next Go, or another mode, takes the words away', () => {
  const c = moveCard();
  c.p.planned(PLAN);
  c.p.cancel();
  c.p.hello();
  inflight.refuse('job', null, inflight.get('job').ask);
  assert.deepEqual(c.line(), [NOT_KNOWN, 'bad']);
  c.p.progress(null, null);
  assert.equal(c.asked.length, 1);
  c.p.cancel();
  assert.deepEqual(c.line(), ['', '']);
  c.p.hello();
  assert.deepEqual([c.line(), c.asked.length], [['', ''], 1], 'nothing open: nothing said, nothing asked');
});

test('the line drops again before the record came: asked for again, and its answer is still said', () => {
  const c = moveCard();
  c.p.planned(PLAN);
  for (let i = 0; i < 2; i++) {
    inflight.clear(); // the hello's: the old line's ask is never answered
    c.p.cancel();
    c.p.hello();
    assert.deepEqual(c.line(), [NOT_KNOWN, 'warn']);
  }
  assert.equal(c.asked.length, 2);
  c.p.record({ job: 'boot-7', ...ended('done') });
  assert.deepEqual(c.line(), ['Last move arrived', 'ok']);
});

test('the next Go pressed before the record came: the record is no longer said, nor taken for the new Go', () => {
  const c = moveCard();
  c.p.planned(PLAN);
  c.p.cancel();
  c.p.hello();
  click(c.go);
  for (const record of [ended('done'), { status: 'running' }]) c.p.record({ job: 'boot-7', ...record });
  assert.deepEqual(c.line(), ['', '']);
  c.p.progress(null, null);
  assert.match(c.p.notes[0].textContent, /Planning/, 'the new Go is still being planned');
});

test('controls: a Go whose record was said and one the host refused are not asked for again after a new connection', () => {
  const done = moveCard();
  done.p.planned(PLAN);
  inflight.reply('move');
  done.p.progress({ progress: 0.5 }, null);
  done.p.progress(null, null);
  said('Go done');
  done.p.record({ job: 'boot-7', ...ended('done') });
  done.p.cancel();
  done.p.hello();
  const no = moveCard();
  no.p.failed('Out of reach');
  said('Go refused');
  no.p.cancel();
  no.p.hello();
  assert.deepEqual([done.asked.length, no.asked.length, done.line(), no.line()], [1, 0, ['', ''], ['', '']]);
});
