// The page's windows, declared once (the contract: window/defineWindow.js). Each entry names a window and the commands a refusal of
// which it answers (`owns`). A key is a command type ('shadow'), a type and action ('sim.pause'), or a prefix of the verb row's widget
// (a key ending in `.` or `-`: 'power.' owns widget 'power.reboot'). A refusal's owner: its widget's prefix first, then type.action,
// then type. A window that owns nothing is refused by the Now panel (the page's fallback: refusals.js).
// Phase 4 order: the desk's windows in the order the page lists them; the console is the top bar's (not a desk window).
export const WINDOWS = Object.freeze({
  power: { owns: ['power', 'power.'] },
  target: { owns: ['stream', 'ranges', 'move', 'move.', 'script', 'script.', 'stopScript', 'target.'] }, // Pose control: Stream and Move's draft, Script
  collision: { owns: [] },
  pitcher: { owns: ['sim', 'pitcher.'] }, // a sim action no other window owns (catch/view.js: its own actions)
  disturb: { owns: ['sim.disturb', 'sim.undisturb', 'sim.stream', 'disturb.'] },
  legs: { owns: [] }, // its commands answer on their own callback (panels/legs.js)
  drives: { owns: [] },
  tracking: { owns: [] },
  ball: { owns: [] },
  camera: { owns: [] },
  compare: { owns: ['shadow'] },
  calibrate: { owns: ['cal', 'calrun', 'cal-'] },
  now: { owns: [] },
  time: { owns: [] },
  console: { owns: ['mode', 'claim', 'lease.', 'bar.', 'sim.timescale', 'sim.pause', 'pause.'] }, // the top bar: modes, who drives, rate, Pause
});
export const WINDOW_IDS = Object.freeze(Object.keys(WINDOWS));
