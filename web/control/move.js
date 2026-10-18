// Move (Move mode, on the Target window's last row: pose.js tail): set the
// target with the sliders (the ghost moves, the machine does not), then Go — the host plans a minimum-jerk move from
// its current setpoint, at rest (host/plan.py), and runs it. One knob, speed: the
// fraction of the fastest move the drives allow (100 % = the plan's T_min).
// Go needs a target that was checked collision-free (the straight path between
// is not checked); it checks first when the verdict is missing.
import { num } from './readout.js';
import { wayOut } from './status.js';
import { button, el, note } from './ui.js';

// running() -> the host is connected; go(target, speed) sends the move.
export function movePanel({ running, go: send, getTarget, check }) {
  let verdict = null, pendingGo = false, plan = null;
  const status = note(1), info = note(1); // live lines: Go's progress (or why not), its plan
  const range = el('input', { type: 'range', min: 5, max: 100, step: 5, value: 60,
    title: 'speed: the share of the fastest move the drives allow' });
  const out = el('output', {}, '60 %');
  range.addEventListener('input', () => { out.textContent = `${range.value} %`; });
  const speed = { get: () => +range.value };

  function go() {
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
    tail: [el('label', { class: 'speed' }, range, out), button('Go', go, true)],
    notes: [status.root, info.root],
    // collision verdict on the current target (inspect.js onResult)
    verdict: (v) => {
      verdict = v;
      if (v === null) pendingGo = false;
      else if (pendingGo) go();
    },
    planned: (p) => {
      plan = p;
      const b = p.binding ? `${p.binding.kind} limit, leg ${p.binding.leg}` : 'already there';
      info.set(`T ${(p.T * 1e3).toFixed(0)} ms (fastest ${(p.Tmin * 1e3).toFixed(0)} ms, ${b})`);
      status.set(`moving ${num(0, 0, 3)} %`); // a move shorter than a frame is never seen in progress
    },
    // m: the move's progress; certifying: its way out of a rest outside the motion space, being certified
    progress: (m, certifying) => {
      if (certifying) status.set(`planning way out… ${wayOut(certifying)} (${certifying.stage ?? 'starting'})`);
      else if (m) status.set(`moving ${num(100 * m.progress, 0, 3)} %`);
      else if (plan && status.root.textContent.startsWith('moving')) status.set('arrived', 'ok');
    },
    failed: (msg) => { pendingGo = false; status.set(msg, 'bad'); }, // this page's Go, refused
    // a mode change: no Go waits, no move is shown
    cancel: () => { pendingGo = false; plan = null; status.set(''); info.set(''); },
  };
}
