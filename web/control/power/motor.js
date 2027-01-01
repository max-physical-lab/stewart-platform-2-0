// The motor supply's switch on the Machine window (`power motor on|off`), shown while the host says how it stands (frame.host.power.motor).
// Off cuts a holding platform's supply, so it takes two presses, as Release does.
import { button, lockNode, retitle, tag } from 'hwc/control/ui.js';
import { inflight } from '../proto/inflight.js';

const KEY = 'power.motor';
const TITLE = { off: 'Give the motors power', on: 'Cut the motors\' power: the plate sinks' };

/** act: the card's command sender; twice, live: its two-press arming; busy: its busy label. */
export function makeMotor({ act, twice, live, busy }) {
  let at = null;
  const press = () => (at === 'off' ? act('motor', { state: 'on' }) : twice('motor', () => act('motor', { state: 'off' })));
  const node = tag(button('Motor on', () => {
    if (!inflight.asking(KEY))
      press();
  }), 'power.motor', 'power.motor');
  node.hidden = true;
  return {
    node,
    /** p: host.power or null; has: the host has the verb; why: what holds it (null: none) */
    paint(p, has, why) {
      at = p?.motor;
      node.hidden = !has || (at !== 'on' && at !== 'off');
      if (node.hidden)
        return;
      lockNode(node, why || null);
      node.classList.toggle('primary', at === 'off' && !why);
      retitle(node, TITLE[at]);
      busy(node, KEY, 'Switching…', at === 'off' ? 'Motor on' : live('motor') ? 'Sure?' : 'Motor off', 'Motor');
    },
  };
}
