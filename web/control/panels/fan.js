// The Fan and lamp window (Control group; a card): the two PWM outputs the G474 drives, the cooling fan on PC7 (host/machine/fan.py; 0-1 is the fan's
// measured 11-18 % PWM window, so the slider never sits where the fan does nothing) and the lamp beside the camera on PE3 (host/machine/light.py; 0-1 is its
// duty). Each row is a switch and its level. What it shows is the board's answer to the last `<type>.set` / `<type>.get` (a message of that type to this
// page), never what was pressed: the switch is repainted from the answer, and is as it was until one comes. Each hello asks both. Neither is a safety device: their verbs need no
// power state. Every message is built on the host's verb rows (cmd.run); this file is the DOM only. On the simulated machine both are a state only.
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { el, num, put, tag, toggle } from '../ui.js';
import { slider } from 'hwc/ui/index.js';
import { cmd } from '../proto/cmd.js';
import { inflight } from '../proto/inflight.js';
import { inlineNote } from '../notice/index.js';

const pct = (share) => `${num(share * 100)} %`;
const DEFAULT_LEVEL = 0.5;

/** One output's row: `kind` (named `type` inside) its verbs' and messages', `mark` its switch's tag (the verb is a literal at fanPanel, where the parity scan
 *  (tests/control_verbs.test.mjs) reads it), `on` whether the board's state is lit, `say` the card's one line. */
function outputRow(send, gate, say, { kind: type, mark, title, levelName, on }) {
  let board = null; // the board's last answer (null: none yet, or it did not answer)
  // the switch: pressed means the board says on; a press asks, and the answer repaints it (set() in `reply`), so it reverts here first
  const sw = toggle({ label: title, onChange: (want) => {
    sw.set(!want);
    ask('set', want ? level.get() || DEFAULT_LEVEL : 0);
  } });
  bindLock(mark(sw.root), gate, `${type}.set`);
  // the level: sent when released, and only while the output is on (a level set while it is off is the next start's)
  const level = slider({ label: { text: levelName, hidden: true }, min: 0, max: 1, step: 0.05, value: DEFAULT_LEVEL, readout: 'output', format: pct, onChange: (v) => {
    if (board && on(board))
    ask('set', v);
  } });
  bindLock(level.range, gate, `${type}.set`);

  function ask(action, v) {
    if (cmd.run(send, type, action, action === 'set' ? { level: v } : {}, (r) => say.set(r.message, 'bad')))
      say.clear();
  }
  function show(s) {
    board = s;
    sw.set(board != null && on(board));
  }

  return {
    node: el('div', { class: 'fan-row' }, sw.root, level.root),
    lit: () => (board == null ? null : on(board)),
    show,
    reply(m) {
      inflight.reply(`${type}.${m.action}`);
      if (!m.ok || !m.data)
        return;
      show(m.data);
      if (board.level != null && on(board))
        level.set(board.level); // (the slider follows the board when it is somewhere on the window)
      say.clear();
    },
    ask: () => {
      if (gate.why(`${type}.get`) === null)
      ask('get');
    },
  };
}

/** @param {any} desk the playground's desk (web/control/win/desk.js: add) @param {(m: object) => void} send the link's send */
export function fanPanel(desk, send, gate = openGate()) {
  const say = inlineNote(1);
  say.root.classList.add('line');
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '—');
  const rows = {
    fan: outputRow(send, gate, say, {
      kind: 'fan', mark: (n) => tag(n, 'fan.set', 'fan.set'), title: 'Fan', levelName: 'Fan level', on: (s) => s.pm > 0,
    }),
    light: outputRow(send, gate, say, {
      kind: 'light', mark: (n) => tag(n, 'light.set', 'light.set'), title: 'Lamp', levelName: 'Lamp brightness', on: (s) => s.level > 0,
    }),
  };
  const names = { fan: 'fan', light: 'lamp' };
  function paintMini() {
    const lit = Object.entries(rows).map(([type, r]) => [names[type], r.lit()]);
    const onNames = lit.filter(([, v]) => v === true).map(([n]) => n);
    put(mini, onNames.length ? onNames.join(' + ') : lit.every(([, v]) => v === false) ? 'off' : '—');
  }
  const clear = () => {
    for (const r of Object.values(rows))
    r.show(null);
    paintMini();
  };
  const win = desk.add({ id: 'fan', kind: 'card', title: 'Fan & lamp', sizes: ['m'], widths: { m: 300 }, end: [mini],
    body: [rows.fan.node, rows.light.node, say.root] });
  win.root.classList.add('fan');

  return {
    win,
    status: say,
    /** the host refused a fan or lamp command (owned: the registry routes both here), or the G474 did not answer: its words; the board's state is unknown now */
    refused(text) {
      clear();
      say.set(text, 'bad');
    },
    /** the board's state, as the page has just been told it (a `fan` or `light` message) */
    reply(m) {
      rows[m.type].reply(m);
      paintMini();
    },
    /** a hello: the session may be another's, the board's state is asked (not while the gate says it waits) */
    hello() {
      clear();
      for (const r of Object.values(rows))
      r.ask();
    },
    forget() {
      clear();
      say.clear();
    },
  };
}
