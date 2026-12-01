// The Calibrate window (the Calibration group of Components, library.js), two modes (user 11-30):
//   Manual  the legs (zero, turns, current, trims), the history and the job: the calibration file and its writes (legs.js, history.js, job.js)
//   Vision  where the camera sees the plate against each leg's reading, Live (a timeline) or Off (Measure, a table): vision.js
// Vision is offered where the machine has it (hello.verbs carries cal.vision: the real machine and the emulator, not the simulation).
// The bring-up's step list is the agent's (cal next, ident.bringup), not on the page. This module only reads while the window is on the
// desk (active(on)): the mode's reads poll, and cal.history comes on open. Every calrun reply is followed by the reads. Replies come in
// through reply(m) (link.js).
import { has } from '../status.js';
import { el } from '../ui.js';
import { sendVerb } from '../verbmsg.js';
import { historyCard } from './history.js';
import { jobCard } from './job.js';
import { legsCard } from './legs.js';
import { visionCal } from './vision.js';

const POLL_MS = 1500;
const KEY = 'stewart.calibrate.mode';

/** @param {object} desk (the library's desk: win/desk.js, library.js) @param {{ send: (m: object) => void }} o */
export function calibratePanel(desk, { send }) {
  let st = null, job = null, on = false, timer = 0, hasVision = false;
  let mode = (() => { try { return localStorage.getItem(KEY) === 'vision' ? 'vision' : 'manual'; } catch { return 'manual'; } })();
  const rev = () => st?.rev;
  const legs = legsCard({ send, rev }), hist = historyCard({ send, rev }), jobs = jobCard({ send }), vision = visionCal({ send });
  const manual = el('section', { class: 'cal-manual' }, legs.root, hist.root, jobs.root);
  const pill = (id, label, title) => el('button', { type: 'button', title, 'data-mode': id, onclick: () => pick(id) }, label);
  const pills = { manual: pill('manual', 'Manual', 'the calibration file: zero, turns, current, trims, its history'),
    vision: pill('vision', 'Vision', 'the camera against each leg\'s reading: Live or a measurement') };
  const seg = el('div', { class: 'seg sm cal-modes', role: 'tablist' }, pills.manual, pills.vision);
  desk.add({ id: 'calibrate', kind: 'card', title: 'Calibrate', sizes: ['m', 'l'], widths: { m: 340, l: 520 }, body: [seg, manual, vision.root] });

  // a read before the hello's rows is not sent (there is no row to build it from yet; the hello's poll follows)
  const read = (action, values) => sendVerb(send, 'cal', action, values, () => {});
  const reads = () => {
    if (mode === 'vision') vision.read();
    else { read('status'); read('job'); }
  };
  const poll = () => {
    clearInterval(timer);
    if (!on) return;
    reads();
    if (mode === 'manual') read('history', { limit: 50 });
    timer = setInterval(reads, POLL_MS);
  };
  const paint = () => {
    if (!hasVision) mode = 'manual';
    for (const [k, b] of Object.entries(pills)) b.classList.toggle('on', k === mode);
    pills.vision.disabled = !hasVision;
    pills.vision.title = hasVision ? 'the camera against each leg\'s reading: Live or a measurement' : 'this machine has no camera (the simulation)';
    manual.hidden = mode !== 'manual';
    vision.root.hidden = mode !== 'vision';
  };
  function pick(m) {
    if (m === mode || (m === 'vision' && !hasVision)) return;
    mode = m;
    try { localStorage.setItem(KEY, m); } catch { /* private window */ }
    paint();
    poll();
  }
  paint();
  return {
    /** hello: whether this machine has the vision calibration (hello.verbs: cal.vision) */
    hello(m) {
      hasVision = !!has(m, 'cal', 'vision');
      paint();
      poll();
    },
    /** the Calibrate window is on the desk (true) or not (false): reads poll only while it is */
    active(v) {
      if (v === on) return;
      on = v;
      poll();
    },
    /** a reply from the host: cal (a read's data) or calrun (a write's ok; the reads follow it) */
    reply(m) {
      if (m.type === 'cal' && String(m.action).startsWith('vision')) vision.update(m.data);
      else if (m.type === 'cal' && m.action === 'status') { st = m.data; legs.update(st); }
      else if (m.type === 'cal' && m.action === 'job') { job = m.data; jobs.update(job); }
      else if (m.type === 'cal' && m.action === 'history') hist.set(m.data);
      else if (m.type === 'cal' && m.action === 'diff') hist.diff(m.data);
      else if (m.type === 'calrun' && on) poll();
    },
  };
}
