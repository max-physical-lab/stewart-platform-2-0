// Size: 21 lines, under the 150 target: the landing confirmation of the Power card. Enable is held while a leg may be a whole turn
// (22.5° of crank) off: the host has no record of where the cranks last were, or one moved a whole turn while off (host/safety/lastpose.py;
// frame.power_can.enable `turn_doubt`). The row shows from that code alone, with the host's words for it (frame host.power.held: which legs,
// how far); the operator compares each named leg on the machine with the page and confirms it stands as drawn (calrun.zero.apply, source
// landing: the host takes its reads as the truth, nothing moves). The confirm lifts the hold, and the next frame hides the row.
import { bindLock } from '../gate/bind.js';
import { button, el, put } from '../ui.js';
import { cmd } from '../proto/cmd.js';

// send: the link; gate: the card's gate (the calrun.zero.apply lock); status: the card's status line (a refusal's words);
// twice(what, go): the card's two-press arming (the first press arms, a second within ARM_MS sends).
// Returns {row, btn, show(doubt)}: the row node, its confirm button (its label is the card's to paint), and show(doubt): the host's
// words for the hold (a string: shown without its code prefix), or null (hidden).
export function makeLanding({ send, gate, status, twice }) {
  const btn = bindLock(button('Confirm landing', () => twice('land', () => { status.set('');
    cmd.run(send, 'calrun', 'zero.apply', { source: 'landing', legs: 'all' }, (r) => status.set(r.message, 'bad')); }), { variant: 'primary' }), gate, 'calrun.zero.apply');
  const why = el('p', { class: 'hint' }, '');
  const row = el('div', { class: 'landing', hidden: '' }, why, el('p', { class: 'hint' },
    'A whole turn is 22.5° of crank. Compare each named leg on the machine with the page; confirm only if they match. Otherwise let the IMU choose: cal zero --source imu --legs <legs>.'), btn);
  return { row, btn, show(doubt) { row.hidden = doubt == null; put(why, (doubt ?? '').replace(/^turn_doubt:\s*/, '')); } };
}
