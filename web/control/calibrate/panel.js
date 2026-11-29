// The Calibrate workspace (docs/unify-plan/06 P3.8): a window of runbook cards over the calibration the host holds. The header's
// Status (cal.status) is an observation: free of the lease, every kind. The cards are legs (legs.js), history (history.js) and jobs
// (jobs.js). The frame's cal block is the status; the page runs no calibration logic and no threshold (status.limits is the host's).
// Skeleton: the layout and the verb tags. It is not yet in PLAN or main.js; P3.5 supplies the verbs and the status it reads.
import { el, tag } from '../ui.js';
import { legsCard } from './legs.js';
import { historyCard } from './history.js';
import { jobsCard } from './jobs.js';

/** @param {object} desk (win/desk.js makeDesk) @param {{ send: (m: object) => void }} o */
export function calibratePanel(desk, { send }) {
  const status = tag(el('button', { class: 'btn', type: 'button', onclick: () => send({ type: 'cal', action: 'status' }) }, 'Status'),
    'cal.status', 'cal-header');
  const legs = legsCard({ send }), history = historyCard({ send }), jobs = jobsCard({ send });
  const win = desk.add({ id: 'calibrate', kind: 'panel', title: 'Calibrate', sizes: ['m'], widths: { m: 300 },
    end: [status], body: [legs.root, history.root, jobs.root] });
  return {
    /** shown on the calibrate workspace only */
    show: (on) => win.show(on),
    /** a frame's cal block: the cal status (rev, legs, history, jobs, gates) */
    frame(cal) { legs.update(cal); history.update(cal); jobs.update(cal); },
  };
}
