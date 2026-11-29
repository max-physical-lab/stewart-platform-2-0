// The Calibrate workspace's history card (docs/unify-plan/06 P3.8, 12 §3.5): the revisions the host kept (cal.history), a row's diff
// from the one before (cal.diff: the row is its control: cal-history), and Restore (calrun.restore: drives nothing, but it writes the
// file: off only, and two presses, the way Release is). The page shows what the host says; it computes no diff itself.
import { el, tag } from '../ui.js';

/** @param {{ send: (m: object) => void }} o */
export function historyCard({ send }) {
  const list = el('ul', { class: 'hist' });
  const refresh = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'cal', action: 'history', limit: 50 }) },
    'History'), 'cal.history', 'cal-history');
  const root = el('section', { class: 'history' }, el('div', { class: 'row' }, refresh), list);
  let armed = null; // the revision a Restore is waiting to confirm: the second press sends it
  return {
    root,
    /** cal.history's revs[] ({rev, t, reason, by}) and the restore gate */
    update(status) {
      const revs = status?.history ?? [];
      list.replaceChildren(...revs.map((r) => {
        const diff = tag(el('button', { class: 'btn quiet sm', type: 'button', onclick: () => send({ type: 'cal', action: 'diff', a: r.rev - 1, b: r.rev }) },
          `rev ${r.rev}`), 'cal.diff', 'cal-history');
        const restore = tag(el('button', { class: 'btn sm', type: 'button' }, 'Restore'), 'calrun.restore', 'cal-restore');
        restore.disabled = !status?.gates?.restore?.ok;
        restore.title = status?.gates?.restore?.why ?? '';
        restore.onclick = () => {
          if (armed !== r.rev) { armed = r.rev; restore.textContent = 'Confirm restore'; setTimeout(() => { armed = null; restore.textContent = 'Restore'; }, 3000); return; }
          armed = null;
          send({ type: 'calrun', action: 'restore', rev: r.rev, expect_rev: status.rev });
        };
        return el('li', {}, diff, ` ${r.reason ?? ''} `, restore);
      }));
    },
  };
}
