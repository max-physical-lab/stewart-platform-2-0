import { laneFor } from './control_lane.mjs';
// The busy controls' ends and their words (ui.js busyAnnounce, web/control/proto/inflight.js endWord): each consumer (the lease's Take control, Run,
// Enable, Release, Reboot) says its start once ("<name>: <text>") and its end once with the outcome of its ask: "done" (the host showed
// it), "refused", or "timed out". Also the script's end: a Run that finishes between two frames (it ran, then no script) is confirmed.
import assert from 'node:assert/strict';
import test, { beforeEach, mock } from 'node:test';
import { install } from './dom.mjs';
import { useVerbRows, confirmed } from './control_rows.mjs';
import { inflight, endWord } from '../web/control/proto/inflight.js';
import { policy } from '../web/control/policy.js';
import { refuseByHost } from './host_refusals.mjs';

install();
useVerbRows();
beforeEach(() => inflight.clear());
const { makeLease, WHO } = await import('../web/control/lease.js');
const { scriptCard } = await import('../web/control/scriptcard.js');
const { powerCard } = await import('../web/control/power.js');
const { ARM_MS } = await import('../web/control/ui.js');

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
  inflight.refuse('script', null, {}, inflight.get('script').ask);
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
  test(`Take control (lease): start "taking…", end "${outcome}"`, async () => {
    let t = 0;
    const l = makeLease({ send: () => {}, clock: () => t, every: () => 0 });
    document.body.append(l.root); // the page's control is on the page (a removed one is not announced)
    l.hello({ you: 3, leaseRenewS: 1 });
    const take = l.root.querySelector('button');
    l.frame({ lease: { holder: 7, who: 'bench', ttl: 4 } });
    click(take); t += 100; click(take); // the second press within ARM_MS sends
    assert.equal(busy(take), true);
    said('Take control: taking…');
    if (outcome === 'shown') { confirmed({ lease: { holder: 3, who: null, ttl: 4 } }); l.frame({ lease: { holder: 3, who: null, ttl: 4 } }); }
    if (outcome === 'refused') refuseByHost({ type: 'claim', action: 'take' });
    if (outcome === 'timeout') inflight.resolve('claim.take', 'timeout');
    said(`Take control ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
    assert.equal(busy(take), false);
    assert.equal(WHO, 'playground');
  });

  test(`Run (script): start "planning…", end "${outcome}"`, async () => {
    const c = scriptCard(() => {}, undefined, laneFor());
    document.body.append(c.root);
    c.routines([{ name: 'sway', duration_us: 5e6 }]);
    const run = byVerb(c.root, 'script');
    click(run);
    assert.equal(busy(run), true);
    said('Run: planning…');
    if (outcome === 'shown') { confirmed({ host: { script: { name: 'routine', elapsed: 0, T: 5 } } }); confirmed({ host: { script: null } }); }
    if (outcome === 'refused') inflight.refuse('script', null, {}, inflight.get('script').ask);
    if (outcome === 'timeout') inflight.resolve('script', 'timeout');
    said(`Run ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
    assert.equal(busy(run), false);
  });

  test(`Enable (power): start "enabling…", end "${outcome}"`, async () => {
    let t = 0;
    const sent = [];
    const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, (m) => sent.push(m), { clock: () => t, later: () => 0 });
    c.hello(HELLO);
    c.frame(P('off'), { ...ON, enable: null });
    const en = byText(c.root, 'Enable');
    click(en);
    assert.equal(busy(en), true);
    said('Enable: enabling…');
    if (outcome === 'shown') { confirmed({ host: { power: { state: 'enabling' } } }); c.frame(P('enabling'), ON); }
    if (outcome === 'refused') refuseByHost({ type: 'power', action: 'enable' });
    if (outcome === 'timeout') inflight.resolve('power.enable', 'timeout');
    said(`Enable ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
  });

  test(`Release (power): start "releasing…", end "${outcome}"`, async () => {
    let t = 0;
    const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, () => {}, { clock: () => t, later: () => 0 });
    c.hello(HELLO);
    c.frame(P('on'), ON);
    const rel = byText(c.root, 'Release');
    click(rel); t += 100; click(rel);
    assert.equal(busy(rel), true);
    said('Release: releasing…');
    if (outcome === 'shown') { confirmed({ host: { power: { state: 'off' } } }); c.frame(P('off'), ON); }
    if (outcome === 'refused') refuseByHost({ type: 'power', action: 'release' });
    if (outcome === 'timeout') inflight.resolve('power.release', 'timeout');
    said(`Release ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
  });

  test(`Reboot (power): start "rebooting…", end "${outcome}"`, async () => {
    let t = 0;
    const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, () => {}, { clock: () => t, later: () => 0 });
    c.hello(HELLO);
    const can = { ...ON, reboot: { legs: [1, 2] } };
    c.frame(P('off'), can);
    const b1 = byText(c.root, 'Reboot L1');
    click(b1);
    assert.equal(busy(b1), true);
    said('Reboot L1: rebooting…');
    if (outcome === 'shown') { confirmed({ power_can: { reboot: { legs: [2] } } }); c.frame(P('off'), { ...can, reboot: { legs: [2] } }); }
    if (outcome === 'refused') refuseByHost({ type: 'power', action: 'reboot', leg: 1 });
    if (outcome === 'timeout') inflight.resolve('power.reboot.1', 'timeout'); // the leg's own ask
    said(`Reboot L1 ${outcome === 'timeout' ? 'timed out' : outcome === 'shown' ? 'done' : 'refused'}`);
  });
}

test('Take control of a lapsed lease (its key is claim, not claim.take): the end is refused, named by the key it asked', async () => {
  const l = makeLease({ send: () => {}, clock: () => 0, every: () => 0 });
  document.body.append(l.root); // the page's control is on the page (a removed one is not announced)
  l.hello({ you: 3, leaseRenewS: 1 });
  const take = l.root.querySelector('button');
  l.frame(confirmed({ lease: { holder: 7, who: 'bench', ttl: 0 } }));
  take.dispatchEvent(new Event('click'));
  assert.equal(busy(take), true, 'the one press of a lapsed lease asks (claim)');
  said('Take control: taking…');
  inflight.refuse('claim', null, {}, inflight.get('claim').ask);
  said('Take control refused');
});

test('a leg still asking keeps its button when the list of legs changes: the same node stays busy (no second start, focus kept)', async () => {
  let t = 0;
  const c = powerCard({ add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); document.body.append(root); return { root }; } }, () => {}, { clock: () => t, later: () => 0 });
  c.hello(HELLO);
  c.frame(P('off'), { ...ON, reboot: { legs: [1, 2] } });
  const b2 = byText(c.root, 'Reboot L2');
  click(b2);
  said('Reboot L2: rebooting…');
  c.frame(P('off'), { ...ON, reboot: { legs: [1, 2, 3] } }); // a leg joins the list while leg 2 still asks
  assert.ok(c.root.querySelectorAll('button').includes(b2), 'the same node: its focus and its busy wait stay (its label is busy text now)');
  assert.equal(busy(b2), true, 'still busy');
  assert.ok(byText(c.root, 'Reboot L3'), 'the new leg has its button');
  inflight.resolve('power.reboot.2', 'timeout');
  said('Reboot L2 timed out');
  assert.equal(b2.textContent, 'Reboot L2', 'its label is back');
});

