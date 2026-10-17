// Move card (Move mode): set the target with the sliders (the ghost moves,
// the machine does not), then Go — the host plans a minimum-jerk move from
// its current setpoint, at rest (host/plan.py), and runs it. One knob, speed: the
// fraction of the fastest move the drives allow (100 % = the plan's T_min).
// Go needs a target that was checked collision-free (the straight path between
// is not checked); it checks first when the verdict is missing.
import { button, buttons, card, note, slider } from './ui.js';

// running() -> the host is connected; go(target, speed) sends the move.
export function movePanel({ running, go: send, getTarget, check }) {
  let verdict = null, pendingGo = false, plan = null;
  const status = note(), info = note();
  const speed = slider({ label: 'speed', unit: '%', min: 5, max: 100, step: 5, value: 60, onInput: () => {} });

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
    root: card('Move', speed.root, buttons(button('Go', go, true)), status.root, info.root),
    // collision verdict on the current target (inspect.js onResult)
    verdict: (v) => {
      verdict = v;
      if (v === null) pendingGo = false;
      else if (pendingGo) go();
    },
    planned: (p) => {
      if (status.root.textContent !== 'planning…') return; // another page's Go
      plan = p;
      const b = p.binding ? `${p.binding.kind} limit, leg ${p.binding.leg}` : 'already there';
      info.set(`T ${(p.T * 1e3).toFixed(0)} ms (fastest ${(p.Tmin * 1e3).toFixed(0)} ms, ${b})`);
      status.set('moving 0 %'); // a move shorter than a frame is never seen in progress
    },
    progress: (m) => {
      if (m) status.set(`moving ${(100 * m.progress).toFixed(0)} %`);
      else if (plan && status.root.textContent.startsWith('moving')) status.set('arrived', 'ok');
    },
    // a refused Go of this page's (errors go to every page: the others ignore it)
    failed: (msg) => {
      if (!pendingGo && status.root.textContent !== 'planning…') return;
      pendingGo = false;
      status.set(msg, 'bad');
    },
    // a mode change: no Go waits, no move is shown
    cancel: () => { pendingGo = false; plan = null; status.set(''); info.set(''); },
  };
}
