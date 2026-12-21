// The Calibrate window (the Calibration group of Components, library.js), two modes (user 11-30):
//   Manual  the legs (zero, turns, current, trims), the history and the job: the calibration file and its writes (legs.js, history.js, job.js)
//   Vision  where the camera sees the plate against each leg's reading, Live (a timeline) or Off (Measure, a table): vision.js
// Vision is offered where the machine has it (hello.verbs carries cal.vision: the real machine and the emulator, not the simulation).
// The bring-up's step list is the agent's (cal next, ident.bringup), not on the page. This module only reads while the window is on the
// desk (active(on)): the mode's reads poll, and cal.history comes on open. Every calrun reply is followed by the reads. Replies come in
// through reply(m) (web/control/link.js).
import { policy } from '../policy.js';
import { openGate } from '../gate/gate.js';
import { has } from '../status.js';
import { el, seg } from '../ui.js';
import { inlineNote } from '../notice/index.js';
import { makeCard } from '../window/card.js';
import { cmd, quietBeforeHello } from '../proto/cmd.js';
import { inflight } from '../proto/inflight.js';
import { haveRows } from '../verbmsg.js';
import { historyCard } from './history.js';
import { jobCard } from './job.js';
import { legsCard } from './legs.js';
import { visionCal } from './vision.js';
import { wiringCard } from './wiring.js';

const KEY = 'stewart.calibrate.mode';

// the host's answer to a Stop of the calibration job (calrun job.stop) shows it (confirm.js: by reply); the card's own Stop is never a line
function replyStop(m) {
  if (m.type === 'calrun' && m.action === 'job.stop')
  inflight.reply('calrun.job.stop');
}

/** @param {object} desk (the library's desk: web/control/win/desk.js, library.js) @param {{ send: (m: object) => void, gate?: import('../gate/gate.js').Gate }} o */
export function calibratePanel(desk, { send, gate = openGate() }) {
  let st = null, job = null, on = false, timer = 0, hasVision = false;
  let mode = (() => {
    try {
    return localStorage.getItem(KEY) === 'vision' ? 'vision' : 'manual';
  } catch {
    return 'manual';
  }
  })();
  const rev = () => st?.rev;
  // the remembered mode shows only where the machine has the camera: the memory survives a page without it (a Vision-less first paint does not overwrite it)
  const shown = () => (hasVision ? mode : 'manual');
  const legs = legsCard({ send, gate }), hist = historyCard({ send, rev, gate }), jobs = jobCard({ send, gate });
  const said = inlineNote(); // the Manual section's status line: a poll the host's rows refuse says so here, once (not on the Now panel every POLL_MS)
  const manualSink = { say: (msg) => said.set(msg, msg ? 'bad' : undefined) };
  // the refused reads, by action, each with its text: a sink shows the last one still refused on it, so a recovered read leaves the
  // line on the next refused read's text (not blank, not stale); a mode change or a hello forgets them (a read no longer polled)
  const refusals = new Map();
  const sinkOf = (action) => (action === 'vision' ? vision : manualSink); // Vision's poll says on the Vision card (shown there), the rest on Manual
  const showOn = (s) => {
    const left = [...refusals].filter(([a]) => sinkOf(a) === s);
    s.say(left.at(-1)?.[1] ?? '');
  };
  const refuse = (action) => (r) => {
    refusals.delete(action);
    refusals.set(action, r.message);
    showOn(sinkOf(action));
  };
  const forget = () => {
    refusals.clear();
    manualSink.say('');
    vision.say('');
  };
  const vision = visionCal({ send, onRefuse: refuse('vision'), gate });
  const wiring = wiringCard({ send, gate, onRefuse: refuse('wiring') });
  const manual = el('section', { class: 'cal-manual' }, said.root, wiring.root, legs.root, hist.root, jobs.root);
  const modes = seg({ options: [
    { id: 'manual', label: 'Manual', title: 'the calibration file: zero, turns, current, trims, its history', attrs: { 'data-mode': 'manual' } },
    { id: 'vision', label: 'Vision', title: 'the camera against each leg\'s reading: Live or a measurement', attrs: { 'data-mode': 'vision' } }],
  value: mode, onChange: (m) => pick(m), size: 'sm', label: 'Calibrate mode' });
  modes.root.classList.add('cal-modes');
  makeCard(desk, { status: said, id: 'calibrate', title: 'Calibrate', sizes: ['m', 'l'], widths: { m: 340, l: 520 }, body: [modes.root, manual, vision.root] });

  // a read before the hello's rows is not sent (there is no row to build it from yet; the hello's poll follows): quiet until then only;
  // after it, a refusal (a row the host lacks) is the window's status line, keyed by its read: only that read's next reply clears it
  // (the other reads' replies, in the same tick, do not flicker it)
  const read = (action, values) => { // a read the gate holds (paused, and not taken: cal.job, cal.next) is not sent; the last reply stands
    if (!gate.why(`cal.${action}`))
      cmd.run(send, 'cal', action, values, haveRows() ? refuse(action) : quietBeforeHello);
  };
  const reads = () => {
    if (shown() === 'vision')
      vision.read();
    else {
      read('status');
      read('job');
    }
  };
  const poll = () => {
    policy.clear(timer);
    if (!on)
      return;
    reads();
    if (shown() === 'manual')
      read('history', { limit: 50 });
    timer = policy.every(reads, policy.calibrate.poll);
  };
  const paint = () => {
    modes.set(shown());
    modes.lock((id) => (id === 'vision' && !hasVision ? 'this machine has no camera (the simulation)' : null));
    manual.hidden = shown() !== 'manual';
    vision.root.hidden = shown() !== 'vision';
  };
  function pick(m) {
    if (m === mode || (m === 'vision' && !hasVision))
      return;
    mode = m;
    forget();
    try {
      localStorage.setItem(KEY, m);
    } catch { /* private window */ }
    paint();
    poll();
  }
  // the cal reads' replies by action (the registry's reads): each takes its data
  const onCal = {
    status: (d) => {
      st = d;
      legs.update(st);
    },
    job: (d) => {
      job = d;
      jobs.update(job);
    },
    history: (d) => hist.set(d),
    diff: (d) => hist.diff(d),
    wiring: (d) => wiring.show(d),
  };
  paint();
  return {
    /** hello: whether this machine has the vision calibration (the cal.vision row) */
    hello(_m) { // the bus's hello, unused: the rows are setVerbs' by the time this step runs
      hasVision = !!has('cal', 'vision');
      forget(); // the rows are the new hello's: an earlier refusal is not the same read's
      paint();
      poll();
    },
    status: said, // the window's one status line (web/control/window/defineWindow.js): the Manual section's
    /** a refused cal or calrun command (web/control/window/registry.js: the Calibrate window owns them): the Manual section's line */
    refused: (msg) => manualSink.say(msg),
    /** a Stop's report (the host's job_stopped, routed here by the registry): the card's outcome line (job.js) */
    stopped: (m) => jobs.stopped(m),
    /** the Calibrate window is on the desk (true) or not (false): reads poll only while it is */
    active(v) {
      if (v === on)
        return;
      on = v;
      poll();
    },
    /** a reply from the host: cal (a read's data) or calrun (a write's ok; the reads follow it) */
    reply(m) {
      replyStop(m);
      if (m.type === 'cal' && refusals.has(m.action)) {
        const s = sinkOf(m.action);
        refusals.delete(m.action);
        showOn(s);
      }
      if (m.type === 'cal' && String(m.action).startsWith('vision'))
        vision.update(m.data);
      else if (m.type === 'cal' && onCal[m.action])
        onCal[m.action](m.data);
      else if (m.type === 'calrun' && on)
        poll();
    },
  };
}
