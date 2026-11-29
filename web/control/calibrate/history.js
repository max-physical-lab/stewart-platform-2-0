// The Calibrate card's history (docs/unify-plan/06 P3.8, 12 §3.5): the file's revs (cal.history: rev, at, actor, reason, keys), what a
// rev changed (cal.diff: the keys' old and new values, the row is its control: cal-history), and Restore (calrun.restore: the file as it
// was at a rev, as a new rev; off only). Restore is two presses, the way the Release is; the host says what it refuses.
import { el, tag } from '../ui.js';

/** @param {{ send: (m: object) => void, rev: () => (number | undefined) }} o */
export function historyCard({ send, rev }) {
  const list = el('ul', { class: 'cal-hist' }), words = el('p', { class: 'cal-note' }, '');
  const refresh = tag(el('button', { class: 'btn sm', type: 'button', onclick: () => send({ type: 'cal', action: 'history', limit: 50 }) },
    'History'), 'cal.history', 'cal-history');
  const root = el('section', { class: 'cal-history-card' }, el('div', { class: 'cal-row' }, refresh), list, words);
  let armed = null; // the rev a Restore waits to confirm: its second press sends it
  return {
    root,
    /** cal.history's data: [{rev, at, actor, reason, keys}], oldest first */
    set(revs) {
      list.replaceChildren(...(revs ?? []).slice().reverse().map((r) => {
        const diff = tag(el('button', { class: 'btn quiet sm', type: 'button', onclick: () => send({ type: 'cal', action: 'diff', a: r.rev - 1, b: r.rev }) },
          `rev ${r.rev}`), 'cal.diff', 'cal-history');
        const restore = tag(el('button', { class: 'btn sm', type: 'button' }, 'Restore'), 'calrun.restore', 'cal-restore');
        restore.addEventListener('click', () => {
          if (armed !== r.rev) { armed = r.rev; restore.textContent = 'Confirm restore'; setTimeout(() => { if (armed === r.rev) { armed = null; restore.textContent = 'Restore'; } }, 3000); return; }
          armed = null;
          send({ type: 'calrun', action: 'restore', rev: r.rev, expect_rev: rev() });
        });
        return el('li', {}, diff, ` ${r.reason ?? ''} · ${(r.keys ?? []).length} keys `, restore);
      }));
    },
    /** cal.diff's data: {key: [old, new]} */
    diff(d) {
      const lines = Object.entries(d ?? {}).map(([k, [a, b]]) => `${k}: ${JSON.stringify(a)} → ${JSON.stringify(b)}`);
      words.textContent = lines.length ? lines.join(' · ') : 'no change';
    },
  };
}
