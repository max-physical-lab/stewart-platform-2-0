// Size: 35 lines, under the 150 target: the Reboot row of the Power card (a machine whose host lists legs it can reboot now).
// Its state (legKey, legBtns: the buttons kept while the legs stay the same, so the one pressed is the one that shows busy) is read only
// here. It takes the card's command sender (act) and its gate's reason (why) as parameters; it shares nothing else with power.js.
import { busyAnnounce, button, lockNode } from '../ui.js';
import { endWord, inflight } from '../proto/inflight.js';
import { askKey } from '../proto/confirm.js';

// cell: the row's node (hidden unless the host lists legs); act(action, extra): the card's command sender.
// paint(r, legs, why): r = frame.power_can.reboot (the host's legs, or none), legs = the host has the verb, why = what holds it (null: none).
export function makeReboot({ cell, act }) {
  let legKey = '', legBtns = new Map();
  return {
    paint(r, legs, why) {
      cell.hidden = !legs || !r || typeof r !== 'object';
      if (cell.hidden)
        return;
      const key = r.legs.join();
      if (key !== legKey) { // the legs changed: a leg still listed keeps its button (its focus, its busy wait); a new one is made; a gone one leaves
        legKey = key;
        const next = new Map(r.legs.map((i) => [i, legBtns.get(i) ?? button(`Reboot L${i}`, () => act('reboot', { leg: i }), { title: `boot leg ${i}'s drive again (its crank angle unknown, its drive off)` })]));
        for (const [i, b] of legBtns)
          if (!next.has(i))
          b.remove();
        legBtns = next;
        const nodes = [...next.values()];
        for (let k = nodes.length - 1, ref = null; k >= 0; k--) { // in leg order, each before the one after it (only where it is not yet)
          if (nodes[k].parentNode !== cell || nodes[k].nextSibling !== ref)
            cell.insertBefore(nodes[k], ref);
          ref = nodes[k];
        }
      }
      for (const [i, b] of legBtns) { // each leg's ask is its own: two legs can be rebooting at once, each busy and said on its own
        const k = askKey('power', 'reboot', { leg: i });
        if (inflight.asking(k))
          busyAnnounce(b, 'rebooting…', `Reboot L${i}`); else {
          busyAnnounce(b, null, `Reboot L${i}`, endWord(k));
          b.textContent = `Reboot L${i}`;
        }
        lockNode(b, why || null);
      }
    },
  };
}
