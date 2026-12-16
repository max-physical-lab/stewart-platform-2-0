// The Calibrate card's history: the file's revs (cal.history: rev, at, actor, reason, keys), what a
// rev changed (cal.diff: the keys' old and new values, the row is its control: cal-history), and Restore (calrun.restore: the file as it
// was at a rev, as a new rev; off only). Restore is two presses, the way the Release is; the host says what it refuses.
import { bindLock, unbindLock } from '../gate/bind.js';
import { openGate } from '../gate/gate.js';
import { arming, button, el, tag } from '../ui.js';
import { inlineNote } from '../notice/index.js';
import { notice } from '../notice/index.js';
import { policy } from '../policy.js';
import { cmd } from '../proto/cmd.js';
import { heading } from './legs.js';

// `at` is the rev's UTC stamp (host/cal/calhist.py): shown in the page's own time, month-day hour:minute
const when = (at) => {
  const d = new Date(at ?? NaN);
  if (Number.isNaN(d.getTime()))
    return '';
  const p = (n) => String(n).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
};

/** @param {{ send: (m: object) => void, rev: () => (number | undefined), gate?: import('../gate/gate.js').Gate }} o */
export function historyCard({ send, rev, gate = openGate() }) {
  const list = el('ul', { class: 'cal-hist' }), words = inlineNote(1); // the card's words line (form 1): a refusal is alert, a diff is a reading
  words.root.classList.add('cal-diff');
  words.root.hidden = true;
  // a refused command is said on this card (its words line), as the host says it
  const refused = (r) => {
    words.set(r.message, 'bad');
    words.root.hidden = false;
  };
  const refresh = bindLock(tag(button('Reload', () => cmd.run(send, 'cal', 'history', { limit: 50 }, refused), { variant: 'quiet', size: 'sm', title: 'read the file\'s revs now' }),
    'cal.history', 'cal-history'), gate, 'cal.history');
  const root = el('section', { class: 'cal-history-card' }, heading('History', refresh), list, words.root);
  const arm = arming(); // the two presses: the first arms a rev's Restore, the second within policy.notice.arm sends it
  const armWindow = notice({ ms: policy.notice.arm }); // the armed window's timer (form 4): its end un-arms the button
  let revert = () => {}; // the armed Restore's label, put back as it was
  let picked = null; // the row whose diff is shown
  let bound = []; // the rows' bound nodes: unbound when the rows are redrawn
  return {
    root,
    /** cal.history's data: [{rev, at, actor, reason, keys}], oldest first */
    set(revs) {
      bound.forEach(unbindLock);
      bound = [];
      list.replaceChildren(...(revs ?? []).slice().reverse().map((r) => {
        const n = (r.keys ?? []).length;
        const li = el('li', {});
        const diff = bindLock(tag(button(`rev ${r.rev}`, () => {
          picked?.removeAttribute('aria-current'); // the picked row's state (calibrate.css paints li[aria-current])
          picked = li;
          li.setAttribute('aria-current', 'true');
          cmd.run(send, 'cal', 'diff', { a: r.rev - 1, b: r.rev }, refused);
        }, { variant: 'quiet', size: 'sm', title: `what rev ${r.rev} changed`, attrs: { class: 'cal-rev' } }), 'cal.diff', 'cal-history'), gate, 'cal.diff');
        const restore = bindLock(tag(button('Restore', () => {
          if (!arm.press(r.rev)) {
            revert();
            revert = () => {
              restore.textContent = 'Restore';
              restore.classList.remove('danger');
            };
            restore.textContent = 'Confirm';
            restore.classList.add('danger');
            armWindow.show(`restore rev ${r.rev}?`, { onEnd: () => {
              revert();
              revert = () => {};
              arm.disarm();
            } });
            return;
          }
          armWindow.clear();
          revert();
          revert = () => {};
          restore.textContent = 'Restore';
          restore.classList.remove('danger');
          cmd.run(send, 'calrun', 'restore', { rev: r.rev, expect_rev: rev() }, (r) => {
            words.set(r.message, 'bad');
            words.root.hidden = false;
          });
        }, { variant: 'quiet', size: 'sm', title: `the file as it was at rev ${r.rev}, as a new rev (drives off)` }), 'calrun.restore', 'cal-restore'), gate, 'calrun.restore');
        bound.push(diff, restore);
        const meta = [when(r.at), r.actor, `${n} key${n === 1 ? '' : 's'}`].filter(Boolean).join(' · ');
        li.append(diff, el('div', { class: 'cal-what' }, el('span', { class: 'why', title: r.reason ?? '' }, r.reason ?? '—'), el('span', { class: 'meta' }, meta)), restore);
        return li;
      }));
    },
    /** cal.diff's data: {from, to, changed: {key: {from, to}}} */
    diff(d) {
      const lines = Object.entries(d?.changed ?? {}).map(([k, v]) => `${k}: ${JSON.stringify(v.from)} → ${JSON.stringify(v.to)}`);
      words.set(lines.length ? [`rev ${d.from} → ${d.to}`, ...lines].join('\n') : 'no change');
      words.root.hidden = false;
    },
  };
}
