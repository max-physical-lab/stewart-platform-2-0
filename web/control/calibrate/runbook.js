// The runbook strip (docs/unify-plan/06 P3.8, U-P3-1 = B: the bottom strip): the bring-up's steps as the host lists them (cal next, all:
// ident/steps.py step_list), in their order, each with its title, the human part and its gate. The host's status decides each step's
// state (done; failed and stale are said as they are); the first step not done is the next one, the same answer as cal next and
// `python -m ident.bringup next`. The strip has no controls of its own (the card does the writes, each verb has one control), and it
// computes nothing: an empty list is no list yet.
import { el } from '../ui.js';

const WORDS = { todo: 'to do', done: 'done', failed: 'failed', stale: 'stale' };

/** @param {object[]} list the host's steps [{step, title, human, gate, status}] (null: not read yet) */
export function nextOf(list) {
  return (list ?? []).find((s) => s.status !== 'done') ?? null;
}

export function runbookStrip() {
  const says = el('p', { class: 'cal-note' }, 'bring-up: not read yet');
  const ol = el('ol', { class: 'cal-hstep' });
  const root = el('section', { class: 'cal-runbook' }, says, ol);
  let key = '';
  return {
    root,
    /** the host's list, in order (cal next, all); the same list again changes nothing (a focused button keeps its focus) */
    set(list) {
      const k = JSON.stringify(list ?? null);
      if (k === key) return;
      key = k;
      const next = nextOf(list);
      says.textContent = list == null ? 'bring-up: not read yet'
        : next ? `next: ${next.step} · ${next.title} — ${next.human} · gate: ${next.gate}` : 'every bring-up step is done';
      ol.replaceChildren(...(list ?? []).map((s, i) => {
        const state = s.status === 'done' ? 'done' : s === next ? 'next' : 'waits';
        return el('li', { class: `cal-step ${state}`, 'data-step': s.step }, el('span', { class: 'cal-n' }, String(i + 1)),
          el('span', {}, s.title, el('small', {}, s.human), el('small', {}, `gate: ${s.gate}`)),
          el('span', { class: 'cal-chip' }, s.status === 'failed' || s.status === 'stale' ? WORDS[s.status] : state === 'waits' ? 'waits' : state));
      }));
    },
  };
}
