// The Calibrate card's job (docs/unify-plan/06 P3.5b, 12 §3.5): the current calibration job (cal.job: jid, state, stage, fraction, log),
// the fit of recorded boards (calrun.fit: lens | selfcal | baseline over recording names) and the lens record (calrun.lens.record: a name
// and seconds; no machine moves). The host runs one job at a time and says so (its refusal).
import { el, tag } from '../ui.js';
import { heading } from './legs.js';

const STEPS = ['lens', 'selfcal', 'baseline'];
// the Fit button's tag follows the step: each widget is a literal tag() call, so tests/control_tags.mjs checks it against the row's enum
const FIT_TAG = {
  lens: (b) => tag(b, 'calrun.fit', 'cal-fit-lens'),
  selfcal: (b) => tag(b, 'calrun.fit', 'cal-fit-selfcal'),
  baseline: (b) => tag(b, 'calrun.fit', 'cal-fit-baseline'),
};

/** @param {{ send: (m: object) => void }} o */
export function jobCard({ send }) {
  const line = el('p', { class: 'cal-note' }, 'no calibration job');
  const step = el('select', { 'aria-label': 'fit step', class: 'cal-field' }, ...STEPS.map((s) => el('option', { value: s }, s)));
  const recs = el('input', { 'aria-label': 'recordings', placeholder: 'recordings, comma-separated', class: 'cal-field grow' });
  const fit = FIT_TAG.lens(el('button', { class: 'btn sm', type: 'button',
    onclick: () => send({ type: 'calrun', action: 'fit', step: step.value, recs: recs.value }) }, 'Fit'));
  step.addEventListener('change', () => FIT_TAG[step.value](fit));
  const name = el('input', { 'aria-label': 'lens name', placeholder: 'lens name', class: 'cal-field grow' });
  const rec = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'lens.record', name: name.value, seconds: 120 }) },
    'Record lens'), 'calrun.lens.record', 'cal-lens-record');
  const root = el('section', { class: 'cal-job' }, heading('Fit'), line, el('div', { class: 'cal-row' }, step, recs, fit), el('div', { class: 'cal-row' }, name, rec));
  return {
    root,
    /** cal.job's data: null (none yet) or {jid, state, stage, fraction, log} */
    update(j) {
      line.textContent = j ? `job ${j.jid} · ${j.state}${j.stage ? ` · ${j.stage}` : ''}${j.fraction == null ? '' : ` · ${Math.round(100 * j.fraction)}%`}`
        : 'no calibration job';
    },
  };
}
