// The legs bench's card on the playground (the crank-level rig: frame.legs is there, the desk gets the card). Motion only: six legs' theta,
// command and difference; a run (arrive, roundtrip to a theta, pause, resume) and a move of all six. The calibration writes (the trim per
// leg, the working current) are the Calibrate card's (calibrate/legs.js): one owner per write. Every message is built on
// the host's verb rows (verbmsg.js); this file is the DOM only. The host answers with frame.legs.note.
import { el } from '../ui.js';
import { legRows, moveMsg, pauseMsg, runText, startMsg } from '../bench/legs.js';
import { rowOf } from '../verbmsg.js';

const fmt = (x) => (x === null || x === undefined ? '–' : x.toFixed(1));

/** @param {any} desk the playground's desk (win/desk.js: add) @param {(m: object) => void} send the link's send */
export function legsPanel(desk, send) {
  const say = el('p', { class: 'line' }, '');
  const table = el('table', { class: 'legs-table' });
  const rows = [];
  for (let leg = 0; leg < 6; leg += 1) {
    const cells = { th: el('td', {}, '–'), cmd: el('td', {}, '–'), err: el('td', {}, '–') };
    rows.push(cells);
    table.append(el('tr', {}, el('th', {}, `leg ${leg}`), cells.th, cells.cmd, cells.err));
  }
  const to = el('input', { type: 'number', value: '40', step: '0.5', class: 'legs-to' });
  const peak = el('input', { type: 'number', value: '7', min: '0.1', step: '0.5', class: 'legs-peak' });
  let lim = null; // hello.moveLimits: the bounds the inputs and the move are checked against (none until the first hello)
  const run = el('p', { class: 'legs-run' }, 'no run');

  function attempt(build) {
    try {
      send(build());
      say.textContent = '';
    } catch (e) {
      say.textContent = String(e.message ?? e);
    }
  }

  const controls = el('div', { class: 'legs-controls' },
    el('button', { type: 'button', onclick: () => attempt(() => startMsg({ mode: 'arrive', to: +to.value, peak: +peak.value })) }, 'arrive'),
    el('button', { type: 'button', onclick: () => attempt(() => startMsg({ mode: 'roundtrip', to: +to.value, peak: +peak.value })) }, 'roundtrip'),
    el('button', { type: 'button', onclick: () => attempt(() => moveMsg(rowOf('move'), 'all', +to.value, Math.min(1, +peak.value / (lim?.peakMaxDegS ?? NaN)), lim)) }, 'move all'),
    el('button', { type: 'button', onclick: () => attempt(() => pauseMsg(false)) }, 'pause'),
    el('button', { type: 'button', onclick: () => attempt(() => pauseMsg(true)) }, 'resume'));
  const root = el('div', { class: 'legs-bench' }, table, el('label', {}, 'to ', to, ' deg, peak ', peak, ' deg/s'), controls, run, say);
  const card = desk.add({ id: 'legs', kind: 'card', title: 'Legs (crank-level)', sizes: ['m'], widths: { m: 300 }, body: [root] });
  let has = false; // the frames carry legs (the crank-level rig): the card wants to show. Through card.show, so its × and Components
  card.show(false); // still decide (it set root.hidden itself every frame: the × did nothing, user 11-30)

  return {
    card,
    /** hello.moveLimits (host/hostframe.py): the inputs' bounds, and what the move is checked against */
    hello(m) {
      lim = m.moveLimits ?? null;
      if (!lim) return;
      to.min = String(lim.thetaDeg[0]); to.max = String(lim.thetaDeg[1]);
      peak.max = String(lim.peakMaxDegS);
    },
    /** the frame's legs block: { state, theta, note, run, … } (host/cranklevel/rigengine.py snapshot) */
    frame(legs) {
      if (has !== (legs !== undefined)) card.show(has = legs !== undefined);
      if (legs === undefined) return;
      legRows(legs.theta ?? [], legs.cmd ?? []).forEach((r, i) => {
        rows[i].th.textContent = fmt(r.theta);
        rows[i].cmd.textContent = fmt(r.cmd);
        rows[i].err.textContent = Number.isFinite(r.err) ? r.err.toFixed(2) : '–';
      });
      run.textContent = runText(legs.run);
      if (legs.note) say.textContent = legs.note;
    },
  };
}
