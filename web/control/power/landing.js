// Size: 17 lines, under the 150 target: the landing confirmation of the Power card. Enable is held when the host has no record
// of where the cranks last were (host/safety/lastpose.py: no last_q); the operator looks at the machine and confirms it stands where the
// page draws it (calrun.zero.apply, source landing: the host takes its reads as the truth, nothing moves). Its state is its row's alone.
import { bindLock } from '../gate/bind.js';
import { button, el } from '../ui.js';
import { cmd } from '../proto/cmd.js';

// send: the link; gate: the card's gate (the calrun.zero.apply lock); status: the card's status line (a refusal's words);
// twice(what, go): the card's two-press arming (the first press arms, a second within ARM_MS sends).
// Returns {row, btn, show()}: the row node, its confirm button (its label is the card's to paint), and show() when the host says it is needed.
export function makeLanding({ send, gate, status, twice }) {
  const btn = bindLock(button('Confirm landing', () => twice('land', () => { status.set(''); row.hidden = true;
    cmd.run(send, 'calrun', 'zero.apply', { source: 'landing', legs: 'all' }, (r) => status.set(r.message, 'bad')); }), { variant: 'primary' }), gate, 'calrun.zero.apply');
  const row = el('div', { class: 'landing', hidden: '' }, el('p', { class: 'hint' },
    'The host has no record of where the cranks last were. Look at the machine: if every leg is where the page draws it, confirm.'), btn);
  return { row, btn, show() { row.hidden = false; } };
}
