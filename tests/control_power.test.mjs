import { POWER_RIG } from './control_rows.mjs';
// The Machine window's power rows from the host's rules (web/control/power.js; frame.power_can, host/safety/powerrules.py): what may run is the
// host's code, its words hello.powerWords; Release takes two presses within ARM_MS (no forced release: no pose guard, 12-01);
// E-stop is never disabled. Its alarms and Calibrate: control_recovery.test.mjs.
import { HELLO, ON, P, byLabel, card, desk, liveFrame, locked, powerCard, withoutAsk } from './control_power_card.mjs';
import { reasonSlot } from 'hwc/control/notice/index.js';
const laneFor = (rank = 0) => reasonSlot().lane(rank, { visible: () => true }); // was tests/control_lane.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { fakeClock } from './control_fakes.mjs';

const { policy } = await import('hwc/control/policy.js');
const { ARM_MS } = await import('hwc/control/power.js');
const { createGate } = await import('hwc/control/gate/gate.js');
const { cmd } = await import('hwc/control/proto/cmd.js');
const { inflight } = await import('hwc/control/proto/inflight.js');
const { STOP_UNANSWERED } = await import('hwc/control/proto/confirm.js');
// the cue names its kind (stopcue.js): the E-stop's, the Script Stop's
const CUE = (kind) => `${kind}: ${STOP_UNANSWERED}`;
const CUE_NOT_SENT = 'E-stop not sent';
const { rowOf } = await import('hwc/control/verbmsg.js');
const { setWords } = await import('hwc/control/hostwords.js');

test('what may run is the host\'s: a code disables its button and titles it with the host\'s words', () => {
  const { c } = card();
  c.frame(liveFrame(P('on'), ON));
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, 'the drives are on');
  assert.equal(locked(byLabel(c.root, 'Release')), false);
  c.frame(liveFrame(P('fault'), { ...ON, clear: null }));
  assert.equal(byLabel(c.root, 'Clear').hidden, false, 'a clear the host would take: Clear in Enable\'s place');
  assert.equal(byLabel(c.root, 'Resume').hidden, true);
});

test('Release: the first press arms, a second within ARM_MS sends once; a late second arms again', () => {
  const { c, sent, tick } = card();
  c.frame(liveFrame(P('on'), ON));
  const rel = byLabel(c.root, 'Release');
  rel.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, []);
  assert.equal(rel.textContent, 'Sure?');
  tick(ARM_MS + 1);
  rel.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, []);
  tick(200);
  rel.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'power', action: 'release' }]);
  assert.equal(rel.textContent, 'Releasing…', 'the sending press is busy until the frame shows the drives off (inflight)');
});

test('Release stays locked through the instants a routine rests as it turns round, and opens once the cranks have rested', () => {
  const { c, tick } = card();
  const rel = byLabel(c.root, 'Release'), at = (ms, release) => { tick(ms); c.frame(liveFrame(P('on'), { ...ON, release })); return locked(rel); };
  assert.equal(at(0, 'moving'), true);
  assert.equal(at(50, null), true, 'an instant of rest');
  assert.equal(rel.title, 'the platform is moving (stop, let it come to rest)');
  assert.equal(at(50, 'moving'), true);
  assert.equal(at(policy.release.rest - 1, null), true);
  assert.equal(at(1, null), false);
});

test('no Force… on the card: a release has no pose guard to force', () => {
  const { c } = card();
  c.frame(liveFrame(P('on'), { ...ON, release: 'moving' }));
  assert.equal(byLabel(c.root, 'Force…'), undefined);
  assert.equal(byLabel(c.root, 'Force release'), undefined);
});

test('E-stop with the link down: pressable, the refusal is shown where it is pressed, nothing is queued (DV8)', () => {
  const sent = [];
  const down = createGate(() => ({ up: false, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const c = powerCard(desk, (m) => { sent.push(withoutAsk(m)); return false; }, { ...POWER_RIG, clock: () => 0, later: () => 0, gate: down });
  c.hello(HELLO);
  c.frame(liveFrame(P('off'), ON));
  const stop = byLabel(c.root, 'E-stop');
  assert.ok(!locked(stop) && !stop.disabled, 'never disabled, whatever the link');
  stop.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'power', action: 'stop' }], 'the press reaches the send, which refuses it (no link)');
  assert.ok(c.root.querySelectorAll("*").some((n) => n.textContent === CUE_NOT_SENT), 'the cue says it on the card, once (the sticky cue is the announcement)');
  assert.equal(c.root.querySelectorAll("*").filter((n) => n.textContent === cmd.NOT_CONNECTED).length, 0, 'no card line repeats the link-down refusal');
  assert.equal(inflight.asking('power.stop'), false, 'nothing is left asking: nothing queued');
});

test('E-stop is never disabled: no frame, any state, any code, any gate', () => {
  const { c, sent } = card();
  const stop = byLabel(c.root, 'E-stop');
  assert.ok(!locked(stop) && !stop.disabled);
  c.frame(liveFrame(P('off'), { ...ON, stop: 'not_on' }));
  c.gate('Not connected to the host', 'Not connected to the host');
  assert.ok(!locked(stop) && !stop.disabled);
  stop.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'power', action: 'stop' }]);
});

test('the page\'s power, lease and script messages are the ones tests/test_playground_emu.py sends the emulated hub', async () => {
  const { readFileSync } = await import('node:fs');
  const { steps } = JSON.parse(readFileSync(new URL('./fixtures/playground_msgs.json', import.meta.url), 'utf8'));
  const want = (pred) => steps.map((s) => s.msg).filter(pred);
  const { c, sent, tick } = card();
  c.frame(liveFrame(P('off'), { ...ON, enable: null }));
  byLabel(c.root, 'Enable').dispatchEvent(new Event('click'));
  byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
  byLabel(c.root, 'Release').dispatchEvent(new Event('click')); tick(100); byLabel(c.root, 'Sure?').dispatchEvent(new Event('click'));
  assert.deepEqual(sent.map(withoutAsk), want((m) => m.type === 'power'));
  const { makeLease } = await import('hwc/control/lease.js');
  const claims = [];
  const l = makeLease({ who: 'playground', send: (m) => claims.push(withoutAsk(m)), visible: () => true, every: () => 0 });
  l.hello({ you: 3, leaseRenewS: 1 });
  l.frame({ lease: { holder: 3, who: 'playground', ttl: 5 } });
  assert.deepEqual(claims.map(withoutAsk), want((m) => m.type === 'claim'));
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const s = [], sc = scriptCard((m) => s.push(withoutAsk(m)), undefined, laneFor());
  sc.routines([{ name: 'sway', duration_us: 5e6 }]);
  byLabel(sc.root, 'Stop').dispatchEvent(new Event('click'));
  assert.deepEqual(s, want((m) => m.type === 'stopScript'));
});

test('a lock is never an empty reason: a host word that is empty gives the fixed one (Enable, Release)', () => {
  const { c } = card();
  setWords({ powerWords: { already_on: '', moving: '' } });
  c.hello(HELLO);
  c.frame(liveFrame(P('on'), ON));
  assert.equal(locked(byLabel(c.root, 'Enable')), true);
  assert.equal(byLabel(c.root, 'Enable').title, 'Not possible now');
  c.frame(liveFrame(P('on'), { ...ON, enable: null, release: 'moving' }));
  assert.equal(locked(byLabel(c.root, 'Release')), true);
  assert.equal(byLabel(c.root, 'Release').title, 'Not possible now');
});

test('silent-dead socket: the E-stop is sent (the send says true), nothing answers: the cue shows after the ask wait; a re-press after 250 ms is sent again', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const sent = [];
    const c = powerCard(desk, (m) => { sent.push(withoutAsk(m)); return true; }, { ...POWER_RIG, clock: () => 0, later: () => 0 });
    c.hello(HELLO);
    c.frame(liveFrame(P('on'), ON));
    const stop = byLabel(c.root, 'E-stop');
    stop.dispatchEvent(new Event('click'));
    assert.equal(sent.length, 1, 'the first press is sent');
    fk.advance(300);
    stop.dispatchEvent(new Event('click')); // a deliberate second press, after stopRepeat (250 ms): sent again, not dropped
    assert.equal(sent.length, 2, 'a re-press after 250 ms is sent');
    assert.ok(![c.root, ...c.root.querySelectorAll("*")].some((n) => n.textContent?.includes('no answer from the host')), 'no cue while the ask runs');
    fk.advance(2100);
    assert.ok([c.root, ...c.root.querySelectorAll("*")].some((n) => n.textContent === CUE('E-stop')), 'the cue shows after the ask wait');
    assert.ok(!locked(stop), 'the E-stop stays pressable (no busy label)');
  } finally { restore(); }
});

test('silent-dead socket: a Stop on the script card is said after the ask wait (no busy label)', async () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const sent = [];
  const { c: cueArea } = card(); // the Power window says the cue (stopcue.js)
  const sc = scriptCard((m) => { sent.push(withoutAsk(m)); return true; }, createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf })), laneFor());
  sc.routines([]);
  sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'stopScript' }]);
  fk.advance(2100);
  assert.ok(cueArea.root.querySelectorAll("*").some((n) => n.textContent === CUE('Stop')), 'the Stop is said unanswered (in the Power window)');
  } finally { restore(); }
});

// a clock the test moves by hand (the store's waits): a timer fires when the clock passes its time
// the assertive nodes (role=alert) of a card, and the text they say
const alertText = (root) => [root, ...root.querySelectorAll("*")].filter((n) => n.getAttribute?.('role') === 'alert').map((n) => n.textContent).join('');
const frameOf = (state) => liveFrame(P(state));

test('E-stop: a stopped frame cannot confirm it; its own board reply confirms it', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c, sent } = card();
    c.frame(liveFrame(P('on'), ON));
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    assert.deepEqual(sent, [{ type: 'power', action: 'stop' }]);
    fk.advance(100);
    const f = frameOf('stopped');
    inflight.arrive(f); inflight.frame(f); c.frame(liveFrame(P('stopped'), ON));
    assert.equal(inflight.get('power.stop').state, 'asking');
    inflight.reply('power.stop', inflight.get('power.stop').ask);
    fk.advance(2500);
    assert.equal(inflight.get('power.stop').state, 'shown');
    assert.equal(alertText(c.root), '', 'a successful E-stop is not said unanswered');
  } finally { restore(); }
});

test('E-stop: the timeout cue stays through a stopped frame until its matching reply', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c } = card();
    c.frame(liveFrame(P('on'), ON));
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(c.root), CUE('E-stop'), 'the cue is in an role=alert node');
    const polite = [c.root, ...c.root.querySelectorAll("*")].filter((n) => n.nodeType !== 3 && n.getAttribute?.('role') !== 'alert' && n.textContent === CUE('E-stop'));
    assert.deepEqual(polite, [], 'the polite status line never carries it');
    const f = frameOf('stopped');
    inflight.arrive(f); inflight.frame(f); c.frame(liveFrame(P('stopped'), ON));
    assert.equal(inflight.get('power.stop').state, 'timeout', 'a late frame is not the board reply');
    assert.equal(alertText(c.root), CUE('E-stop'));
    inflight.reply('power.stop', inflight.get('power.stop').ask);
    assert.equal(alertText(c.root), '', 'the matching late reply clears the cue');
  } finally { restore(); }
});

test('E-stop: a frame received before the press confirms nothing (its stamp is not after the press); the dead socket still shows the cue', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c } = card();
    c.frame(liveFrame(P('on'), ON));
    const pre = frameOf('stopped');
    inflight.arrive(pre); // received before the press, handed on after it (playout holds frames)
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    fk.advance(100);
    inflight.frame(pre);
    assert.equal(inflight.get('power.stop').state, 'asking', 'a pre-press frame does not confirm the press');
    fk.advance(2500);
    assert.equal(alertText(c.root), CUE('E-stop'), 'the dead socket: the cue');
  } finally { restore(); }
});

test('Stop on the script card: a frame showing nothing running and nothing certifying confirms it (no cue); a dead socket is said in its own assertive node', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: cueArea } = card(); // the Power window: the stop cues are said there (stopcue.js), whatever mode the script card is in
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sent = [];
    const sc = scriptCard((m) => { sent.push(withoutAsk(m)); return true; }, gate, laneFor());
    sc.routines([]);
    const stop = () => sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop');
    stop().dispatchEvent(new Event('click'));
    fk.advance(100);
    const f = { host: { script: null, certifying: null } };
    inflight.arrive(f); inflight.frame(f); sc.frame(f);
    fk.advance(2500);
    assert.equal(alertText(sc.root), '', 'a confirmed Stop is not said unanswered');
    stop().dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(cueArea.root), CUE('Stop'), 'the dead socket: the cue, in the assertive node');
  } finally { restore(); }
});

test('Stop during planning: a frame still showing the cancelled certification keeps the Stop waiting (no cue at the ask wait); the frame with the certification gone confirms it', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: cueArea } = card(); // the Power window: the stop cues are said there (stopcue.js), whatever mode the script card is in
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sc = scriptCard(() => true, gate, laneFor());
    sc.routines([]);
    sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
    fk.advance(100);
    const winding = { host: { script: null, certifying: { kind: 'script', name: 'sway', stage: 'checking', percent: 40 } } };
    inflight.arrive(winding); inflight.frame(winding); sc.frame(winding);
    fk.advance(2500);
    assert.equal(inflight.get('stopScript').state, 'asking', 'the cancelled certification is still winding down: the Stop waits');
    assert.equal(alertText(sc.root), '', 'no cue while the wind-down runs');
    const done = { host: { script: null, certifying: null } };
    fk.advance(100);
    inflight.arrive(done); inflight.frame(done); sc.frame(done);
    assert.equal(inflight.get('stopScript').state, 'shown');
    fk.advance(200000);
    assert.equal(alertText(sc.root), '', 'and no cue later');
  } finally { restore(); }
});

test('Stop during planning that never clears: the cue shows at the planning wait, not at the ask wait', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: cueArea } = card(); // the Power window: the stop cues are said there (stopcue.js), whatever mode the script card is in
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sc = scriptCard(() => true, gate, laneFor());
    sc.routines([]);
    sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
    fk.advance(100);
    const winding = { host: { script: null, certifying: { kind: 'script', name: 'sway', stage: 'checking', percent: 40 } } };
    inflight.arrive(winding); inflight.frame(winding);
    fk.advance(2500);
    assert.equal(alertText(sc.root), '', 'the ask wait is not the end of a wind-down');
    fk.advance(120000 - 2600 - 1);
    assert.equal(alertText(sc.root), '', 'one ms short of the planning wait from the press: no cue');
    fk.advance(2);
    assert.equal(alertText(cueArea.root), CUE('Stop'), 'the planning wait from the press: the cue');
  } finally { restore(); }
});

test('Calibrate is locked by the gate while another page has control, and sends nothing; the machine being on does not lock it (it recovers from any pose)', () => {
  const card_ = (lead) => {
    const gate = createGate(() => ({ up: true, paused: false, lead, readiness: null, state: 'on', off: false, row: rowOf }));
    const sent = [];
    const c = powerCard(desk, (m) => sent.push(withoutAsk(m)), { ...POWER_RIG, clock: () => 0, later: () => 0, gate });
    c.hello(HELLO);
    c.frame(liveFrame(P('on')));
    return { c, sent, calibrate: byLabel(c.root, 'Calibrate') };
  };
  const { c, sent, calibrate } = card_('another page');
  assert.equal(locked(calibrate), true, 'locked by the lease at creation');
  c.gate(null); // the card's own reasons clear: the paint must not unlock the calibration button
  assert.equal(locked(calibrate), true, 'still locked: the card does not overwrite bindLock');
  calibrate.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [], 'a locked Calibrate sends nothing');
  assert.equal(locked(card_(null).calibrate), false, 'with the machine on and the lease free, Calibrate is open');
});

test('Stop on the script card: the dead-socket cue clears when a frame shows the script gone after the lapse (a late confirmation)', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: cueArea } = card(); // the Power window: the stop cues are said there (stopcue.js), whatever mode the script card is in
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sc = scriptCard(() => true, gate, laneFor());
    sc.routines([]);
    sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(cueArea.root), CUE('Stop'), 'nothing answered: the cue');
    const gone = { host: { script: null, certifying: null } };
    inflight.arrive(gone); inflight.frame(gone); sc.frame(gone);
    assert.equal(inflight.get('stopScript').state, 'shown', 'the frame shows the script gone: the wait ends as shown');
    assert.equal(alertText(sc.root), '', 'the cue clears');
  } finally { restore(); }
});

test('reconnect during an unanswered E-stop keeps the cue through a stopped frame', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c } = card();
    c.frame(liveFrame(P('on'), ON));
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(c.root), CUE('E-stop'), 'the cue, before the reconnect');
    inflight.clear(); // a hello: the new session's answers never come for the old asks
    assert.equal(alertText(c.root), CUE('E-stop'), 'the cue persists across the reconnect: the stop is still unconfirmed');
    const f = frameOf('stopped');
    inflight.arrive(f); inflight.frame(f); c.frame(liveFrame(P('stopped'), ON));
    assert.equal(alertText(c.root), CUE('E-stop'), 'a stopped frame after reconnect does not answer this Stop');
  } finally { restore(); }
});

// B1: the cue survives a re-press. It says the stop is unconfirmed; a re-press (asking again) does not clear it, only a shown answer does
test('E-stop: timeout then re-press keeps the cue until that press receives its board reply', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c, sent } = card();
    c.frame(liveFrame(P('on'), ON));
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(c.root), CUE('E-stop'), 'the cue after the ask wait');
    fk.advance(300); // past stopRepeat: a deliberate re-press is sent again
    byLabel(c.root, 'E-stop').dispatchEvent(new Event('click'));
    assert.equal(sent.length, 2, 'the re-press is sent');
    assert.equal(inflight.get('power.stop').state, 'asking', 'the re-press asks again');
    assert.equal(alertText(c.root), CUE('E-stop'), 'the re-press does not clear the cue: the stop is still unconfirmed');
    const f = frameOf('stopped');
    inflight.arrive(f); inflight.frame(f); c.frame(liveFrame(P('stopped'), ON));
    assert.equal(alertText(c.root), CUE('E-stop'), 'the stopped frame does not answer the new press');
    inflight.reply('power.stop', inflight.get('power.stop').ask);
    assert.equal(alertText(c.root), '', 'the matching reply clears the cue');
  } finally { restore(); }
});

test('B1 script card: a Stop unanswered past its wait, then a re-press: the cue stays; a shown Stop clears it', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: cueArea } = card(); // the Power window: the stop cues are said there (stopcue.js), whatever mode the script card is in
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sc = scriptCard(() => true, gate, laneFor());
    sc.routines([]);
    const stop = () => sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop');
    stop().dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(cueArea.root), CUE('Stop'), 'the cue after the wait');
    fk.advance(300);
    stop().dispatchEvent(new Event('click'));
    assert.equal(inflight.get('stopScript').state, 'asking', 'the re-press asks again');
    assert.equal(alertText(cueArea.root), CUE('Stop'), 'the re-press does not clear the cue');
    const f = { host: { script: null, certifying: null } };
    inflight.arrive(f); inflight.frame(f); sc.frame(f);
    assert.equal(alertText(sc.root), '', 'a shown Stop clears it');
  } finally { restore(); }
});

// Round 3: every unanswered Stop is said in one place, the Power window's cue area, from one store keyed by the stop kind (stopcue.js).
// A Script-mode Stop cue survives a mode switch (the script card hides; no card owns the cue) and a shown answer clears it.
test('stop cues: one store keyed by stop kind; a Script-mode Stop cue survives a mode switch and a confirmed answer clears it', async () => {
  const { scriptCard } = await import('../web/control/scriptcard.js');
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const { c: pw } = card();
    pw.frame(liveFrame(P('on'), ON));
    const gate = createGate(() => ({ up: true, paused: false, off: false, state: 'on', lead: null, readiness: null, row: rowOf }));
    const sc = scriptCard(() => true, gate, laneFor());
    sc.routines([]);
    sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(pw.root), CUE('Stop'), 'the Script Stop unanswered is said in the Power window');
    sc.root.hidden = true; // a mode switch hides the script card
    assert.equal(alertText(pw.root), CUE('Stop'), 'the cue survives the mode switch');
    const f = { host: { script: null, certifying: null } };
    inflight.arrive(f); inflight.frame(f); // the host shows the script gone: the Stop is answered
    assert.equal(alertText(pw.root), '', 'a confirmed answer clears the cue');
    byLabel(pw.root, 'E-stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    sc.root.hidden = false;
    sc.root.querySelectorAll('button').find((b) => b.textContent === 'Stop').dispatchEvent(new Event('click'));
    fk.advance(2500);
    assert.equal(alertText(pw.root), `${CUE('E-stop')} · ${CUE('Stop')}`, 'two kinds unanswered: both in the one cue area, by kind');
    const stopped = frameOf('stopped');
    inflight.arrive(stopped); inflight.frame(stopped);
    assert.equal(alertText(pw.root), CUE('E-stop'), 'the frame confirms only the Script Stop');
    inflight.reply('power.stop', inflight.get('power.stop').ask);
    assert.equal(alertText(pw.root), '', 'the E-stop board reply clears its cue');
  } finally { restore(); }
});
