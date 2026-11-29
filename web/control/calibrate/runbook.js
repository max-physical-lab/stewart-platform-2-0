// The Calibrate runbook (docs/unify-plan/06 P3.8, Lane D's ruling: the bottom strip, a linear six-step flow): progress at a glance, and
// no controls of its own (the card does the writes, so each verb has one control). A step's state is read from what the host reports:
// zero (the file's zero is set), current (current_ma), record and fit (the job's state), sign-off (sign.ok). Done steps are checked; the
// first step not done is the next one. The page derives nothing from the calibration itself.
import { el } from '../ui.js';

const STEPS = [
  { t: 'Zero', d: 'calrun.zero.apply · manual', done: (st) => st?.zero != null },
  { t: 'Current', d: 'calrun.current · drives off', done: (st) => st?.current_ma != null },
  { t: 'Trim', d: 'calrun.trim · crank level', done: (st) => st?.zero != null && !st?.trim_pending },
  { t: 'Record', d: 'calrun.lens.record · hand-held board', done: (_st, j) => j?.state === 'done' },
  { t: 'Fit', d: 'calrun.fit · lens | selfcal | baseline', done: (_st, j) => j?.state === 'done' && j?.stage === 'fit' },
  { t: 'Sign off', d: 'calrun.signoff · you, at the playground', done: (st) => st?.sign?.ok === true },
];

export function runbookStrip() {
  const tiles = STEPS.map((s, k) => {
    const chip = el('span', { class: 'cal-chip' }, '–'), tile = el('li', { class: 'cal-step', 'data-step': k + 1 }, el('span', { class: 'cal-n' }, String(k + 1)),
      el('span', {}, s.t, el('small', {}, s.d)), chip);
    return { tile, chip, s };
  });
  const root = el('section', { class: 'cal-runbook' }, el('ol', { class: 'cal-hstep' }, ...tiles.map((t) => t.tile)));
  return {
    root,
    /** the cal status and the current job (either may be null before the first read) */
    update(st, j) {
      const next = tiles.findIndex((t) => !t.s.done(st, j));
      tiles.forEach((t, k) => {
        const done = t.s.done(st, j);
        t.tile.className = `cal-step ${done ? 'done' : k === next ? 'next' : ''}`;
        t.chip.textContent = done ? 'done' : k === next ? 'next' : 'waits';
      });
    },
  };
}
