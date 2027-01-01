// Move (Move mode, on the Target window's last row: pose.js tail): set the
// target with the sliders (the ghost moves, the machine does not), then Go — the host plans a minimum-jerk move from
// its current setpoint, at rest (host/rules/plan.py), and runs it. One knob, speed: the
// fraction of the fastest move the drives allow (100 % = the plan's T_min).
// Whether the target and the way to it are clear is the host's to say (it certifies the whole way, host/served/realmove.py): a Go it refuses is said here. Go while the sliders' latest pose is still the
// host's to decide (target.js: answered, not yet sure) waits for that decision and goes to it, never to the
// target before it (Go right after the sliders were set sent the old target).
// The job's row (ui.js progressRow) is this Go's live progress: its planning (the host's stages as the frames say them, `certifying`:
// certified and planned off the host's tick, ~0.1 s, seconds for a way out), then the move; the card's status line says only why Go waits
// or was refused.
// How this page's Go ended is the host's record to say (host/served/jobs.py), asked by its job id once no move is under way, after a new connection
// too; the words go on the window's status line (tell): the card's own lines are off the screen in another mode.
import { num } from 'hwc/ui/format.js';
import { slider } from 'hwc/ui/index.js';
import { busy, busyAnnounce, button, el, lockNode, tag } from 'hwc/control/ui.js';
import { inlineNote, progress } from 'hwc/control/notice/index.js';
import { endWord, inflight } from 'hwc/control/proto/inflight.js';

/** Why the record says the plate is not at its target. */
function shortWords({ stopped, target, evidence }) {
  const { why, pose } = evidence.at(-1);
  if (why)
    return why;
  if (stopped)
    return 'stopped';
  if (!pose)
    return 'position not known';
  const off = (i) => num(Math.hypot(pose[i] - target[i], pose[i + 1] - target[i + 1], pose[i + 2] - target[i + 2]), 1);
  return `${off(0)} mm, ${off(3)}° off`;
}

const NOT_KNOWN = 'Last move: not known how it ended';

/** The words and the tone for this page's Go's record. */
function recordWords(r) {
  if (r.status === 'ended')
    return r.outcome === 'done' ? ['Last move arrived', 'ok'] : [`Last move did not arrive: ${shortWords(r)}`, 'bad'];
  if (r.status === 'not_sent')
    return ['Last move was refused', 'bad'];
  return [NOT_KNOWN, 'bad'];
}

// running() -> the host is connected; go(target, speed) sends the move; decided() -> the sliders' latest pose is decided
// (pose.js), and decision() is called by the caller each time one is; look(job) asks for the job's record (record() takes it), tell(text, tone)
// is the window's status line.
export function movePanel({ running, go: send, getTarget, decided = () => true, reason, look = (_job) => {}, tell = (_text, _tone) => {} }) {
  if (typeof reason !== 'function')
    throw new TypeError('movePanel: reason is the window reason-slot lane (notice/index.js reasonSlot().lane(rank, { visible }))');
  let awaiting = false; // Go was pressed before the sliders' latest pose was decided: it goes once it is
  let mine; // this page's Go whose end is not said yet: its job id; null: cut off before the host answered it; undefined: none
  let line = null; // what progress() last showed: 'moving' | 'planning' (cleared when the move it showed ends)
  const status = inlineNote(1), info = inlineNote(1), job = progress(); // how Go ended (or why not), its plan, its progress (visual: its words change per frame)
  const planning = (c) => job.show({ value: c?.percent ?? null, max: 100, text: c?.percent == null ? 'Planning' : `Planning ${c.percent} %` });
  const moving = (m) => job.show({ value: m.progress, max: 1, text: `Moving ${num(100 * m.progress, 0)} %` });
  // the speed: the kit's slider on the 5 % grid (its grid is the range's step, so a drag and the keys land where the native range did)
  const speed = slider({ label: { text: 'speed', hidden: true }, min: 5, max: 100, step: 5, value: 60, readout: 'output',
    format: (v) => `${v} %`, onInput: null });
  speed.retitle('Speed: 100 % is the fastest the motors allow');
  const goTitle = 'Move to the target';
  const goBtn = tag(button('Go', go, { variant: 'primary', title: goTitle }), 'move', 'move.go');
  // Go's start and end are announced on its button (the kit's busyAnnounce: the start, then the end with its outcome, once each)
  let goBusy = false;
  const busyStart = () => {
    goBusy = true;
    busyAnnounce(goBtn, 'Planning…', 'Go');
  };
  const busyEnd = (outcome = /** @type {'done' | 'refused' | 'timed out'} */ (endWord('move'))) => {
    if (!goBusy)
    return;
    goBusy = false;
    busyAnnounce(goBtn, null, 'Go', outcome);
  };
  let blocked = null; // why Go waits (paused, power off, no link: gate()), null: it does not
  const ask = () => {
    if (!inflight.asking('job'))
      look(mine);
  };
  // a refused ask (the journal does not hold the job) is the answer: not asked again
  inflight.on((key, e) => {
    if (key === 'job' && e?.state === 'refused' && mine) {
      tell(NOT_KNOWN, 'bad');
      mine = undefined;
    }
  });

  function go() {
    if (blocked)
      return; // the reason line says why (gate)
    if (!decided()) {
      awaiting = true;
      status.set('Checking…');
      return;
    }
    awaiting = false;
    if (!running()) {
      status.set('Not connected', 'bad');
      return;
    }
    status.set('');
    if (line !== 'moving')
      mine = undefined; // (the line is this Go's now; a move under way keeps its job: the host refuses this Go)
    tell('', '');
    busyStart();
    send(getTarget(), speed.get() / 100); // the send begins the wait (inflight.js: planned or refused ends it)
    if (!inflight.asking('move'))
      busyEnd(); // refused at once: the link ended the wait before the send returned
    if (inflight.asking('move'))
      planning(null); // not painted over a refusal the link gave at once (that ended the wait and cleared the row)
  }

  const tail = [el('label', { class: 'speed' }, speed.range, speed.num), goBtn];
  return {
    // on the Target window's last row, then its lines under it
    tail,
    notes: [job.root, status.root, info.root], // the order the tests read it by (job, status, info)
    // Move mode shown or not (main.js setMode): the job's row shows only while a job runs (progressRow), so it is not shown here
    show: (on) => {
      for (const n of [...tail, status.root, info.root])
      n.hidden = !on;
      if (!on)
      job.show(null);
    },
    // why Go waits (null: it does not): disabled with the reason as its title, and said on the line
    gate: (why) => {
      blocked = why;
      lockNode(goBtn, why || null); // locked: its title is the reason; unlocked: goTitle again
      reason(why || null); // the window's reason slot (the Target window's one line)
    },
    // Escape: a Go waiting for the sliders' decision is dropped (never sent)
    escape: () => {
      if (!awaiting)
      return;
      awaiting = false;
      status.set('');
    },
    // the sliders' latest pose is decided (pose.js onDecided): a Go waiting for it goes now
    decision: () => {
      if (awaiting && decided())
      go();
    },
    // this page's Go answered (main.js hands it on in the frames' order: after the frames sent before it)
    planned: (p) => {
      mine = p.job;
      inflight.reply('move');
      if (mine === undefined)
        tell('This hub cannot say how a move ends', 'warn');
      info.set(p.binding ? `Takes ${num(p.T, 1)} s` : 'Already there');
      moving({ progress: 0 }); // a move shorter than a frame is never seen in progress
      line = 'moving';
    },
    // every frame: m, the move's progress (any page's); certifying, a move being certified and planned (its stage, percent). This page's
    // Go not answered yet is shown planning (its time) between them
    progress: (m, certifying) => {
      if (certifying) {
        planning(certifying);
        line = 'planning';
      }
      else if (m) {
        moving(m);
        line = 'moving';
      }
      else if (inflight.asking('move'))
        planning(null);
      else {
        if (line) {
          job.show(null);
          status.set('');
          line = null;
          busyEnd();
        }
        if (mine)
          ask();
      }
    },
    failed: (msg) => {
      awaiting = false;
      line = null;
      if (mine === null)
        mine = undefined;
      inflight.resolve('move', 'refused');
      busyEnd();
      job.show(null);
      status.set(msg, 'bad');
    }, // this page's Go, refused
    // a mode change, or a new connection's: no Go waits, no move is shown. The host refused nothing: the button is free again and no end is
    // announced; this page's job stays, its record says how it ends
    cancel: () => {
      if (goBusy && mine === undefined)
        mine = null;
      goBusy = false;
      busy(goBtn, null);
      tell('', '');
      awaiting = false;
      line = null;
      inflight.drop('move');
      job.show(null);
      status.set('');
      info.set('');
    },
    // a new connection, after its mode's cancel: this page's Go is asked for
    hello: () => {
      if (mine === undefined)
        return;
      tell(NOT_KNOWN, mine ? 'warn' : 'bad');
      if (mine)
        ask();
      else
        mine = undefined; // (cut off before the host answered: no id to ask for)
    },
    // the record of a job this page asked for: how its Go ended, or that it goes on (asked again once no move is shown)
    record: (r) => {
      if (r.job !== mine)
        return; // (an earlier Go's, answered late)
      if (r.status === 'running') {
        tell('', '');
        return;
      }
      tell(...recordWords(r));
      mine = undefined;
    },
  };
}
