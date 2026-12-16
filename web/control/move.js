// Move (Move mode, on the Target window's last row: pose.js tail): set the
// target with the sliders (the ghost moves, the machine does not), then Go — the host plans a minimum-jerk move from
// its current setpoint, at rest (host/rules/plan.py), and runs it. One knob, speed: the
// fraction of the fastest move the drives allow (100 % = the plan's T_min).
// Go needs a target that was checked collision-free (the straight path between
// is not checked); it checks first when the verdict is missing. Go while the sliders' latest pose is still the
// host's to decide (target.js: answered, not yet sure) waits for that decision and goes to it, never to the
// target before it (Go right after the sliders were set sent the old target).
// The job's row (ui.js progressRow) is this Go's live progress: its planning (the host's stages as the frames say them, `certifying`:
// certified and planned off the host's tick, ~0.1 s, seconds for a way out or a worker still building), then the move; the status line
// says only how it ended or why Go waits.
import { num } from 'hwc/ui/format.js';
import { slider } from 'hwc/ui/index.js';
import { busyAnnounce, button, el, lockNode, tag } from './ui.js';
import { inlineNote, progress } from './notice/index.js';
import { endWord, inflight } from './proto/inflight.js';

// running() -> the host is connected; go(target, speed) sends the move; decided() -> the sliders' latest pose is decided
// (pose.js), and decision() is called by the caller each time one is.
export function movePanel({ running, go: send, getTarget, check, decided = () => true, reason }) {
  if (typeof reason !== 'function')
    throw new TypeError('movePanel: reason is the window reason-slot lane (notice/index.js reasonSlot().lane(rank, { visible }))');
  let verdict = null, pendingGo = false, plan = null;
  let awaiting = false; // Go was pressed before the sliders' latest pose was decided: it goes once it is
  let line = null; // what progress() last showed: 'moving' | 'planning' (cleared when the move it showed ends)
  const status = inlineNote(1), info = inlineNote(1), job = progress(); // how Go ended (or why not), its plan, its progress (visual: its words change per frame)
  const planning = (c) => job.show({ value: c?.percent ?? null, max: 100, text: ['planning', c?.stage, c?.percent != null && `${c.percent} %`,
    inflight.asking('move') && `${num(inflight.elapsed('move') / 1e3, 1)} s`].filter(Boolean).join(' · ') });
  const moving = (m) => job.show({ value: m.progress, max: 1, text: `moving ${num(100 * m.progress, 0)} %` });
  // the speed: the kit's slider on the 5 % grid (its grid is the range's step, so a drag and the keys land where the native range did)
  const speed = slider({ label: { text: 'speed', hidden: true }, min: 5, max: 100, step: 5, value: 60, readout: 'output',
    format: (v) => `${v} %`, onInput: null });
  speed.retitle('speed: the share of the fastest move the drives allow');
  const goTitle = 'Go: plan the move from the machine\'s setpoint and run it';
  const goBtn = tag(button('Go', go, { variant: 'primary', title: goTitle }), 'move', 'move.go');
  // Go's start and end are announced on its button (the kit's busyAnnounce: the start, then the end with its outcome, once each)
  let goBusy = false;
  const busyStart = () => {
    goBusy = true;
    busyAnnounce(goBtn, 'planning…', 'Go');
  };
  const busyEnd = (outcome = /** @type {'done' | 'refused' | 'timed out'} */ (endWord('move'))) => {
    if (!goBusy)
    return;
    goBusy = false;
    busyAnnounce(goBtn, null, 'Go', outcome);
  };
  let blocked = null; // why Go waits (paused, power off, no link: gate()), null: it does not

  function go() {
    if (blocked)
      return; // the reason line says why (gate)
    if (!decided()) {
      awaiting = true;
      status.set('checking the target…');
      return;
    } // (the verdict is the old target's)
    awaiting = false;
    if (verdict === 'collides') {
      status.set('the target collides — move it first (see Collision)', 'bad');
      return;
    }
    if (verdict === 'unreachable') {
      status.set('the target is unreachable', 'bad');
      return;
    }
    if (verdict !== 'clear') {
      pendingGo = true;
      status.set('checking the target…');
      check();
      return;
    }
    pendingGo = false;
    if (!running()) {
      status.set('not connected to the host', 'bad');
      return;
    }
    status.set('');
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
    // Escape: a Go waiting for its check is dropped (never sent)
    escape: () => {
      if (!pendingGo && !awaiting)
      return;
      pendingGo = awaiting = false;
      status.set('');
    },
    // the sliders' latest pose is decided (pose.js onDecided): a Go waiting for it goes now
    decision: () => {
      if (awaiting && decided())
      go();
    },
    // collision verdict on the current target (inspect.js onResult)
    verdict: (v) => {
      verdict = v;
      if (v === null) { // the target changed under a check: that Go is gone, and the line no longer says it waits
        if (pendingGo)
          status.set('');
        pendingGo = false;
      } else if (pendingGo)
        go();
    },
    // this page's Go answered (main.js hands it on in the frames' order: after the frames sent before it)
    planned: (p) => {
      plan = p;
      const b = p.binding ? `${p.binding.kind} limit, leg ${p.binding.leg}` : 'already there';
      const took = inflight.asking('move') ? `, planned in ${num(inflight.elapsed('move') / 1e3, 1)} s` : '';
      inflight.reply('move');
      info.set(`T ${num(p.T * 1e3)} ms (fastest ${num(p.Tmin * 1e3)} ms, ${b}${took})`);
      moving({ progress: 0 }); // a move shorter than a frame is never seen in progress
      line = 'moving';
    },
    // every frame: m, the move's progress (any page's); certifying, a move being certified and planned (its stage, percent). This page's
    // Go not answered yet is shown planning (its time) between them. A move ends 'arrived' only when this page planned it; another
    // page's just leaves the line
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
      else if (line) {
        const mine = plan !== null && line === 'moving';
        job.show(null);
        status.set(mine ? 'arrived' : '', mine ? 'ok' : '');
        line = null;
        plan = null; // arrived: a later move is another page's
        busyEnd();
      }
    },
    failed: (msg) => {
      pendingGo = awaiting = false;
      line = null;
      inflight.resolve('move', 'refused');
      busyEnd();
      job.show(null);
      status.set(msg, 'bad');
    }, // this page's Go, refused
    // a mode change: no Go waits, no move is shown
    cancel: () => {
      pendingGo = awaiting = false;
      plan = line = null;
      inflight.drop('move');
      busyEnd('refused');
      job.show(null);
      status.set('');
      info.set('');
    },
  };
}
