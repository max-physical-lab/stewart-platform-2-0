// The Machine window on its own, as its tests build it (tests/control_power.test.mjs, tests/control_recovery.test.mjs): the card, the messages it
// sent, and the live frame it reads. Importing this installs the DOM stand-in and the page's verb rows.
import { install } from 'hwc/test-dom.mjs';
import { useVerbRows, POWER_RIG } from './control_rows.mjs';
useVerbRows(); // the page's rows: its commands are built from them

install();
export const { powerCard } = await import('hwc/control/power.js');
const { setWords } = await import('hwc/control/hostwords.js');
const { stopCues } = await import('hwc/control/stopcue.js');
export const desk = { add: (o) => { const root = document.createElement('section'); root.append(...(o.head ?? []), ...(o.body ?? [])); return { root }; } };
// the wire's ask sequence (web/control/proto/cmd.js) is not part of what the playground fixture records: the messages are compared without it
export const withoutAsk = ({ ask: _ask, ...m }) => m;
export const byLabel = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);
// a lock is aria-disabled (the kit's button stays focusable); the reason sits outside the button, so textContent is the label
export const locked = (b) => b.getAttribute('aria-disabled') === 'true';
export const P = (state) => ({ state, drives: ['on', 'on', 'on', 'on', 'on', 'on'], fault: null });
// the whole live frame the card reads (web/control/power.js frame): host.power, the host's other fields, and frame.power_can
// `board` as the host words it (host/safety/boardstate.py): the power state's own name, a hold's while the machine is not on
const boardOf = (p) => ({ state: p.held && !['on', 'fault'].includes(p.state) ? p.held.split(':', 1)[0] : p.state, why: null, legs: [] });
export const liveFrame = (p, can = ON, host = {}) => ({ host: { power: p, ...host }, power_can: can, board: boardOf(p) });
export const ON = { enable: 'already_on', release: null, stop: null, clear: 'not_clearable', reboot: 'not_a_machine' };
export const HELLO = { powerWords: { already_on: 'the drives are on', moving: 'the platform is moving (stop, let it come to rest)' } };

export function card() {
  stopCues.reset(); // each test starts with no unanswered Stop (the store is the page's one)
  let t = 0;
  const sent = [], asks = []; // sent: the messages without their ask (asks: each ask's sequence, web/control/proto/cmd.js)
  const c = powerCard(desk, (m) => { sent.push(withoutAsk(m)); asks.push(m.ask); }, { ...POWER_RIG, clock: () => t, later: () => 0 });
  setWords(HELLO);
  c.hello(HELLO);
  return { c, sent, asks, tick: (ms) => { t += ms; } };
}
