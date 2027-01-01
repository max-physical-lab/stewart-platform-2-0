// The Machine window's motor supply switch (web/control/power/motor.js): the CLI's own verb (power.motor), shown while
// frame.host.power.motor says how the switch stands. A cold G474 boots with the drives' 24 V off.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, VERB_ROWS, POWER_RIG } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
const { powerCard } = await import('hwc/control/power.js');
const { makeView } = await import('hwc/control/power/view.js');
const { NO_MACHINE, rowOf } = await import('../web/control/gate/boardstate.js');
const { powerView } = makeView(rowOf, NO_MACHINE); // this machine's board words (gate/boardstate.js)
const { setVerbs } = await import('hwc/control/verbmsg.js');
const { stopCues } = await import('hwc/control/stopcue.js');
const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
const HELLO = { powerWords: {}, verbs: [{ type: 'power', action: 'reboot' }] };
const MOTOR = { ...HELLO, verbs: [...HELLO.verbs, { type: 'power', action: 'motor' }] };
const P = (state, motor) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null, motor });
const COLD = { state: 'fault', drives: ['off', 'off', 'off', 'off', 'off', 'off'], fault: 'motor power off', motor: 'off' };
const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
// the whole live frame the card reads (power.js frame): host.power and frame.power_can
const liveFrame = (p, can) => ({ host: { power: p }, power_can: can });

function card() {
  stopCues.reset();
  let t = 0;
  const sent = [];
  const c = powerCard(desk, ({ ask: _ask, ...m }) => sent.push(m), { ...POWER_RIG, clock: () => t, later: () => 0 });
  c.hello(MOTOR);
  return { c, sent, tick: (ms) => { t += ms; } };
}

test('motor off: one press of Motor on sends the verb and the card says the supply is off', () => {
  const { c, sent } = card();
  c.frame(liveFrame(COLD, { ...ON, enable: 'no_motor_power' }));
  c.update({ status: powerView(COLD), progress: null, dist: null, deg: null }); // the frame on show: the state word
  assert.ok(c.root.querySelectorAll('*').some((n) => n.textContent === 'motor off'));
  byLabel(c.root, 'Motor on').dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'power', action: 'motor', state: 'on' }]);
  assert.equal(byLabel(c.root, 'Switching…').hidden, false);
});

test('motor on: Motor off takes two presses; no switch told or no verb: no button', () => {
  const { c, sent, tick } = card();
  c.frame(liveFrame(P('on', 'on'), ON));
  const off = byLabel(c.root, 'Motor off');
  off.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, []);
  tick(200);
  off.dispatchEvent(new Event('click'));
  assert.deepEqual(sent, [{ type: 'power', action: 'motor', state: 'off' }]);
  c.frame(liveFrame(P('on', null), ON));
  assert.equal(off.hidden, true);
  setVerbs(VERB_ROWS.filter((r) => !(r.type === 'power' && r.action === 'motor'))); // a hub without the motor verb: the rows are the hello's
  c.hello(HELLO);
  c.frame(liveFrame(P('on', 'on'), ON));
  assert.equal(off.hidden, true);
  setVerbs(VERB_ROWS);
});
