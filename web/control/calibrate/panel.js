// The Calibrate workspace (docs/unify-plan/06 P3.8): one tab in the top bar (cal.status's header) that shows two windows: the card (legs,
// history, job) and the runbook strip at the bottom. Its reads (cal.status, cal.job, and cal.history on open) poll only while it is shown;
// every calrun reply is followed by the reads, so the page shows what the host now holds. Replies come in through reply(m) (link.js).
import { el, tag } from '../ui.js';
import { legsCard } from './legs.js';
import { historyCard } from './history.js';
import { jobCard } from './job.js';
import { runbookStrip } from './runbook.js';

const POLL_MS = 1500;

/** @param {object} desk (win/desk.js makeDesk) @param {{ send: (m: object) => void }} o */
export function calibratePanel(desk, { send }) {
  let st = null, job = null, shown = false, timer = 0;
  const rev = () => st?.rev;
  const legs = legsCard({ send, rev }), hist = historyCard({ send, rev }), jobs = jobCard({ send }), strip = runbookStrip();
  const card = desk.add({ id: 'calibrate', kind: 'card', title: 'Calibrate', sizes: ['m'], widths: { m: 340 },
    body: [legs.root, hist.root, jobs.root] });
  const run = desk.add({ id: 'runbook', kind: 'card', title: 'Calibrate · runbook', sizes: ['m'], widths: { m: 1000 }, body: [strip.root] });
  card.show(false); run.show(false);
  const reads = () => { send({ type: 'cal', action: 'status' }); send({ type: 'cal', action: 'job' }); };
  const refresh = () => { legs.update(st); strip.update(st, job); };
  const tab = tag(el('button', { class: 'opt', type: 'button', 'aria-selected': 'false', onclick: () => toggle(!shown) }, 'Calibrate'),
    'cal.status', 'cal-header');
  function toggle(on) {
    shown = on;
    card.show(on); run.show(on);
    tab.setAttribute('aria-selected', String(on));
    clearInterval(timer);
    if (on) { reads(); send({ type: 'cal', action: 'history', limit: 50 }); timer = setInterval(reads, POLL_MS); }
  }
  return {
    tab,
    /** a reply from the host: cal (a read's data) or calrun (a write's ok; the reads follow it) */
    reply(m) {
      if (m.type === 'cal' && m.action === 'status') { st = m.data; refresh(); }
      else if (m.type === 'cal' && m.action === 'job') { job = m.data; jobs.update(job); strip.update(st, job); }
      else if (m.type === 'cal' && m.action === 'history') hist.set(m.data);
      else if (m.type === 'cal' && m.action === 'diff') hist.diff(m.data);
      else if (m.type === 'calrun' && shown) { reads(); send({ type: 'cal', action: 'history', limit: 50 }); }
    },
  };
}
