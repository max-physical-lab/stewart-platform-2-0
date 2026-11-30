// Move (Move mode, on the Target window's last row: pose.js tail): set the
// target with the sliders (the ghost moves, the machine does not), then Go — the host plans a minimum-jerk move from
// its current setpoint, at rest (host/plan.py), and runs it. One knob, speed: the
// fraction of the fastest move the drives allow (100 % = the plan's T_min).
// Go needs a target that was checked collision-free (the straight path between
// is not checked); it checks first when the verdict is missing. Go while the sliders' latest pose is still the
// host's to decide (target.js: answered, not yet sure) waits for that decision and goes to it, never to the
// target before it (X82: Go right after the sliders were set sent the old target).
import { num } from './readout.js';
import { wayOut } from './status.js';
import { button, el, note, tag } from './ui.js';

// running() -> the host is connected; go(target, speed) sends the move; decided() -> the sliders' latest pose is decided
// (pose.js), and decision() is called by the caller each time one is.
export function movePanel({ running, go: send, getTarget, check, decided = () => true }) {
  let verdict = null, pendingGo = false, plan = null;
  let awaiting = false; // Go was pressed before the sliders' latest pose was decided: it goes once it is
  let line = null; // what progress() last wrote on the status line: 'moving' | 'way out' (cleared when the move it showed ends)
  const status = note(1), info = note(1); // live lines: Go's progress (or why not), its plan
  const range = el('input', { type: 'range', min: 5, max: 100, step: 5, value: 60,
    title: 'speed: the share of the fastest move the drives allow' });
  const out = el('output', {}, '60 %');
  range.addEventListener('input', () => { out.textContent = `${range.value} %`; });
  const speed = { get: () => +range.value };
  const goBtn = tag(button('Go', go, true), 'move', 'move.go'), goTitle = 'Go: plan the move from the machine\'s setpoint and run it';
  let blocked = null; // why Go waits (paused, power off, no link: gate()), null: it does not

  function go() {
    if (blocked) { status.set(blocked, 'warn'); return; }
    if (!decided()) { awaiting = true; status.set('checking the target…'); return; } // (the verdict is the old target's)
    awaiting = false;
    if (verdict === 'collides') { status.set('the target collides — move it first (see Collision)', 'bad'); return; }
    if (verdict === 'unreachable') { status.set('the target is unreachable', 'bad'); return; }
    if (verdict !== 'clear') { pendingGo = true; status.set('checking the target…'); check(); return; }
    pendingGo = false;
    if (!running()) { status.set('not connected to the host', 'bad'); return; }
    status.set('planning…');
    send(getTarget(), speed.get() / 100);
  }

  return {
    // on the Target window's last row, then its two lines under it
    tail: [el('label', { class: 'speed' }, range, out), goBtn],
    notes: [status.root, info.root],
    // why Go waits (null: it does not): disabled with the reason as its title, and said on the line
    gate: (why) => {
      if (blocked && !why) status.set('');
      blocked = why;
      goBtn.disabled = !!why;
      goBtn.title = why ?? goTitle;
      if (why) status.set(why, 'warn');
    },
    // Escape: a Go waiting for its check is dropped (never sent)
    escape: () => { if (!pendingGo && !awaiting) return; pendingGo = awaiting = false; status.set(''); },
    // the sliders' latest pose is decided (pose.js onDecided): a Go waiting for it goes now
    decision: () => { if (awaiting && decided()) go(); },
    // collision verdict on the current target (inspect.js onResult)
    verdict: (v) => {
      verdict = v;
      if (v === null) { // the target changed under a check: that Go is gone, and the line no longer says it waits
        if (pendingGo) status.set('');
        pendingGo = false;
      } else if (pendingGo) go();
    },
    // this page's Go answered (main.js hands it on in the frames' order: after the frames sent before it)
    planned: (p) => {
      plan = p;
      const b = p.binding ? `${p.binding.kind} limit, leg ${p.binding.leg}` : 'already there';
      info.set(`T ${(p.T * 1e3).toFixed(0)} ms (fastest ${(p.Tmin * 1e3).toFixed(0)} ms, ${b})`);
      status.set(`moving ${num(0, 0, 3)} %`); // a move shorter than a frame is never seen in progress
      line = 'moving';
    },
    // m: the move's progress (any page's); certifying: its way out of a rest outside the motion space, being certified.
    // A move ends 'arrived' only when this page planned it; another page's just leaves the line
    progress: (m, certifying) => {
      if (certifying) { status.set(`planning way out… ${wayOut(certifying)} (${certifying.stage ?? 'starting'})`); line = 'way out'; }
      else if (m) { status.set(`moving ${num(100 * m.progress, 0, 3)} %`); line = 'moving'; }
      else if (line) {
        const mine = plan !== null && line === 'moving';
        status.set(mine ? 'arrived' : '', mine ? 'ok' : '');
        line = null;
        plan = null; // arrived: a later move is another page's
      }
    },
    failed: (msg) => { pendingGo = awaiting = false; line = null; status.set(msg, 'bad'); }, // this page's Go, refused
    // a mode change: no Go waits, no move is shown
    cancel: () => { pendingGo = awaiting = false; plan = null; line = null; status.set(''); info.set(''); },
  };
}
