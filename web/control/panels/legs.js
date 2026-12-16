// The legs bench's card on the playground (the crank-level rig: frame.legs is there, the desk gets the card). Motion only: six legs' theta,
// command and difference; a run (arrive, roundtrip to a theta, pause, resume) and a move of all six. The calibration writes (the trim per
// leg, the working current) are the Calibrate card's (web/control/calibrate/legs.js): one owner per write. Every message is built on
// the host's verb rows (through cmd.run, web/control/proto/cmd.js); this file is the DOM only. The host answers with frame.legs.note.
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { button, el, num, numberField, show, table } from '../ui.js';
import { LEGS } from '../common.js';
import { legRows, moveCmd, pauseCmd, runText, startCmd } from '../bench/legs.js';
import { cmd } from '../proto/cmd.js';
import { inlineNote, stateWord } from '../notice/index.js';

// the peak box's floor: its min, and the validator's. The box needs min below max, so a peak limit must be above the floor (a limit at it would throw)
const PEAK_MIN = 0.1;
const finite = (x) => typeof x === 'number' && Number.isFinite(x);
// what is wrong with hello.moveLimits (null: nothing): a theta range low..high, and a peak limit above the box's floor
const limitsProblem = (lim) => {
  if (!Array.isArray(lim.thetaDeg) || !finite(lim.thetaDeg[0]) || !finite(lim.thetaDeg[1]) || lim.thetaDeg[0] >= lim.thetaDeg[1])
    return `thetaDeg ${JSON.stringify(lim.thetaDeg)} is not a low..high range`;
  if (lim.peakMaxDegS == null)
    return 'peakMaxDegS missing';
  if (!finite(lim.peakMaxDegS) || lim.peakMaxDegS <= PEAK_MIN)
    return `peakMaxDegS ${lim.peakMaxDegS} is not above ${PEAK_MIN}`;
  return null;
};

/** @param {any} desk the playground's desk (web/control/win/desk.js: add) @param {(m: object) => void} send the link's send */
export function legsPanel(desk, send, gate = openGate()) {
  const say = inlineNote(1); // the bench's line (form 1): a refusal is alert, a limit or note is not
  say.root.classList.add('line');
  // one row per leg, no head (the row head is the leg); each cell is set from the frame. Unstyled before the kit's table: now the ui table look.
  // The column labels are the kit's contract (a column needs one) and are not drawn here: head false leaves no thead, and the kit sets no
  // headers on the cells, so they are not the cells' accessible names. The cells read by their position: theta, command, error.
  // num: right-aligned like the Calibrate legs table (.n)
  const grid = table({ label: 'Legs', head: false, className: 'legs-table', rows: LEGS, rowHead: (leg) => `leg ${leg}`,
    columns: [{ key: 'th', label: 'theta', num: true }, { key: 'cmd', label: 'command', num: true }, { key: 'err', label: 'error', num: true }] });
  // typed values are kept as typed (snap false, overflow: the host checks them, not the box); the bounds come with hello (below)
  const to = numberField({ label: { text: 'to', hidden: true }, unit: 'deg', value: 40, step: 0.5, snap: false, overflow: true, attrs: { class: 'legs-to' } });
  const peak = numberField({ label: { text: 'peak', hidden: true }, unit: 'deg/s', value: 7, min: PEAK_MIN, step: 0.5, snap: false, overflow: true, attrs: { class: 'legs-peak' } });
  let lim = null; // hello.moveLimits: the bounds the inputs and the move are checked against (none until the first hello)
  let limitMsg = null; // the reason the validator last put on the status line (a valid hello clears only that text)
  const run = el('p', { class: 'legs-run' }, 'no run');

  // a command of this bench: the bench's own checks throw (say why); the page's (the row, the bounds) refuse onto this line (cmd.run)
  const refuse = (r) => {
    say.set(r.message, 'bad');
  };
  function attempt(spec) {
    let sent;
    try {
      const [type, action, values] = spec();
      sent = cmd.run(send, type, action, values, refuse);
    } catch (e) {
      say.set(String(e.message ?? e), 'bad');
      return;
    }
    if (sent)
      say.clear();
  }

  const controls = el('div', { class: 'legs-controls' },
    bindLock(button('arrive', () => attempt(() => startCmd({ mode: 'arrive', to: to.get(), peak: peak.get() }))), gate, 'script'),
    bindLock(button('roundtrip', () => attempt(() => startCmd({ mode: 'roundtrip', to: to.get(), peak: peak.get() }))), gate, 'script'),
    bindLock(button('move all', () => attempt(() => moveCmd('all', to.get(), Math.min(1, peak.get() / (lim?.peakMaxDegS ?? NaN)), lim))), gate, 'move'),
    bindLock(button('pause', () => attempt(() => pauseCmd(false))), gate, 'script.pause'),
    bindLock(button('resume', () => attempt(() => pauseCmd(true))), gate, 'script.resume'));
  const root = el('div', { class: 'legs-bench' }, grid.root, el('label', {}, 'to ', to.input, ' deg, peak ', peak.input, ' deg/s'), controls, run, say.root);
  const card = desk.add({ id: 'legs', kind: 'card', title: 'Legs (crank-level)', sizes: ['m'], widths: { m: 300 }, body: [root] });
  let has = false; // the frames carry legs (the crank-level rig): the card wants to show. Through card.show, so its × and Components
  card.show(false); // still decide (it set root.hidden itself every frame: the × did nothing, user 11-30)

  return {
    card,
    /** the host refused a pause or resume of this bench (owned: the registry routes script.pause / script.resume here): its line says it */
    refused: (text) => {
      say.set(text, 'bad');
    },
    /** hello.moveLimits (host/session/hostframe.py): the inputs' bounds, and what the move is checked against */
    hello(m) {
      const next = m.moveLimits ?? null;
      // no limits in this hello: lim goes null (move answers 'not in hello yet') while the boxes keep the bounds they had
      if (!next) {
        lim = null;
        return;
      }
      // checked before the boxes take them: a bad limit is not used (the bounds and lim stay), and the status line says why
      const why = limitsProblem(next);
      if (why) {
        limitMsg = `the rig’s move limits are not used: ${why}`;
        say.set(limitMsg, 'warn');
        return;
      }
      lim = next;
      if (limitMsg !== null && say.text() === limitMsg)
        say.clear(); // only the limit's own words are cleared: a later line stays
      limitMsg = null;
      to.bounds(lim.thetaDeg[0], lim.thetaDeg[1]);
      peak.bounds(undefined, lim.peakMaxDegS);
    },
    /** the frame's legs block: { state, theta, note, run, … } (host/cranklevel/rigengine.py snapshot) */
    frame(legs) {
      if (has !== (legs !== undefined))
        card.show(has = legs !== undefined);
      if (legs === undefined)
        return;
      legRows(legs.theta ?? [], legs.cmd ?? []).forEach((r) => {
        grid.set(r.leg, 'th', show(r.theta, 1));
        grid.set(r.leg, 'cmd', show(r.cmd, 1));
        grid.set(r.leg, 'err', num(r.err, 2)); // an error that rounds to zero is 0.00, not -0.00
      });
      stateWord(run, runText(legs.run));
      if (legs.note)
        say.set(legs.note);
    },
  };
}
