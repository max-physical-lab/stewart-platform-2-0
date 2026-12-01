// The Calibrate card's history: the file's revs (cal.history: rev, at, actor, reason, keys), what a
// rev changed (cal.diff: the keys' old and new values, the row is its control: cal-history), and Restore (calrun.restore: the file as it
// was at a rev, as a new rev; off only). Restore is two presses, the way the Release is; the host says what it refuses.
import { el, tag } from '../ui.js';
import { sendVerb } from '../verbmsg.js';
import { heading } from './legs.js';

// `at` is the rev's UTC stamp (host/cal/calhist.py): shown in the page's own time, month-day hour:minute
const when = (at) => {
  const d = new Date(at ?? NaN);
  if (Number.isNaN(d.getTime())) return '';
  const p = (n) => String(n).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
};

/** @param {{ send: (m: object) => void, rev: () => (number | undefined) }} o */
export function historyCard({ send, rev }) {
  const list = el('ul', { class: 'cal-hist' }), words = el('pre', { class: 'cal-diff', hidden: '' });
  const refresh = tag(el('button', { class: 'btn quiet sm', type: 'button', title: 'read the file\'s revs now', onclick: () => sendVerb(send, 'cal', 'history', { limit: 50 }) },
    'Reload'), 'cal.history', 'cal-history');
  const root = el('section', { class: 'cal-history-card' }, heading('History', refresh), list, words);
  let armed = null; // the rev a Restore waits to confirm: its second press sends it
  let picked = null; // the row whose diff is shown
  return {
    root,
    /** cal.history's data: [{rev, at, actor, reason, keys}], oldest first */
    set(revs) {
      list.replaceChildren(...(revs ?? []).slice().reverse().map((r) => {
        const n = (r.keys ?? []).length;
        const li = el('li', {});
        const diff = tag(el('button', { class: 'btn quiet sm cal-rev', type: 'button', title: `what rev ${r.rev} changed`, onclick: () => {
          picked?.classList.remove('on');
          picked = li;
          li.classList.add('on');
          sendVerb(send, 'cal', 'diff', { a: r.rev - 1, b: r.rev });
        } }, `rev ${r.rev}`), 'cal.diff', 'cal-history');
        const restore = tag(el('button', { class: 'btn quiet sm', type: 'button', title: `the file as it was at rev ${r.rev}, as a new rev (drives off)` }, 'Restore'),
          'calrun.restore', 'cal-restore');
        restore.addEventListener('click', () => {
          if (armed !== r.rev) {
            armed = r.rev; restore.textContent = 'Confirm'; restore.classList.add('danger');
            setTimeout(() => { if (armed === r.rev) { armed = null; restore.textContent = 'Restore'; restore.classList.remove('danger'); } }, 3000);
            return;
          }
          armed = null;
          restore.textContent = 'Restore'; restore.classList.remove('danger');
          sendVerb(send, 'calrun', 'restore', { rev: r.rev, expect_rev: rev() }, (e) => { words.textContent = String(e.message ?? e); words.hidden = false; });
        });
        const meta = [when(r.at), r.actor, `${n} key${n === 1 ? '' : 's'}`].filter(Boolean).join(' · ');
        li.append(diff, el('div', { class: 'cal-what' }, el('span', { class: 'why', title: r.reason ?? '' }, r.reason ?? '—'), el('span', { class: 'meta' }, meta)), restore);
        return li;
      }));
    },
    /** cal.diff's data: {key: [old, new]} */
    diff(d) {
      const lines = Object.entries(d ?? {}).map(([k, [a, b]]) => `${k}: ${JSON.stringify(a)} → ${JSON.stringify(b)}`);
      words.textContent = lines.length ? lines.join('\n') : 'no change';
      words.hidden = false;
    },
  };
}
