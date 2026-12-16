// The Calibrate card's job: the current calibration job (cal.job: jid, state, stage, fraction, log),
// the fit of recorded boards (calrun.fit: step over recording names) and the lens record (calrun.lens.record: a name and seconds; no
// machine moves). The host runs one job at a time and says so (its refusal). The fit's steps and the record's seconds are the host's
// (hello.verbs: the row's choices, bounds and default), read when the card updates: the card is built before the hello arrives.
import { stateWord } from '../notice/index.js';
import { bindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { button, el, select, tag, textField } from '../ui.js';
import { inlineNote, notice } from '../notice/index.js';
import { heading } from './legs.js';
import { rowOf } from '../verbmsg.js';
import { cmd } from '../proto/cmd.js';

// the Fit button's tag follows the step: each widget is a literal tag() call, so tests/control_tags.mjs checks it against the row's enum
const FIT_TAG = {
  lens: (b) => tag(b, 'calrun.fit', 'cal-fit-lens'),
  selfcal: (b) => tag(b, 'calrun.fit', 'cal-fit-selfcal'),
  baseline: (b) => tag(b, 'calrun.fit', 'cal-fit-baseline'),
  stickers: (b) => tag(b, 'calrun.fit', 'cal-fit-stickers'),
};

// the Stop's outcome in words, from the host's job_stopped fields: 'Job stopped at <stage>. Calibration <not written | rev a -> b>.'
const stoppedWords = (m) => `Job stopped ${m.stage ? `at ${m.stage}` : 'before its first stage'}. Calibration ${m.written ? `rev ${m.rev_before} -> ${m.rev_after}` : 'not written'}.`;

/** @param {{ send: (m: object) => void, gate?: import('../gate/gate.js').Gate }} o */
export function jobCard({ send, gate = openGate() }) {
  const line = el('p', { class: 'cal-note' }, 'no calibration job');
  // a refused press is said on this card's own line (the job line is repainted by each poll, so it is not used for that)
  const said = inlineNote(), refuse = (r) => said.set(r.message, 'bad');
  const step = select({ text: 'fit step', hidden: true }, [], null, (v) => FIT_TAG[v]?.(fit), { attrs: { class: 'cal-field' } });
  const recs = textField({ label: { text: 'recordings', hidden: true }, placeholder: 'recordings, comma-separated', attrs: { class: 'cal-field grow' } });
  const fit = bindLock(FIT_TAG.lens(button('Fit', () => {
    said.set('');
    cmd.run(send, 'calrun', 'fit', { step: step.get(), recs: recs.get() }, refuse);
  }, { size: 'sm', title: 'fit the recorded boards with this step' })), gate, 'calrun.fit');
  const name = textField({ label: { text: 'lens name', hidden: true }, placeholder: 'lens name', attrs: { class: 'cal-field grow' } });
  const rec = bindLock(tag(button('Record lens', () => {
    said.set('');
    cmd.run(send, 'calrun', 'lens.record', { name: name.get() }, refuse);
  }, { size: 'sm', title: 'record the lens under this name; no machine moves' }), 'calrun.lens.record', 'cal-lens-record'), gate, 'calrun.lens.record');
  // the job's Stop (the host's calrun job.stop: the calibration job, or the lens record under way): shown while one runs. A stop is never
  // locked (gate: a stop row), and a refusal is its sticky cue (stopcue.js), not a line
  const stop = bindLock(tag(button('Stop job', () => {
    cmd.run(send, 'calrun', 'job.stop', {}, refuse);
  }, { size: 'sm',
    title: 'stop the calibration job or the lens record under way (its frames so far kept)' }), 'calrun.job.stop', 'cal-job-stop'), gate, 'calrun.job.stop');
  stop.hidden = true;
  // the Stop's outcome: one assertive line (the Stop's result, announced once), kept with no timer until the next job starts
  const outcome = notice({ level: 'assertive', className: 'cal-note cal-outcome' });
  let stopReport = null; // { job, ended }: the Stop's report while it stands; ended: the job has been seen to end since
  const root = el('section', { class: 'cal-job' }, heading('Fit'), el('div', { class: 'cal-row' }, line, stop), outcome.root, el('div', { class: 'cal-row' }, step.root, recs.root, fit),
    el('div', { class: 'cal-row' }, name.root, rec), said.root);
  // the step list is the fit row's enum: filled once the hello's rows are there (a no-op after, and while the list is unchanged);
  // the first step is chosen when the list is filled (as a browser selects the first option)
  let listed = '';
  const steps = () => {
    const list = rowOf('calrun', 'fit')?.choices?.step ?? [];
    const key = list.join('\n');
    if (key === listed)
      return;
    listed = key;
    step.options(list.map((s) => [s, s]), list[0] ?? null);
    if (list.length)
      FIT_TAG[step.get()]?.(fit);
  };
  return {
    root,
    /** the Stop's report (the host's job_stopped, routed here by the registry) */
    stopped(m) {
      stopReport = { job: m.job, ended: false };
      outcome.show(stoppedWords(m), { level: 'assertive' });
    },
    /** cal.job's data: null (none yet) or {jid, state, stage, fraction, log} */
    update(j) {
      steps();
      // a job that starts (a running one after the Stop's job ended, or another job) clears the Stop's line; a poll still showing the old job does not
      if (stopReport && j) {
        if (j.state !== 'running')
          stopReport.ended = true;
        else if (stopReport.ended || j.jid !== stopReport.job) {
        stopReport = null;
        outcome.clear();
      }
      }
      stop.hidden = j?.state !== 'running';
      stateWord(line, j ? `job ${j.jid} · ${j.state}${j.stage ? ` · ${j.stage}` : ''}${j.fraction == null ? '' : ` · ${Math.round(100 * j.fraction)}%`}`
        : 'no calibration job');
    },
  };
}
