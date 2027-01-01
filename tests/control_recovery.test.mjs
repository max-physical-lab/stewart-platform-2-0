import { POWER_RIG } from './control_rows.mjs';
// The Machine window's alarm, leg cells and calibration: the page's words, from the live frame (web/control/power.js frame,
// web/control/power/recovery.js). Calibrate starts the calibration job and Stop ends it.
import { HELLO, ON, P, byLabel, card, desk, liveFrame, powerCard, withoutAsk } from './control_power_card.mjs';
import assert from 'node:assert/strict';
import test from 'node:test';
import { fakeClock } from './control_fakes.mjs';

const { createGate } = await import('hwc/control/gate/gate.js');
const { inflight } = await import('hwc/control/proto/inflight.js');
const { rowOf } = await import('hwc/control/verbmsg.js');
const { setWords } = await import('hwc/control/hostwords.js');

test('an unverified zero says the leg it lost in the alarm line and marks that leg cell lost', () => {
  const { c } = card();
  c.frame(liveFrame(P('on'), ON, { zeros: { unverified: true, legs: [2] } }));
  assert.equal(c.root.querySelector('.machine-alarm').textContent, 'Leg 2 position lost');
  const cells = c.root.querySelectorAll('.legcell');
  assert.ok(cells[2].classList.contains('lost'), 'leg 2 is marked lost');
  assert.ok(![0, 1, 3, 4, 5].some((i) => cells[i].classList.contains('lost')), 'no other leg is marked lost');
});

test('a lost position is no alarm while the motor supply is off: motors with no power give no angles', () => {
  const { c } = card();
  c.frame({ ...liveFrame({ ...P('off'), motor: 'off', drives: Array(6).fill('off') }, ON, { lost: true }), board: { state: 'no_motor_power', why: null, legs: [0, 1, 2, 3, 4, 5] } });
  assert.equal(c.root.querySelector('.machine-alarm').textContent, '', 'no alarm with the supply off');
  c.frame({ ...liveFrame({ ...P('on'), motor: 'on' }, ON, { lost: true }), board: { state: 'pose_unknown', why: null, legs: [] } });
  assert.equal(c.root.querySelector('.machine-alarm').textContent, 'Position unknown', 'the same loss with the supply on is said');
});

test('Calibrate is one press and sends calrun recalibrate; while it runs Stop takes its place and sends calrun job.stop', () => {
  const { c, sent } = card();
  c.frame(liveFrame(P('on')));
  const start = byLabel(c.root, 'Calibrate'), stop = byLabel(c.root, 'Stop');
  assert.equal(stop.hidden, true, 'Stop is hidden while no job runs');
  start.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'calrun', action: 'recalibrate' }], 'one press sends it');
  c.frame(liveFrame(P('on'), ON, { recalibrate: { running: true, step: 'look', result: null } }));
  assert.equal(start.hidden, true, 'Calibrate is hidden while the job runs');
  assert.equal(stop.hidden, false, 'Stop is shown in its place');
  stop.dispatchEvent(new Event('click'));
  assert.deepEqual(sent.at(-1), { type: 'calrun', action: 'job.stop' });
});

test('the running calibration says its step in words: Taking photo, Going home, Finishing', () => {
  const { c } = card();
  for (const [step, words] of [['look', 'Taking photo'], ['home', 'Going home'], ['settle', 'Finishing']]) {
    c.frame(liveFrame(P('on'), ON, { recalibrate: { running: true, step, result: null } }));
    c.reset(); // the frame on show repaints the progress line (the page samples each frame after its frame)
    assert.equal(c.root.querySelector('.machine-line').textContent, words, `step ${step}`);
  }
});

test('a failed run says its plain words and its button says Try again; a stopped run shows no failure; a finished run says Calibrated', () => {
  const { c } = card();
  const trouble = { unverified: true, legs: [2] };
  c.frame(liveFrame(P('fault'), ON, { zeros: trouble, recalibrate: { running: true, step: 'home', result: null } }));
  c.frame(liveFrame(P('fault'), ON, { zeros: trouble, recalibrate: { running: false, result: { ok: false, code: 'no_camera', why: 'camd on port 8800 refused the connection' } } }));
  assert.ok(c.root.textContent.includes('Camera offline'), 'the failure in plain words');
  assert.ok(byLabel(c.root, 'Try again'), 'the button says Try again');
  assert.ok(!c.root.textContent.includes('camd') && !c.root.textContent.includes('8800'), 'the host\'s reason is not shown');

  c.frame(liveFrame(P('fault'), ON, { zeros: trouble, recalibrate: { running: true, step: 'look', result: null } }));
  c.frame(liveFrame(P('fault'), ON, { zeros: trouble, recalibrate: { running: false, result: { ok: false, code: 'stopped', why: 'job stopped' } } }));
  assert.ok(!c.root.textContent.includes('Camera offline') && !c.root.textContent.includes('Calibration failed'), 'a stopped run shows no failure');
  assert.ok(byLabel(c.root, 'Calibrate'), 'and the button is Calibrate again');

  const ok = { zeros: null };
  c.frame(liveFrame(P('on'), ON, { ...ok, recalibrate: { running: true, step: 'settle', result: null } }));
  c.frame(liveFrame(P('on'), ON, { ...ok, recalibrate: { running: false, result: { ok: true } } }));
  assert.ok([...c.root.querySelectorAll('*')].some((n) => n.textContent === 'Calibrated'), 'a finished run says Calibrated');
  c.frame(liveFrame(P('on'), ON, { ...ok, recalibrate: { running: true, step: 'settle', result: null } }));
  c.frame(liveFrame(P('on'), ON, { ...ok, recalibrate: { running: false, result: { ok: true, slid: { 4: -4.04 } } } }));
  assert.ok([...c.root.querySelectorAll('*')].some((n) => n.textContent === 'Calibrated. Leg 4 had slipped 4.0°: tighten it'), 'and names a leg it had to turn back');
});

test('no text of the host reaches the window: a refused command and a failed run show the page\'s words, the host\'s reason stays out', () => {
  const { c } = card();
  const refusedSent = [];
  const down = createGate(() => ({ up: false, paused: false, off: true, state: 'off', lead: null, readiness: null, row: rowOf }));
  const refused = powerCard(desk, (m) => { refusedSent.push(withoutAsk(m)); return false; }, { ...POWER_RIG, clock: () => 0, later: () => 0, gate: down });
  refused.hello(HELLO);
  refused.frame(liveFrame(P('off'), { ...ON, enable: null }, { zeros: { unverified: true, legs: [4] }, recalibrate: { running: false, result: { ok: false, code: 'no_leg', why: 'leg 4 read 12.7 deg off its zero at 60 deg' } } }));
  byLabel(refused.root, 'Try again').dispatchEvent(new Event('click')); // a failed run with a trouble: the button says Try again
  byLabel(refused.root, 'Enable').dispatchEvent(new Event('click'));
  for (const root of [c.root, refused.root]) {
    assert.ok(!root.textContent.includes('12.7'), 'no angle of the host');
    assert.ok(!root.textContent.includes('leg 4 read'), 'no reason of the host');
  }
  assert.ok(refused.root.textContent.includes('Not connected'), 'a refused command says the page\'s words');
  assert.deepEqual(refusedSent, [{ type: 'power', action: 'enable' }], 'the Enable press reaches the send, which refuses it; the locked Calibrate sends nothing');
});

test('a leg folded past its toggle, and a tilt the camera disputes, are alarms that Calibrate answers', () => {
  const { c } = card();
  const alarm = () => c.root.querySelector('.machine-alarm').textContent;
  c.frame(liveFrame(P('off'), ON, { folded: [4], lost: 'leg 4 is folded through the line of the rod' }));
  assert.equal(alarm(), 'Leg folded');
  assert.ok(byLabel(c.root, 'Calibrate').classList.contains('primary'));
  c.frame({ ...liveFrame(P('on')), cal: { tilt: { status: 'doubt' } } });
  assert.equal(alarm(), 'Position not confirmed');
  c.frame(liveFrame(P('on')));
  assert.equal(alarm(), '');
  assert.equal(byLabel(c.root, 'Calibrate').classList.contains('primary'), false);
});

test('the window is pinned: it holds the page\'s one E-stop and hears every refusal no window owns', () => {
  let opts = null;
  powerCard({ add: (o) => {
    opts = o;
    return desk.add(o);
  } }, () => true, { clock: () => 0, later: () => 0 });
  assert.equal(opts.pinned, true);
});

const said = (root, text) => [...root.querySelectorAll('*')].some((n) => n.children.length === 0 && n.textContent === text && n.getAttribute('data-kit') !== 'reason');
const words = { powerWords: { moving: 'Still moving', state_not_allowed: 'Not possible now', turn_doubt: 'Calibrate first' } };

test('why Enable waits is on the window, not only in its title; a reason another line gives already is not said twice', () => {
  const { c } = card();
  setWords(words);
  const can = (enable) => ({ ...ON, enable });
  const line = () => c.root.querySelector('.machine .reason, .reason')?.textContent ?? '';
  c.frame(liveFrame(P('stopped'), can('moving')));
  assert.ok(said(c.root, 'Still moving'), 'the reason is visible text');
  c.frame(liveFrame(P('on'), can('state_not_allowed')));
  assert.ok(!said(c.root, 'Not possible now'), 'the machine is on: its state word says it');
  c.frame(liveFrame(P('stopped'), can('turn_doubt'), { zeros: { unverified: true, legs: [2] } }));
  assert.ok(said(c.root, 'Leg 2 position lost') && !said(c.root, 'Calibrate first'), 'the alarm names the way out');
  assert.equal(line(), '');
});

test('a press the machine never answers says so on the window (Enable, past the ask wait)', () => {
  const fk = fakeClock(), restore = inflight.useClock(fk);
  try {
    const c = powerCard(desk, () => true, { ...POWER_RIG, clock: () => 0, later: () => 0 });
    c.hello(HELLO);
    c.frame(liveFrame(P('off'), { ...ON, enable: null }));
    byLabel(c.root, 'Enable').dispatchEvent(new Event('click'));
    fk.advance(1900);
    assert.ok(!said(c.root, 'No answer'));
    fk.advance(200);
    assert.ok(said(c.root, 'No answer'));
  } finally { restore(); }
});

test('the keyboard stays on the calibration: the button it pressed gives its focus to the one that takes its place', () => {
  const { c } = card();
  document.body.append(c.root);
  try {
    c.frame(liveFrame(P('on')));
    const start = byLabel(c.root, 'Calibrate'), stop = byLabel(c.root, 'Stop');
    start.focus();
    c.frame(liveFrame(P('on'), ON, { recalibrate: { running: true, step: 'look', result: null } }));
    assert.equal(document.activeElement, stop);
    c.frame(liveFrame(P('on'), ON, { recalibrate: { running: false, step: null, result: { ok: true } } }));
    assert.equal(document.activeElement, start);
  } finally { c.root.remove(); }
});

test('with the line down the window says it once: the word is offline, no reason line repeats it, and the buttons still say why', async () => {
  const { WHY } = await import('hwc/control/gate/gate.js');
  const { c } = card();
  c.frame(liveFrame(P('off')));
  c.forget();
  c.reset('offline');
  c.alert('Reconnecting…', true);
  c.gate(WHY.down, WHY.down);
  assert.ok(c.root.textContent.includes('offline') && c.root.textContent.includes('Reconnecting…'));
  assert.ok(![...c.root.querySelectorAll('.note')].some((n) => n.textContent.includes(WHY.down)), 'no line repeats Not connected');
  assert.ok(byLabel(c.root, 'Enable').getAttribute('aria-disabled') === 'true', 'Enable stays locked');
});

test('Calibrate is not offered where no camera sees the machine (a simulated one): the host says null', () => {
  const { c } = card();
  c.frame(liveFrame(P('on'), ON, { recalibrate: null }));
  assert.equal(byLabel(c.root, 'Calibrate').hidden, true);
  assert.equal(byLabel(c.root, 'Stop').hidden, true);
  c.frame(liveFrame(P('on'), ON, { recalibrate: { running: false, step: null, result: null } }));
  assert.equal(byLabel(c.root, 'Calibrate').hidden, false, 'the next machine has a camera');
});
