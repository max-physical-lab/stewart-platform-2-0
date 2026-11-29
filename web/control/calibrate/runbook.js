// The runbook strip (docs/unify-plan/06 P3.8, U-P3-1 = B: the bottom strip): a linear flow of steps, rendered from data. It takes any
// list of steps ({title, detail, done}) and marks the first one not done as next; it has no controls of its own (the card does the
// writes, so each verb has one control). The calibration's six tiles are read from what the host reports (calibrationSteps); the
// host's own next step (cal.next, ident/steps.next_info) is said in words above them (next(info)). The tiles follow the bring-up's
// order once the host sends it; until then they are this list's, and the renderer does not change.
import { el } from '../ui.js';

/** the calibration's six steps, each done from the host's own fields: zero (zero set), current (current_ma), trim (zero set, no trim
 *  pending), record and fit (the job's state), sign-off (sign.ok). The page derives nothing from the calibration itself. */
export function calibrationSteps(st, j) {
  return [
    { title: 'Zero', detail: 'calrun.zero.apply · manual', done: st?.zero != null },
    { title: 'Current', detail: 'calrun.current · drives off', done: st?.current_ma != null },
    { title: 'Trim', detail: 'calrun.trim · crank level', done: st?.zero != null && !st?.trim_pending },
    { title: 'Record', detail: 'calrun.lens.record · hand-held board', done: j?.state === 'done' },
    { title: 'Fit', detail: 'calrun.fit · lens | selfcal | baseline', done: j?.state === 'done' && j?.stage === 'fit' },
    { title: 'Sign off', detail: 'calrun.signoff · you, at the playground', done: st?.sign?.ok === true },
  ];
}

export function runbookStrip() {
  const ol = el('ol', { class: 'cal-hstep' }), says = el('p', { class: 'cal-note' }, 'next: –');
  const root = el('section', { class: 'cal-runbook' }, says, ol);
  let key = '';
  return {
    root,
    /** cal.next's answer (steps.next_info: {step, title, human, gate}; null: all done): the host's next step, in words */
    next(info) {
      says.textContent = info ? `next (host): ${info.step} · ${info.title} — ${info.human} · gate: ${info.gate}` : 'all steps done (host)';
    },
    /** steps: [{title, detail, done}] in order; the first not done is next, the rest wait */
    set(steps) {
      const next = steps.findIndex((s) => !s.done);
      const k = steps.map((s, i) => `${s.title}:${s.done ? 1 : i === next ? 'n' : 0}`).join('|');
      if (k === key) return; // the same flow: the tiles stay (a button's focus survives a frame)
      key = k;
      ol.replaceChildren(...steps.map((s, i) => {
        const state = s.done ? 'done' : i === next ? 'next' : 'waits';
        return el('li', { class: `cal-step ${state}`, 'data-step': i + 1 }, el('span', { class: 'cal-n' }, String(i + 1)),
          el('span', {}, s.title, el('small', {}, s.detail ?? '')), el('span', { class: 'cal-chip' }, state === 'done' ? 'done' : state === 'next' ? 'next' : 'waits'));
      }));
    },
  };
}
