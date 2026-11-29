// The Calibrate workspace's jobs card (docs/unify-plan/06 P3.8, 12 §3.5): one row per calibration step the host lists (status.steps),
// with the step's state from status.jobs (phase, progress, error) and its Run button (calrun.step.run, widget cal-step-<id>). The
// Next step button is cal.next: the host picks the step, the page does not. The page shows what the host reports and computes nothing.
import { el, tag } from '../ui.js';

/** @param {{ send: (m: object) => void }} o */
export function jobsCard({ send }) {
  const list = el('ul', { class: 'jobs' });
  const rows = new Map(); // step name -> { li, text, run }: built once per step, so a frame does not replace a focused button
  const next = tag(el('button', { class: 'btn primary', type: 'button', onclick: () => send({ type: 'cal', action: 'next' }) }, 'Next step'),
    'cal.next', 'cal-next');
  const root = el('section', { class: 'jobs' }, el('div', { class: 'row' }, next), list);
  const row = (s) => {
    if (!rows.has(s)) {
      const text = el('span', {}, '');
      const run = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'calrun', action: 'step.run', step: s }) },
        'Run'), 'calrun.step.run', `cal-step-${s}`);
      rows.set(s, { li: el('li', {}, text, ' ', run), text, run });
    }
    return rows.get(s);
  };
  return {
    root,
    /** status.steps (the host's step names, in order), status.jobs[] ({name, phase, progress, error}) and the next step's gate */
    update(status) {
      const jobs = new Map((status?.jobs ?? []).map((j) => [j.name, j]));
      const steps = status?.steps ?? [];
      list.replaceChildren(...steps.map((s) => {
        const r = row(s), j = jobs.get(s) ?? {};
        r.li.className = j.error ? 'alarm' : '';
        r.text.textContent = `${s} · ${j.phase ?? '–'}${j.progress == null ? '' : ` · ${Math.round(100 * j.progress)}%`}${j.error ? ` · ${j.error}` : ''}`;
        return r.li;
      }));
      next.disabled = !status?.gates?.next?.ok;
      next.title = status?.gates?.next?.why ?? '';
    },
  };
}
