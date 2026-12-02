// The Power card from the host's rules (web/control/power.js; frame.power_can, host/powerrules.py): what may run is the
// host's code, its words hello.powerWords; Release takes two presses within ARM_MS (no forced release: no pose guard, 12-01);
// E-stop is never disabled; Reboot a leg per can.reboot.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from './fake_dom.mjs';
import { useVerbRows } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { ARM_MS, powerCard } = await import('../web/control/power.js');
const { createGate } = await import('../web/control/gate/gate.js');
const { cmd } = await import('../web/control/proto/cmd.js');
const { inflight } = await import('../web/control/proto/inflight.js');
const { rowOf } = await import('../web/control/verbmsg.js');
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
// a lock is aria-disabled (the kit's button stays focusable); the reason sits outside the button, so textContent is the label
const locked = (b) => b.getAttribute('aria-disabled') === 'true';
const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
const HELLO = { powerWords: { already_on: 'the drives are on', moving: 'the platform is moving (stop, let it come to rest)' },
  verbs: [{ type: 'power', action: 'reboot' }] };

function card() {
  let t = 0;
  const sent = [];
  const c = powerCard(desk, (m) => sent.push(m), { clock: () => t, later: () => 0 });
  c.hello(HELLO);
  return { c, sent, tick: (ms) => { t += ms; } };
}

test('what may run is the host\'s: a code disables its button and titles it with the host\'s words', () => {
  const { c } = card();
  c.frame(P('on'), ON);
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, 'the drives are on');
  assert.equal(locked(byLabel(c.root, 'Release')), false);
  c.frame(P('fault'), { ...ON, clear: null });
  assert.equal(byLabel(c.root, 'Clear').hidden, false, 'a clear the host would take: Clear in Enable\'s place');
  assert.equal(byLabel(c.root, 'Enable').hidden, true);
});

test('Release: the first press arms, a second within ARM_MS sends once; a late second arms again', () => {
  const { c, sent, tick } = card();
  c.frame(P('on'), ON);
  const rel = byLabel(c.root, 'Release');
  rel.dispatch('click');
  assert.deepEqual(sent, []);
  assert.equal(rel.textContent, 'Confirm release');
  tick(ARM_MS + 1);
  rel.dispatch('click');
  assert.deepEqual(sent, []);
  tick(200);
  rel.dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  assert.equal(rel.textContent, 'releasing…', 'the sending press is busy until the frame shows the drives off (inflight)');
});

test('no Force… on the card: a release has no pose guard to force', () => {
  const { c } = card();
  c.frame(P('on'), { ...ON, release: 'moving' });
  assert.equal(byLabel(c.root, 'Force…'), undefined);
  assert.equal(byLabel(c.root, 'Force release'), undefined);
});

test('E-stop with the link down: pressable, the refusal is shown where it is pressed, nothing is queued (DV8)', () => {
  const sent = [];
  const down = createGate(() => ({ up: false, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const c = powerCard(desk, (m) => { sent.push(m); return false; }, { clock: () => 0, later: () => 0, gate: down });
  c.hello(HELLO);
  c.frame(P('off'), ON);
  const stop = byLabel(c.root, 'E-stop');
  assert.ok(!locked(stop) && !stop.disabled, 'never disabled, whatever the link');
  stop.dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'stop' }], 'the press reaches the send, which refuses it (no link)');
  assert.ok(c.root.all().some((n) => n.textContent === cmd.NOT_CONNECTED), 'the refusal is shown on the card');
  assert.equal(inflight.asking('power.stop'), false, 'nothing is left asking: nothing queued');
});

test('E-stop is never disabled: no frame, any state, any code, any gate', () => {
  const { c, sent } = card();
  const stop = byLabel(c.root, 'E-stop');
  assert.ok(!locked(stop) && !stop.disabled);
  c.frame(P('off'), { ...ON, stop: 'not_on' });
  c.gate('Not connected to the host', 'Not connected to the host');
  assert.ok(!locked(stop) && !stop.disabled);
  stop.dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'stop' }]);
});

test('Reboot: one row per leg the host says may reboot, only on a hub that has the verb', () => {
  const { c, sent } = card();
  c.frame(P('fault'), { ...ON, reboot: { legs: [2, 4] } });
  assert.deepEqual(c.root.querySelectorAll('button').filter((b) => /^Reboot L\d+$/.test(b.textContent)).map((b) => b.textContent), ['Reboot L2', 'Reboot L4']);
  byLabel(c.root, 'Reboot L4').dispatch('click');
  assert.deepEqual(sent, [{ type: 'power', action: 'reboot', leg: 4 }]);
  c.hello({ ...HELLO, verbs: [] });
  c.frame(P('fault'), { ...ON, reboot: { legs: [1] } });
  assert.equal(byLabel(c.root, 'Reboot L1'), undefined, 'the sim has no reboot');
});

test('the page\'s power, lease and script messages are the ones tests/test_playground_emu.py sends the emulated hub', async () => {
  const { readFileSync } = await import('node:fs');
  const { steps } = JSON.parse(readFileSync(new URL('./fixtures/playground_msgs.json', import.meta.url), 'utf8'));
  const want = (pred) => steps.map((s) => s.msg).filter(pred);
  const { c, sent, tick } = card();
  c.frame(P('off'), { ...ON, enable: null });
  byLabel(c.root, 'Enable').dispatch('click');
  byLabel(c.root, 'E-stop').dispatch('click');
  byLabel(c.root, 'Release').dispatch('click'); tick(100); byLabel(c.root, 'Confirm release').dispatch('click');
  assert.deepEqual(sent, want((m) => m.type === 'power'));
  const { makeLease } = await import('../web/control/lease.js');
  const claims = [];
  const l = makeLease({ send: (m) => claims.push(m), visible: () => true, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  l.frame({ lease: { holder: 3, who: 'playground', ttl: 5 } });
  assert.deepEqual(claims, want((m) => m.type === 'claim'));
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const s = [], sc = scriptCard((m) => s.push(m));
  sc.configure({ sway: 'sways' });
  byLabel(sc.root, 'Stop').dispatch('click');
  assert.deepEqual(s, want((m) => m.type === 'stopScript'));
});

test('a lock is never an empty reason: a host word that is empty gives the fixed one (Enable, Release)', () => {
  const { c } = card();
  c.hello({ ...HELLO, powerWords: { already_on: '', moving: '' } });
  c.frame(P('on'), ON);
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, 'not available now');
  c.frame(P('on'), { ...ON, enable: null, release: 'moving' });
  assert.equal(locked(byLabel(c.root, 'Release')), true);
  assert.equal(byLabel(c.root, 'Release').title, 'not available now');
});

test('silent-dead socket: the E-stop is sent (the send says true), nothing answers: the cue shows after the ask wait; a re-press after 250 ms is sent again', async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const sent = [];
  const c = powerCard(desk, (m) => { sent.push(m); return true; }, { clock: () => 0, later: () => 0 });
  c.hello(HELLO);
  c.frame(P('on'), ON);
  const stop = byLabel(c.root, 'E-stop');
  stop.dispatch('click');
  assert.equal(sent.length, 1, 'the first press is sent');
  await sleep(300);
  stop.dispatch('click'); // a deliberate second press, after stopRepeat (250 ms): sent again, not dropped
  assert.equal(sent.length, 2, 'a re-press after 250 ms is sent');
  assert.ok(![c.root, ...c.root.all()].some((n) => n.textContent?.includes('no answer from the host')), 'no cue while the ask runs');
  await sleep(2100);
  assert.ok([c.root, ...c.root.all()].some((n) => n.textContent === 'sent — no answer from the host'), 'the cue shows after the ask wait');
  assert.ok(!locked(stop), 'the E-stop stays pressable (no busy label)');
});

test('silent-dead socket: a Stop on the script card is said after the ask wait (no busy label)', async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const sent = [];
  const card = scriptCard((m) => { sent.push(m); return true; }, createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf })));
  card.configure({});
  card.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatch('click');
  assert.deepEqual(sent, [{ type: 'stopScript' }]);
  await sleep(2100);
  assert.ok(card.root.all().some((n) => n.textContent === 'sent — no answer from the host'), 'the Stop is said unanswered');
});
