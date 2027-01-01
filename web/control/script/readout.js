// What the host said of the form's compile: the progress words or the reason it failed (a note), the verdict (diag.js), the six axes against time
// (plot.js) and the facts. Drawn from compileloop.js's state alone: the page keeps no copy of the routine's table.
import { el, num, put } from 'hwc/control/ui.js';
import { inlineNote } from 'hwc/control/notice/index.js';
import { facts, verdict } from './diag.js';
import { makePlot } from './plot.js';

/** @returns {{root: HTMLElement, paint: (state: any) => void}} */
export function makeReadout() {
  const status = inlineNote(1), verdictLine = el('div', { class: 'rverdict' }), grid = el('dl', { class: 'rfacts' });
  const plot = makePlot();
  const words = (s) => {
    if (s.phase === 'failed')
      return status.set(s.error, 'bad');
    if (s.phase === 'waiting')
      return status.set('Edited…');
    if (s.phase === 'compiling')
      return status.set(s.fraction != null ? `Checking ${num(s.fraction * 100, 0)} %` : 'Checking…');
    return status.clear();
  };
  return {
    root: el('div', { class: 'readout' }, status.root, verdictLine, plot.root, grid),
    paint(s) {
      const d = s.shown?.data ?? null, v = d ? verdict(d) : null;
      words(s);
      put(verdictLine, v?.text ?? '');
      verdictLine.dataset.tone = v?.tone ?? '';
      grid.replaceChildren(...(d ? facts(d).flatMap(([k, val]) => [el('dt', {}, k), el('dd', {}, val)]) : []));
      if (d)
        plot.draw(d.plot);
      else if (s.phase === 'idle' || s.phase === 'failed')
        plot.draw(null); // (an edit under way keeps the last curve on show: `shown` gates Save and Run, not the drawing)
    },
  };
}
