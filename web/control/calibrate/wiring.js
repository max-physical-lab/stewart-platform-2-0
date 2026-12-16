// The Calibrate card's wiring check (cal wiring: host/calrun/wiring.py): a read that moves nothing and writes nothing. Its lines come back
// as one list: each with pass, warn or fail, its value, what it expects, and, when it fails, the wire to check. The list stands until the
// next press; the card is not polled.
import { button, el, tag } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { bindLock } from '../gate/bind.js';
import { heading } from './legs.js';
import { inlineNote } from '../notice/index.js';
import { openGate } from '../gate/gate.js';

const BADGE = { pass: 'pass', warn: 'warn', fail: 'FAIL' };

// one line's state: a warning passes (ok) and says so; a failure names its wire
function stateOf(x) {
  return !x.ok ? 'fail' : x.warn ? 'warn' : 'pass';
}

/** @param {{ send: (m: object) => void, onRefuse: (r: object) => void, gate?: import('../gate/gate.js').Gate }} o */
export function wiringCard({ send, onRefuse, gate = openGate() }) {
  const note = inlineNote(1); // the card's words line (form 1): a refusal is alert, a failed check is bad
  note.set('not checked yet');
  const list = el('ul', { class: 'cal-wiring-lines' });
  const press = bindLock(tag(button('Check wiring', () => {
    note.set('checking (about a second; nothing moves)');
    cmd.run(send, 'cal', 'wiring', {}, onRefuse);
  },
    { size: 'sm', title: 'read every drive and bus for a second: nothing moves, nothing is written' }), 'cal.wiring', 'cal-wiring'), gate, 'cal.wiring');
  const root = el('section', { class: 'cal-wiring-card' }, heading('Wiring'), el('div', { class: 'cal-row' }, note.root, press), list);
  return {
    root,
    /** cal wiring's data: { ok, lines: [{name, ok, warn, value, expect, wire}] } */
    show(data) {
      const lines = data?.lines ?? [];
      const fails = lines.filter((x) => !x.ok).length;
      note.set(fails ? `${fails} of ${lines.length} lines fail` : `all ${lines.length} lines pass`, fails ? 'bad' : 'ok');
      list.replaceChildren(...lines.map((x) => {
        const s = stateOf(x);
        const detail = [`value ${x.value}`, `expect ${x.expect}`, ...(s === 'fail' && x.wire ? [`check: ${x.wire}`] : [])].join(' · ');
        return el('li', { class: `cal-wiring-line ${s}` }, el('strong', {}, `${BADGE[s]}  ${x.name}`), el('span', { class: 'cal-note' }, detail));
      }));
    },
  };
}
