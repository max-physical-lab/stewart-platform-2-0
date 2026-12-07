// The Fan window (Control group; a card): the cooling fan on the G474's PC7 MOSFET gate (host/machine/fan.py). A switch and a level (0-1 on the
// fan's measured 11-18 % PWM window, so the slider never sits where the fan does nothing). What the card shows is the board's answer to the last
// `fan.set` / `fan.get` (a `fan` message to this page: its level, the duty that is, the duty on the pin now, the start-up kick), never what was pressed: the switch
// is repainted from the answer, and is as it was until one comes. The fan is no safety device: its verbs need no power state. Every message is
// built on the host's verb rows (cmd.run); this file is the DOM only. On the simulated machine the fan is a state only (nothing physical).
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { button, el, num, put, slider, tag, toggle } from '../ui.js';
import { cmd } from '../proto/cmd.js';
import { inflight } from '../proto/inflight.js';
import { inlineNote, stateWord } from '../notice/index.js';

const pct = (share) => `${num(share * 100, 1)} %`;
const DEFAULT_LEVEL = 0.5;

// the readout's words for the board's state: {pm, duty, applied, kick, level} (host/machine/fan.py state; duty and applied are shares 0-1)
export function words(s) {
  if (!s) return 'not read yet';
  if (s.pm === 0) return 'off';
  const at = s.level == null ? `duty ${pct(s.duty)}` : `level ${num(s.level, 2)} · duty ${pct(s.duty)}`;
  return s.kick ? `starting · pin ${pct(s.applied)} for a second, then ${at}` : at;
}

/** @param {any} desk the playground's desk (web/control/win/desk.js: add) @param {(m: object) => void} send the link's send */
export function fanPanel(desk, send, gate = openGate()) {
  const say = inlineNote(1);
  say.root.classList.add('line');
  const refuse = (r) => say.set(r.message, 'bad');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '—');
  const state = el('p', { class: 'fan-state' }, 'not read yet');
  let board = null; // the board's last answer (null: none yet, or it did not answer)
  // the switch: pressed means the board's pm > 0; a press asks, and the answer repaints it (set() in `reply`), so it reverts here first
  const sw = toggle({ label: 'Fan', onChange: (on) => {
    sw.set(!on);
    ask('set', on ? level.get() || DEFAULT_LEVEL : 0);
  } });
  bindLock(tag(sw.root, 'fan.set', 'fan.set'), gate, 'fan.set');
  // the level: sent when released, and only while the fan is on (a level set while it is off is the next start's)
  const level = slider({ label: 'Level', min: 0, max: 1, step: 0.05, value: DEFAULT_LEVEL, unit: undefined, onInput: null, onChange: (v) => { if (board && board.pm > 0) ask('set', v); } });
  bindLock(level.range, gate, 'fan.set');
  const read = bindLock(tag(button('Read', () => ask('get'), { size: 'sm', variant: 'quiet' }), 'fan.get', 'fan.get'), gate, 'fan.get');

  function ask(action, v) {
    if (cmd.run(send, 'fan', action, action === 'set' ? { level: v } : {}, refuse)) say.clear();
  }
  function paint() {
    sw.set(board != null && board.pm > 0);
    stateWord(state, words(board));
    put(mini, board == null ? '—' : board.pm > 0 ? 'on' : 'off');
  }
  const win = desk.add({ id: 'fan', kind: 'card', title: 'Fan', sizes: ['m'], widths: { m: 300 }, end: [mini],
    body: [el('div', { class: 'fan-row' }, sw.root, level.root, read), state, say.root] });
  win.root.classList.add('fan');

  return {
    win,
    status: say,
    /** the host refused a fan command (owned: the registry routes `fan` here), or the G474 did not answer (or its firmware has no fan): its words; the board's state is unknown now */
    refused(text) { board = null; paint(); say.set(text, 'bad'); },
    /** the board's state, as the page has just been told it (a `fan` message) */
    reply(m) {
      inflight.reply(`fan.${m.action}`);
      if (!m.ok || !m.data) return;
      board = m.data;
      if (board.level != null && board.pm > 0) level.set(board.level); // (the slider follows the board when it is somewhere on the window)
      say.clear();
      paint();
    },
    /** a hello: the session may be another's, the board's state is asked (not while the gate says the fan waits) */
    hello() {
      board = null;
      paint();
      if (gate.why('fan.get') === null) ask('get');
    },
    forget() { board = null; paint(); say.clear(); },
  };
}
