// The golden table: every message the control page sends, by the control that sends it (Phase 0a: no behaviour change).
// One row per (control, trigger). `messages` is what the host receives, in order, after the trigger (deep-equal, key presence
// included); [] is a trigger that sends nothing (a first press that arms, a refused value). `viaVerbMsg`: built by verbMsg (the row of
// hello.verbs, verbmsg.js: true) or hand-written (false: a raw site, the Phase 1 checklist). `site`: file:line of the call that
// hand-writes the message (a literal, or a call of link.sim or a message builder); one row may list several. Not on the wire, so
// not rows: target.js question (an HTTP place ask), gmodel copyText (the clipboard), loader.js observe (a PerformanceObserver).
// `driven`: page (the control runs through its module and the link wire) or main (main.js is one closure that needs the 3D app: the
// call is replayed here and `pin` must still appear verbatim in main.js). Rows keyed by `id` are run by control_golden_drivers.mjs.

const LEASE = { type: 'claim', who: 'playground' };
export const POSE = [1, 2, 3, 0, 0, 0];
const SWAY = 'sway';

export const GOLDEN = [
  // ---- lease (lease.js) ----
  { id: 'lease.renew', control: 'lease chip (renew)', trigger: 'a frame says this page drives; the renewal sends', messages: [LEASE], viaVerbMsg: false, site: 'lease.js:50', driven: 'page' },
  { id: 'lease.take-live', control: 'Take control', trigger: 'another page holds a live lease: two presses within ARM_MS', messages: [{ type: 'claim', action: 'take', who: 'playground' }], viaVerbMsg: false, site: 'lease.js:23', driven: 'page' },
  { id: 'lease.claim-lapsed', control: 'Take control', trigger: 'the other holder lapsed (ttl 0): one press', messages: [LEASE], viaVerbMsg: false, site: 'lease.js:23', driven: 'page' },

  // ---- power (power.js) ----
  { id: 'power.enable', control: 'Enable', trigger: 'one press (drives off)', messages: [{ type: 'power', action: 'enable' }], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.release-arm', control: 'Release', trigger: 'first press only: arms, sends nothing', messages: [], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.release', control: 'Release', trigger: 'second press within ARM_MS', messages: [{ type: 'power', action: 'release' }], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.stop', control: 'E-stop', trigger: 'one press (never disabled)', messages: [{ type: 'power', action: 'stop' }], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.clear', control: 'Clear', trigger: 'one press (a fault frame)', messages: [{ type: 'power', action: 'clear' }], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.reboot', control: 'Reboot L4', trigger: 'one press (the host says leg 4 may reboot)', messages: [{ type: 'power', action: 'reboot', leg: 4 }], viaVerbMsg: false, site: 'power.js:45', driven: 'page' },
  { id: 'power.landing', control: 'Confirm landing', trigger: 'two presses within ARM_MS', messages: [{ type: 'calrun', action: 'zero.apply', source: 'landing', legs: 'all' }], viaVerbMsg: true, site: 'power.js:56', driven: 'page' },

  // ---- script card (scriptcard.js) ----
  { id: 'script.run', control: 'Script Run', trigger: 'Run with the picked script', messages: [{ type: 'script', name: SWAY }], viaVerbMsg: false, site: 'scriptcard.js:24', driven: 'page' },
  { id: 'script.stop', control: 'Script Stop (stopScript)', trigger: 'Stop', messages: [{ type: 'stopScript' }], viaVerbMsg: false, site: 'scriptcard.js:27', driven: 'page' },
  { id: 'script.loop', control: 'Script Run with loop', trigger: 'Run, then the frame says the script ended (past T + LOOP_REST): the re-run', messages: [{ type: 'script', name: SWAY }, { type: 'script', name: SWAY }], viaVerbMsg: false, site: 'scriptcard.js:51', driven: 'page' },

  // ---- Move Go (move.js; main.js wiring) ----
  { id: 'move.go', control: 'Go (Move)', trigger: 'Go with a clear verdict, speed 60 %', messages: [{ type: 'move', target: POSE, speed: 0.6 }], viaVerbMsg: false, site: 'main.js:82', driven: 'main',
    pin: "link.send({ type: 'move', target, speed })" },

  // ---- Target, mode, ranges, timescale, pause (main.js wiring; link.js sim helper) ----
  { id: 'stream', control: 'Target sliders (Stream)', trigger: 'a slider drag lands (the stream of the pose)', messages: [{ type: 'stream', target: POSE }], viaVerbMsg: false, site: 'main.js:149', driven: 'main',
    pin: "link.send({ type: 'stream', target: p })" },
  { id: 'ranges', control: 'Target band walls', trigger: 'a slider move in Stream or Move asks the walls', messages: [{ type: 'ranges', pose: POSE, box: [[0, 1], [0, 1], [0, 1], [0, 0], [0, 0], [0, 0]] }], viaVerbMsg: false, site: 'main.js:91', driven: 'main',
    pin: "link.send({ type: 'ranges', pose: p, box })" },
  { id: 'mode', control: 'mode switch (bar.modes)', trigger: 'switch to Stream', messages: [{ type: 'mode', mode: 'stream' }], viaVerbMsg: true, site: 'main.js:171', driven: 'main',
    pin: "sendVerb(link.send, 'mode', null, { mode: m }" },
  { id: 'mode.balance', control: 'mode switch (bar.modes): Balance', trigger: 'switch to Balance: the trial seconds come from the mode row (hello valueDefaults, 20 s); the host refuses a Balance without them', messages: [{ type: 'mode', mode: 'balance', secs: 20 }], viaVerbMsg: true, site: 'main.js:171', driven: 'main',
    pin: "sendVerb(link.send, 'mode', null, { mode: m }" },
  { id: 'sim.timescale', control: 'Rate (bar.rate)', trigger: 'a rate of 2', messages: [{ type: 'sim', action: 'timescale', k: 2 }], viaVerbMsg: false, site: 'main.js:186', driven: 'main',
    pin: "link.sim('timescale', { k })" },
  { id: 'sim.pause', control: 'Pause (bar.pause)', trigger: 'press while running', messages: [{ type: 'sim', action: 'pause', on: true }], viaVerbMsg: false, site: 'main.js:133', driven: 'page',
    pin: "link.sim('pause', { on })" },
  { id: 'sim.resume', control: 'Resume (badge)', trigger: 'press while paused', messages: [{ type: 'sim', action: 'pause', on: false }], viaVerbMsg: false, site: 'main.js:133', driven: 'page',
    pin: "link.sim('pause', { on })" },

  // ---- compare / shadow (compare/window.js, compare/shadow.js) ----
  { id: 'shadow.on-button', control: 'shadow button (shadow off)', trigger: 'the frame says the shadow is off: next is on', messages: [{ type: 'shadow', action: 'on' }], viaVerbMsg: false, site: 'compare/window.js:37', driven: 'page' },
  { id: 'shadow.off-button', control: 'shadow button (shadow on)', trigger: 'the frame says the shadow runs: next is off', messages: [{ type: 'shadow', action: 'off' }], viaVerbMsg: false, site: 'compare/window.js:37', driven: 'page' },
  { id: 'shadow.on-hello', control: 'shadow on (Both view)', trigger: 'hello: a shadow the twin needs, not on', messages: [{ type: 'shadow', action: 'on' }], viaVerbMsg: false, site: 'compare/shadow.js:32', driven: 'page' },

  // ---- crank-level legs bench (panels/legs.js, bench/legs.js) ----
  { id: 'legs.arrive', control: 'legs: arrive', trigger: 'to 40 deg, peak 7 deg/s', messages: [{ type: 'script', name: 'arrive', peak: 7, to: 40 }], viaVerbMsg: false, site: 'bench/legs.js:51', driven: 'page' },
  { id: 'legs.roundtrip', control: 'legs: roundtrip', trigger: 'to 40 deg, peak 7 deg/s', messages: [{ type: 'script', name: 'roundtrip', peak: 7, to: 40 }], viaVerbMsg: false, site: 'bench/legs.js:51', driven: 'page' },
  { id: 'legs.move-all', control: 'legs: move all', trigger: 'to 40 deg, peak 7 of 20 deg/s', messages: [{ type: 'move', target: 40, legs: 'all', speed: 0.35 }], viaVerbMsg: true, site: 'bench/legs.js:41', driven: 'page' },
  { id: 'legs.pause', control: 'legs: pause', trigger: 'one press', messages: [{ type: 'script', action: 'pause' }], viaVerbMsg: false, site: 'bench/legs.js:64', driven: 'page' },
  { id: 'legs.resume', control: 'legs: resume', trigger: 'one press', messages: [{ type: 'script', action: 'resume' }], viaVerbMsg: false, site: 'bench/legs.js:64', driven: 'page' },

  // ---- calibrate (calibrate/*.js: every write and read is sendVerb) ----
  { id: 'cal.fit', control: 'Fit', trigger: 'Fit with the first step and empty recordings', messages: [{ type: 'calrun', action: 'fit', step: 'lens', recs: '' }], viaVerbMsg: true, site: 'calibrate/job.js:22', driven: 'page' },
  { id: 'cal.lens-record', control: 'Record lens', trigger: 'Record lens named bench', messages: [{ type: 'calrun', action: 'lens.record', name: 'bench', seconds: 120 }], viaVerbMsg: true, site: 'calibrate/job.js:24', driven: 'page' },
  { id: 'cal.status', control: 'Legs: Reload', trigger: 'Reload', messages: [{ type: 'cal', action: 'status' }], viaVerbMsg: true, site: 'calibrate/legs.js:52', driven: 'page' },
  { id: 'cal.current', control: 'Legs: Set (run current)', trigger: 'Set with the box at 1000 mA', messages: [{ type: 'calrun', action: 'current', ma: 1000 }], viaVerbMsg: true, site: 'calibrate/legs.js:48', driven: 'page' },
  { id: 'cal.zero-all', control: 'Legs: Zero all legs', trigger: 'Zero all legs at rev 7', messages: [{ type: 'calrun', action: 'zero.apply', source: 'manual', legs: 'all', expect_rev: 7 }], viaVerbMsg: true, site: 'calibrate/legs.js:50', driven: 'page' },
  { id: 'cal.trim-down', control: 'Legs: trim −', trigger: 'leg 2, −', messages: [{ type: 'calrun', action: 'trim', leg: 2, deg: -0.1 }], viaVerbMsg: true, site: 'calibrate/legs.js:64', driven: 'page' },
  { id: 'cal.trim-up', control: 'Legs: trim +', trigger: 'leg 2, +', messages: [{ type: 'calrun', action: 'trim', leg: 2, deg: 0.1 }], viaVerbMsg: true, site: 'calibrate/legs.js:66', driven: 'page' },
  { id: 'cal.history', control: 'History: Reload', trigger: 'Reload', messages: [{ type: 'cal', action: 'history', limit: 50 }], viaVerbMsg: true, site: 'calibrate/history.js:19', driven: 'page' },
  { id: 'cal.diff', control: 'History: rev N', trigger: 'the rev 5 button', messages: [{ type: 'cal', action: 'diff', a: 4, b: 5 }], viaVerbMsg: true, site: 'calibrate/history.js:35', driven: 'page' },
  { id: 'cal.restore', control: 'History: Restore', trigger: 'Restore rev 5 (two presses)', messages: [{ type: 'calrun', action: 'restore', rev: 5, expect_rev: 7 }], viaVerbMsg: true, site: 'calibrate/history.js:45', driven: 'page' },
  { id: 'cal.vision-live', control: 'Vision: live', trigger: 'switch on', messages: [{ type: 'cal', action: 'vision.live', on: true }], viaVerbMsg: true, site: 'calibrate/vision.js:40', driven: 'page' },
  { id: 'cal.vision-follow', control: 'Vision: Follow', trigger: 'switch on', messages: [{ type: 'calrun', action: 'vision.follow', on: true }], viaVerbMsg: true, site: 'calibrate/vision.js:45', driven: 'page' },
  { id: 'cal.vision-measure', control: 'Vision: Measure', trigger: 'Measure', messages: [{ type: 'cal', action: 'vision.measure' }], viaVerbMsg: true, site: 'calibrate/vision.js:48', driven: 'page' },
  { id: 'cal.vision-apply', control: 'Vision: Calibrate', trigger: 'Calibrate', messages: [{ type: 'calrun', action: 'vision.apply' }], viaVerbMsg: true, site: 'calibrate/vision.js:62', driven: 'page' },
  { id: 'cal.vision-tau', control: 'Vision: Measure τ', trigger: 'Measure τ', messages: [{ type: 'cal', action: 'vision.tau' }], viaVerbMsg: true, site: 'calibrate/vision.js:65', driven: 'page' },
  { id: 'cal.current-blank', control: 'Legs: Set with an emptied run-current box', trigger: 'Set while the box is blank: the bounds message, nothing sent', messages: [], viaVerbMsg: true, site: 'calibrate/legs.js:48', driven: 'page' },
  { id: 'cal.panel-poll', control: 'Calibrate window (poll)', trigger: 'the window goes on the desk: status, job and, in manual, the history (limit 50)', messages: [{ type: 'cal', action: 'status' }, { type: 'cal', action: 'job' }, { type: 'cal', action: 'history', limit: 50 }], viaVerbMsg: true, site: 'calibrate/panel.js:37', driven: 'page' },
  { id: 'cal.vision-read', control: 'Vision: poll', trigger: 'read() with nothing seen yet', messages: [{ type: 'cal', action: 'vision' }], viaVerbMsg: true, site: 'calibrate/vision.js:122', driven: 'page' },
  { id: 'cal.vision-read-since', control: 'Vision: poll after rows', trigger: 'read() once a row was seen: asks the rows after its at', messages: [{ type: 'cal', action: 'vision', since: 1000.5 }], viaVerbMsg: true, site: 'calibrate/vision.js:122', driven: 'page' },
  { id: 'disturb.off', control: 'End loads (Disturb card)', trigger: 'End loads: every load ends, the weight comes off', messages: [ { type: 'sim', action: 'undisturb' } ], viaVerbMsg: false, site: 'disturb/card.js:26', driven: 'page' },
  { id: 'disturb.add', control: 'Apply (Disturb card)', trigger: 'Apply the hit preset as the card edits it (size at 100 % of the top)', messages: [ { type: 'sim', action: 'disturb', kind: 'hit', size: 10 } ], viaVerbMsg: false, site: 'disturb/model.js:35', driven: 'page' },
  { id: 'disturb.pin', control: '✕ chip of a held sine', trigger: 'press the chip of a load that stays', messages: [ { type: 'sim', action: 'undisturb', id: 7 } ], viaVerbMsg: false, site: 'disturb/pins.js:45', driven: 'page' },
  { id: 'disturb.weight', control: 'weight dropped on the plate', trigger: 'a weight from the dock released over the plate at (10, 20)', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'mass', size: 0.2, point: [ 10, 20 ] } ], viaVerbMsg: false, site: 'disturb/gtarget.js:43', driven: 'page' },
  { id: 'disturb.tap', control: 'Hit: a click on the plate', trigger: 'press and release with no drag: the impulse', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'impulse', size: 0.208, point: [ 0, 0 ], dir: [ 0, 0, -1 ] } ], viaVerbMsg: false, site: 'disturb/gtarget.js:22', driven: 'page' },
  { id: 'disturb.drag', control: 'Hit: a drag on the plate', trigger: 'press, drag past the threshold, release: start, stream, end', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream', point: [ 0, 0 ], dir: [ 1, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', end: true } ], viaVerbMsg: false, site: ['disturb/gtarget.js:22', 'disturb/gmodel.js:33', 'disturb/gmodel.js:34'], driven: 'page' },
  { id: 'disturb.hold', control: 'Hold: a drag released with Shift', trigger: 'the level held until its ✕: stream end, then hold', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream', point: [ 0, 0 ], dir: [ 1, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', end: true }, { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'hold', size: 3, point: [ 0, 0 ], dir: [ 1, 0, 0 ] } ], viaVerbMsg: false, site: ['disturb/gtarget.js:22', 'disturb/gmodel.js:33', 'disturb/gmodel.js:34'], driven: 'page' },
  { id: 'disturb.sweep', control: 'Sine: a wiggle that speeds up', trigger: '2 Hz for 2 s, then 3.2 Hz: held as a chirp f0 → f1, f1 read over the last WINDOW_MS (2.95, not 3.2: a 1500 ms window reads 3.2)', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream', point: [ 0, 0 ], dir: [ 1, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 1.76, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.85, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.85, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 1.76, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', end: true }, { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'periodic', size: 3, point: [ 0, 0 ], f0: 2, f1: 2.95, T: 20, dir: [ 1, 0, 0 ] } ], viaVerbMsg: false, site: ['disturb/gtarget.js:22', 'disturb/gmodel.js:33', 'disturb/gmodel.js:34'], driven: 'page' },
  { id: 'disturb.wind', control: 'Wind: a drag release', trigger: 'a gust along the drag, sent on release', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'noise', size: 3, point: [ 0, 0 ], dir: [ 1, 0, 0 ], T: 2 } ], viaVerbMsg: false, site: 'disturb/gtarget.js:22', driven: 'page' },
  { id: 'disturb.sine', control: 'Sine: a wiggle on the plate', trigger: 'the hand wiggles 2 Hz for 3 s and is held as a loop', messages: [ { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'stream', point: [ 0, 0 ], dir: [ 1, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 1.76, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.85, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.85, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 1.76, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ -0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 3, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 2.43, 0, 0 ] }, { type: 'sim', action: 'stream', vec: [ 0.927, 0, 0 ] }, { type: 'sim', action: 'stream', end: true }, { type: 'sim', action: 'disturb', target: 'plate', kind: 'force', profile: 'periodic', size: 3, point: [ 0, 0 ], f: 2, T: 20, dir: [ 1, 0, 0 ] } ], viaVerbMsg: false, site: ['disturb/gtarget.js:22', 'disturb/gmodel.js:33', 'disturb/gmodel.js:34'], driven: 'page' },
  { id: 'pitcher.kind', control: 'ball kind select', trigger: 'pick ping-pong', messages: [ { type: 'sim', action: 'kind', kind: 'pingpong' } ], viaVerbMsg: false, site: 'catch/pitcher.js:73', driven: 'page' },
  { id: 'pitcher.remove', control: '× (take the ball away)', trigger: 'press', messages: [ { type: 'sim', action: 'remove' } ], viaVerbMsg: false, site: 'catch/pitcher.js:74', driven: 'page' },
  { id: 'pitcher.flick', control: 'Flick', trigger: 'press', messages: [ { type: 'sim', action: 'flick' } ], viaVerbMsg: false, site: 'catch/pitcher.js:76', driven: 'page' },
  { id: 'pitcher.push', control: 'Push', trigger: 'press', messages: [ { type: 'sim', action: 'push' } ], viaVerbMsg: false, site: 'catch/pitcher.js:77', driven: 'page' },
  { id: 'pitcher.place', control: 'Place', trigger: 'press', messages: [ { type: 'sim', action: 'place' } ], viaVerbMsg: false, site: 'catch/pitcher.js:78', driven: 'page' },
  { id: 'pitcher.throw', control: 'Throw', trigger: 'press (the aim as set)', messages: [ { type: 'sim', action: 'throw', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 } ], viaVerbMsg: false, site: 'catch/pitcher.js:171', driven: 'page' },
  { id: 'pitcher.preview', control: 'by select (speed)', trigger: 'configure asks the aim (the hello preview), then the by select is set to speed: each preview after its debounce', messages: [ { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 }, { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0, speed: 8000, arc: 'low' } ], viaVerbMsg: false, site: 'catch/pitcher.js:163', driven: 'page' },
  { id: 'pitcher.roll-verified', control: '🎲 Roll (verified envelope)', trigger: 'a verified drop rolled by the host', messages: [ { type: 'sim', action: 'drop', roll: 'verified' } ], viaVerbMsg: false, site: 'catch/pitcher.js:168', driven: 'page' },
];
