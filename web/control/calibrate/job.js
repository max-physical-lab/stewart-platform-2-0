// The Calibrate card's job (docs/unify-plan/06 P3.5b, 12 §3.5): the current calibration job (cal.job: jid, state, stage, fraction, log),
// the fit of recorded boards (calrun.fit: lens | selfcal | baseline over recording names) and the lens record (calrun.lens.record: a name
// and seconds; no machine moves). The host runs one job at a time and says so (its refusal).
import { el, tag } from '../ui.js';

const STEPS = ['lens', 'selfcal', 'baseline'];

/** @param {{ send: (m: object) => void }} o */
export function jobCard({ send }) {
  const line = el('p', { class: 'sk-note' }, 'no calibration job');
  const step = el('select', { 'aria-label': 'fit step', class: 'sk-field' }, ...STEPS.map((s) => el('option', { value: s }, s)));
  const recs = el('input', { 'aria-label': 'recordings', placeholder: 'recording names, comma-separated', class: 'sk-field' });
  const fit = tag(el('button', { class: 'btn', type: 'button', onclick: () => send({ type: 'calrun', action: 'fit', step: step.value, recs: recs.value }) },
    'Fit'), 'calrun.fit', 'cal-fit-lens');
  step.addEventListener('change', () => fit.setAttribute('data-widget', `cal-fit-${step.value}`));
  const name = el('input', { 'aria-label': 'lens name', placeholder: 'lens name', class: 'sk-field' });
  const rec = tag(el('button', { class: 'btn', type: 'button', onclick: () => send({ type: 'calrun', action: 'lens.record', name: name.value, seconds: 120 }) },
    'Record lens'), 'calrun.lens.record', 'cal-lens-record');
  const root = el('section', { class: 'job' }, line, el('div', { class: 'row' }, step, recs, fit), el('div', { class: 'row' }, name, rec));
  return {
    root,
    /** cal.job's data: null (none yet) or {jid, state, stage, fraction, log} */
    update(j) {
      line.textContent = j ? `job ${j.jid} · ${j.state}${j.stage ? ` · ${j.stage}` : ''}${j.fraction == null ? '' : ` · ${Math.round(100 * j.fraction)}%`}`
        : 'no calibration job';
    },
  };
}
