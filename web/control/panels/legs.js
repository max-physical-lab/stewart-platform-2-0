// The legs bench's card on the playground (the crank-level rig: frame.legs is there, the desk gets the card). Six legs: each one's
// theta, its command and the difference; a trim (± steps) per leg; a run (arrive or roundtrip to a theta, pause, resume); the working
// current (off only); the last outcome and the run's line. Every message is built by bench/legs.js (bounded as the host bounds it);
// this file is the DOM only. The host answers with frame.legs.note.
import { el } from '../ui.js';
import { PEAK_MAX, currentMsg, legRows, moveMsg, pauseMsg, runText, startMsg, trimMsg, TRIM_STEPS } from '../bench/legs.js';

const fmt = (x) => (x === null || x === undefined ? '–' : x.toFixed(1));

/** @param {any} desk the playground's desk (win/desk.js: add) @param {(m: object) => void} send the link's send */
export function legsPanel(desk, send) {
  const say = el('p', { class: 'line' }, '');
  const table = el('table', { class: 'legs-table' });
  const rows = [];
  const trims = el('div', { class: 'legs-trim' });
  for (let leg = 0; leg < 6; leg += 1) {
    const cells = { th: el('td', {}, '–'), cmd: el('td', {}, '–'), err: el('td', {}, '–') };
    rows.push(cells);
    table.append(el('tr', {}, el('th', {}, `leg ${leg}`), cells.th, cells.cmd, cells.err,
      el('td', {}, ...TRIM_STEPS.map((d) => el('button', { type: 'button', class: 'trim', onclick: () => trim(leg, d) }, `${d > 0 ? '+' : ''}${d}`)))));
  }
  const to = el('input', { type: 'number', value: '40', min: '0', max: '95', step: '0.5', class: 'legs-to' });
  const peak = el('input', { type: 'number', value: '7', min: '0.1', max: '15', step: '0.5', class: 'legs-peak' });
  const ma = el('input', { type: 'number', value: '1000', min: '100', max: '3000', step: '50', class: 'legs-ma' });
  const run = el('p', { class: 'legs-run' }, 'no run');
  let state = 'unknown';

  function attempt(build) {
    try {
      send(build());
      say.textContent = '';
    } catch (e) {
      say.textContent = String(e.message ?? e);
    }
  }
  const trim = (leg, deg) => attempt(() => trimMsg(leg, deg));

  const controls = el('div', { class: 'legs-controls' },
    el('button', { type: 'button', onclick: () => attempt(() => startMsg({ mode: 'arrive', to: +to.value, peak: +peak.value })) }, 'arrive'),
    el('button', { type: 'button', onclick: () => attempt(() => startMsg({ mode: 'roundtrip', to: +to.value, peak: +peak.value })) }, 'roundtrip'),
    el('button', { type: 'button', onclick: () => attempt(() => moveMsg('all', +to.value, Math.min(1, +peak.value / PEAK_MAX))) }, 'move all'),
    el('button', { type: 'button', onclick: () => attempt(() => pauseMsg(false)) }, 'pause'),
    el('button', { type: 'button', onclick: () => attempt(() => pauseMsg(true)) }, 'resume'),
    el('button', { type: 'button', onclick: () => attempt(() => currentMsg(+ma.value, state)) }, 'current (off)'));
  const root = el('div', { class: 'legs-bench' }, table, trims, el('label', {}, 'to ', to, ' deg, peak ', peak, ' deg/s'), controls,
    el('label', {}, 'current ', ma, ' mA (all six)'), run, say);
  const card = desk.add({ id: 'legs', kind: 'card', title: 'Legs (crank-level)', sizes: ['m'], widths: { m: 300 }, body: [root] });
  let has = false; // the frames carry legs (the crank-level rig): the card wants to show. Through card.show, so its × and Components
  card.show(false); // still decide (it set root.hidden itself every frame: the × did nothing, user 11-30)

  return {
    card,
    /** the frame's legs block: { state, theta, note, run, … } (host/crankmode.py snapshot) */
    frame(legs) {
      if (has !== (legs !== undefined)) card.show(has = legs !== undefined);
      if (legs === undefined) return;
      state = legs.state ?? 'unknown';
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
