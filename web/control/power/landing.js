// Size: under the 150 target: the landing confirmation of the Power card. Enable is held while a leg may be a whole turn
// (22.5° of crank) off: the host has no record of where the cranks last were, or one moved a whole turn while off (host/safety/lastpose.py;
// frame.power_can.enable `turn_doubt`). The row shows from that code alone, with the host's words for it (frame host.power.held: which legs,
// how far) and the doubted legs as data (frame host.power.doubted, #392). Two ways out, both host verbs: "Let the IMU choose" sends
// calrun.zero.apply source imu with those legs (the host refuses when gravity cannot tell the turns apart); "Confirm landing" sends source
// landing (the operator has compared each named leg on the machine with the page and confirms it stands as drawn: nothing moves). Either
// one that the host accepts lifts the hold, and the next frame hides the row.
import { bindLock } from '../gate/bind.js';
import { button, el, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';

// send: the link; gate: the card's gate (the calrun.zero.apply lock); status: the card's status line (a refusal's words);
// twice(what, go): the card's two-press arming (the first press arms, a second within ARM_MS sends).
// Returns {row, btn, imu, show(doubt, legs)}: the row node, its confirm button and the IMU button (their labels are the card's to paint),
// and show(doubt, legs): the host's words for the hold (a string: shown without its code prefix) or null (hidden), and the doubted legs
// (an array of leg numbers: the IMU button shows only with some).
export function makeLanding({ send, gate, status, twice }) {
  let legs = [];
  const imu = bindLock(button('Let the IMU choose', () => twice('imu', () => { status.set('');
    cmd.run(send, 'calrun', 'zero.apply', { source: 'imu', legs }, (r) => status.set(r.message, 'bad')); }), { variant: 'primary' }), gate, 'calrun.zero.apply');
  const btn = bindLock(button('Confirm landing', () => twice('land', () => { status.set('');
    cmd.run(send, 'calrun', 'zero.apply', { source: 'landing', legs: 'all' }, (r) => status.set(r.message, 'bad')); })), gate, 'calrun.zero.apply');
  const why = el('p', { class: 'hint' }, '');
  const row = el('div', { class: 'landing', hidden: '' }, why, el('p', { class: 'hint' },
    'A whole turn is 22.5° of crank. Let the IMU choose the named legs\' turns by gravity (refused when it cannot tell them apart), or compare each named leg on the machine with the page and confirm only if they match.'),
  imu, btn);
  return {
    row, btn, imu,
    show(doubt, doubted = []) {
      legs = Array.isArray(doubted) ? doubted.slice() : [];
      imu.hidden = legs.length === 0;
      row.hidden = doubt == null;
      put(why, (doubt ?? '').replace(/^turn_doubt:\s*/, ''));
    },
  };
}
