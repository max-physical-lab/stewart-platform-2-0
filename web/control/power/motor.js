// Size: 30 lines, under the 150 target: the motor supply's switch on the Power card (`power motor on|off`, the CLI's own verb). One button,
// shown while the host says how the switch stands (frame.host.power.motor): Motor on is one press; Motor off cuts a holding platform's
// supply, so it takes two, as Release does. It takes the card's command sender (act) and two-press arming (twice, live) as parameters.
import { busyAnnounce, button, lockNode, retitle, tag } from '../ui.js';
import { endWord, inflight } from '../proto/inflight.js';

const KEY = 'power.motor';
const TITLE = { off: 'switch the 24 V to the drives on: they boot by themselves in about 3 s',
  on: 'switch the 24 V off: the drives go silent at once and the platform sinks' };

export function makeMotor({ act, twice, live }) {
  let at = null;
  const press = () => (at === 'off' ? act('motor', { state: 'on' }) : twice('motor', () => act('motor', { state: 'off' })));
  const node = tag(button('Motor on', () => { if (!inflight.asking(KEY)) press(); }), 'power.motor', 'power.motor');
  node.hidden = true;
  return {
    node,
    // p: host.power or null (its motor: 'on' | 'off'; else there is no switch), has = the host has the verb, why = what holds it (null: none)
    paint(p, has, why) {
      at = p?.motor;
      node.hidden = !has || (at !== 'on' && at !== 'off');
      if (node.hidden) return;
      lockNode(node, why || null);
      node.classList.toggle('primary', at === 'off' && !why);
      retitle(node, TITLE[at]);
      if (inflight.asking(KEY)) busyAnnounce(node, 'switching…', 'Motor supply');
      else { busyAnnounce(node, null, 'Motor supply', endWord(KEY)); node.textContent = at === 'off' ? 'Motor on' : live('motor') ? 'Confirm motor off' : 'Motor off'; }
    },
  };
}
