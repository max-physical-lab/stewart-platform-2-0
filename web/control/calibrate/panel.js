// The Calibrate window (docs/unify-plan/06 P3.8; the Calibration group of Components, library.js): one card (legs, history, job). The
// bring-up's step list is the agent's (cal next, ident.bringup), not on the page (user 11-30). This module only reads while the window is
// on the desk (active(on)): cal.status and cal.job poll, and cal.history comes on open. Every calrun reply is followed by the reads. Replies come in through reply(m) (link.js).
import { legsCard } from './legs.js';
import { historyCard } from './history.js';
import { jobCard } from './job.js';

const POLL_MS = 1500;

/** @param {object} desk (the library's desk: win/desk.js, library.js) @param {{ send: (m: object) => void }} o */
export function calibratePanel(desk, { send }) {
  let st = null, job = null, on = false, timer = 0;
  const rev = () => st?.rev;
  const legs = legsCard({ send, rev }), hist = historyCard({ send, rev }), jobs = jobCard({ send });
  desk.add({ id: 'calibrate', kind: 'card', title: 'Calibrate', sizes: ['m'], widths: { m: 340 }, body: [legs.root, hist.root, jobs.root] });
  const reads = () => { send({ type: 'cal', action: 'status' }); send({ type: 'cal', action: 'job' }); };
  const refresh = () => legs.update(st);
  return {
    /** the Calibrate tab is shown (true) or left (false): reads poll only while it is */
    active(v) {
      if (v === on) return;
      on = v;
      clearInterval(timer);
      if (on) { reads(); send({ type: 'cal', action: 'history', limit: 50 }); timer = setInterval(reads, POLL_MS); }
    },
    /** a reply from the host: cal (a read's data) or calrun (a write's ok; the reads follow it) */
    reply(m) {
      if (m.type === 'cal' && m.action === 'status') { st = m.data; refresh(); }
      else if (m.type === 'cal' && m.action === 'job') { job = m.data; jobs.update(job); }
      else if (m.type === 'cal' && m.action === 'history') hist.set(m.data);
      else if (m.type === 'cal' && m.action === 'diff') hist.diff(m.data);
      else if (m.type === 'calrun' && on) { reads(); send({ type: 'cal', action: 'history', limit: 50 }); }
    },
  };
}
