// The Calibrate card's job: the current calibration job (cal.job: jid, state, stage, fraction, log),
// the fit of recorded boards (calrun.fit: step over recording names) and the lens record (calrun.lens.record: a name and seconds; no
// machine moves). The host runs one job at a time and says so (its refusal). The fit's steps and the record's seconds are the host's
// (hello.verbs: the row's choices, bounds and default), read when the card updates: the card is built before the hello arrives.
import { el, tag } from '../ui.js';
import { heading } from './legs.js';
import { rowOf, sendVerb } from '../verbmsg.js';

// the Fit button's tag follows the step: each widget is a literal tag() call, so tests/control_tags.mjs checks it against the row's enum
const FIT_TAG = {
  lens: (b) => tag(b, 'calrun.fit', 'cal-fit-lens'),
  selfcal: (b) => tag(b, 'calrun.fit', 'cal-fit-selfcal'),
  baseline: (b) => tag(b, 'calrun.fit', 'cal-fit-baseline'),
  geom: (b) => tag(b, 'calrun.fit', 'cal-fit-geom'),
};

/** @param {{ send: (m: object) => void }} o */
export function jobCard({ send }) {
  const line = el('p', { class: 'cal-note' }, 'no calibration job');
  const step = el('select', { 'aria-label': 'fit step', class: 'cal-field' });
  const recs = el('input', { 'aria-label': 'recordings', placeholder: 'recordings, comma-separated', class: 'cal-field grow' });
  const fit = FIT_TAG.lens(el('button', { class: 'btn sm', type: 'button',
    onclick: () => sendVerb(send, 'calrun', 'fit', { step: step.value, recs: recs.value }) }, 'Fit'));
  step.addEventListener('change', () => FIT_TAG[step.value]?.(fit));
  const name = el('input', { 'aria-label': 'lens name', placeholder: 'lens name', class: 'cal-field grow' });
  const rec = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => sendVerb(send, 'calrun', 'lens.record', { name: name.value }) },
    'Record lens'), 'calrun.lens.record', 'cal-lens-record');
  const root = el('section', { class: 'cal-job' }, heading('Fit'), line, el('div', { class: 'cal-row' }, step, recs, fit), el('div', { class: 'cal-row' }, name, rec));
  // the step list is the fit row's enum: filled once the hello's rows are there (a no-op after, and while the list is unchanged)
  const steps = () => {
    const list = rowOf('calrun', 'fit')?.choices?.step ?? [];
    if (list.length === step.children.length) return;
    step.replaceChildren(...list.map((s) => el('option', { value: s }, s)));
    if (list.length) FIT_TAG[step.value]?.(fit);
  };
  return {
    root,
    /** cal.job's data: null (none yet) or {jid, state, stage, fraction, log} */
    update(j) {
      steps();
      line.textContent = j ? `job ${j.jid} · ${j.state}${j.stage ? ` · ${j.stage}` : ''}${j.fraction == null ? '' : ` · ${Math.round(100 * j.fraction)}%`}`
        : 'no calibration job';
    },
  };
}
