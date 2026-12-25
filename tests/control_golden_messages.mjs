// The golden table: every message the control page sends, by the control that sends it (Phase 0a: no behaviour change).
// One row per (control, trigger). `messages` is what the host receives, in order, after the trigger (deep-equal, key presence
// included); [] is a trigger that sends nothing (a first press that arms, a refused value). `driven`: page (the control runs through its module and
// the link wire) or main (web/control/page.js is one closure that needs the 3D app: the call is replayed here, and `pin` must appear in
// its code). Rows keyed by `id` are run by control_golden_drivers.mjs. Not asserted: widget tags (tag(node, verb, widget)), e.g.
// power.enable: they are DOM, not wire.
// Not wire sends of the link, so no rows: the HTTP requests (target.js place, hubswitch, inspect, boot) are fetches, not the
// socket. Not run: web/control/main.js `ranges`, its paused branch (`if (pause.paused()) wanted.mark()`) needs the 3D app until Phase 1 moves it.

import { DISTURB_ROWS } from './control_golden_disturb.mjs';
const LEASE = { type: 'claim', who: 'playground' };
export const POSE = [1, 2, 3, 0, 0, 0];
const SWAY = 'routine', ROUTINE = 'sway'; // a Script run: the saved routine named, by name

export const GOLDEN = [
  // ---- lease (lease.js) ----
  { id: 'lease.renew', control: 'lease chip (renew)', trigger: 'a frame says this page drives; the renewal sends', messages: [LEASE], driven: 'page' },
  { id: 'lease.take-live', control: 'Take control', trigger: 'another page holds a live lease: two presses within ARM_MS', messages: [{ type: 'claim', action: 'take', who: 'playground' }], driven: 'page' },
  { id: 'lease.claim-lapsed', control: 'Take control', trigger: 'the other holder lapsed (ttl 0): one press', messages: [LEASE], driven: 'page' },

  // ---- power (power.js) ----
  { id: 'power.enable', control: 'Enable', trigger: 'one press (drives off)', messages: [{ type: 'power', action: 'enable' }], driven: 'page' },
  { id: 'power.release-arm', control: 'Release', trigger: 'first press only: arms, sends nothing', messages: [], driven: 'page' },
  { id: 'power.release', control: 'Release', trigger: 'second press within ARM_MS', messages: [{ type: 'power', action: 'release' }], driven: 'page' },
  { id: 'power.stop', control: 'E-stop', trigger: 'one press (locked only while the link is down)', messages: [{ type: 'power', action: 'stop' }], driven: 'page' },
  { id: 'power.park', control: 'Park', trigger: 'one press (drives on)', messages: [{ type: 'park' }], driven: 'page' },
  { id: 'power.clear', control: 'Clear', trigger: 'one press (a fault frame)', messages: [{ type: 'power', action: 'clear' }], driven: 'page' },
  { id: 'power.motor-on', control: 'Motor on', trigger: 'one press (the supply off)', messages: [{ type: 'power', action: 'motor', state: 'on' }], driven: 'page' },
  { id: 'power.motor-off-arm', control: 'Motor off', trigger: 'first press only: arms, sends nothing', messages: [], driven: 'page' },
  { id: 'power.motor-off', control: 'Motor off', trigger: 'second press within ARM_MS', messages: [{ type: 'power', action: 'motor', state: 'off' }], driven: 'page' },
  { id: 'calrun.dismiss', control: '×', trigger: 'one press (the machine was turned by hand: the rotation warning stands)', messages: [{ type: 'calrun', action: 'dismiss' }], driven: 'page' },
  { id: 'sim.reset', control: 'Restart', trigger: 'one press (a doubted position on a machine no camera sees)', messages: [{ type: 'sim', action: 'reset' }], driven: 'page' },
  { id: 'calrun.recalibrate', control: 'Calibrate', trigger: 'one press (a doubt about the legs is the alarm, and Calibrate is the way out)', messages: [{ type: 'calrun', action: 'recalibrate' }], driven: 'page' },

  // ---- script card (scriptcard.js) ----
  { id: 'script.run', control: 'Script Run', trigger: 'Run with the picked script', messages: [{ type: 'script', name: SWAY, routine: ROUTINE }], driven: 'page' },
  { id: 'script.stop', control: 'Script Stop (stopScript)', trigger: 'Stop', messages: [{ type: 'stopScript' }], driven: 'page' },
  { id: 'script.loop', control: 'Script Run with loop', trigger: 'Run, then its recording is written and it finished: the re-run', messages: [{ type: 'script', name: SWAY, routine: ROUTINE }, { type: 'script', name: SWAY, routine: ROUTINE }], driven: 'page' },

  // ---- Move Go (move.js; web/control/main.js wiring) ----
  { id: 'move.go', control: 'Go (Move)', trigger: 'Go, speed 60 %', messages: [{ type: 'move', target: POSE, speed: 0.6 }], driven: 'main',
    pin: "cmd.run(link.send, 'move', null, { target: at, speed }, (r) => refusals.refused(r))" },

  // ---- Target, mode, ranges, timescale, pause (web/control/main.js wiring; web/control/link.js sim helper) ----
  { id: 'stream', control: 'Target sliders (Stream)', trigger: 'a slider drag lands (the stream of the pose)', messages: [{ type: 'stream', target: POSE, omega: 80 }], driven: 'main',
    pin: "cmd.run(link.send, 'stream', null, { target: p, ...follow.arg() }, (r) => refusals.refused(r))" },
  { id: 'ranges', control: 'Target band walls', trigger: 'a slider move in Stream or Move asks the walls', messages: [{ type: 'ranges', pose: POSE, box: [[0, 1], [0, 1], [0, 1], [0, 0], [0, 0], [0, 0]] }], driven: 'main',
    pin: "askRanges({ slider: slider(modeOf()), up: link.up(), hasRanges: has('ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) })" },
  { id: 'ranges.paused', control: 'Target band walls (paused)', trigger: 'a slider move asks the walls while paused: nothing is sent; the ask waits for Resume', messages: [], driven: 'main',
    pin: "askRanges({ slider: slider(modeOf()), up: link.up(), hasRanges: has('ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) })" },
  { id: 'mode', control: 'mode switch (bar.modes)', trigger: 'switch to Stream', messages: [{ type: 'mode', mode: 'stream' }], driven: 'main',
    pin: "cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r))" },
  { id: 'mode.balance', control: 'mode switch (bar.modes): Balance', trigger: 'switch to Balance: the trial seconds come from the mode row (hello valueDefaults, 20 s); the host refuses a Balance without them', messages: [{ type: 'mode', mode: 'balance', secs: 20 }], driven: 'main',
    pin: "cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r))" },
  { id: 'sim.timescale', control: 'Rate (bar.rate)', trigger: 'a rate of 2', messages: [{ type: 'sim', action: 'timescale', k: 2 }], driven: 'main',
    pin: "sim('timescale', { k })" },
  { id: 'sim.pause', control: 'Pause (bar.pause)', trigger: 'press while running', messages: [{ type: 'sim', action: 'pause', on: true }], driven: 'page',
    pin: "sim('pause', { on })" },
  { id: 'sim.resume', control: 'Resume (badge)', trigger: 'press while paused', messages: [{ type: 'sim', action: 'pause', on: false }], driven: 'page',
    pin: "sim('pause', { on })" },



  // ---- calibrate (the Machine's Stop: the one calibration control on the page) ----
  { id: 'calrun.job-stop', control: 'Stop (Calibrate)', trigger: 'Stop pressed while a calibration runs', messages: [{ type: 'calrun', action: 'job.stop' }], driven: 'page' },
  { id: 'pitcher.kind', control: 'ball kind select', trigger: 'pick ping-pong', messages: [ { type: 'sim', action: 'kind', kind: 'pingpong' } ], driven: 'page' },
  { id: 'pitcher.remove', control: '× (take the ball away)', trigger: 'press', messages: [ { type: 'sim', action: 'remove' } ], driven: 'page' },
  { id: 'pitcher.flick', control: 'Flick', trigger: 'press', messages: [ { type: 'sim', action: 'flick' } ], driven: 'page' },
  { id: 'pitcher.push', control: 'Push', trigger: 'press', messages: [ { type: 'sim', action: 'push' } ], driven: 'page' },
  { id: 'pitcher.place', control: 'Place', trigger: 'press', messages: [ { type: 'sim', action: 'place' } ], driven: 'page' },
  { id: 'pitcher.throw', control: 'Throw', trigger: 'press (the aim as set)', messages: [ { type: 'sim', action: 'throw', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 } ], driven: 'page' },
  { id: 'pitcher.preview', control: 'by select (speed)', trigger: 'configure asks the aim (the hello preview), then the by select is set to speed: each preview after its debounce', messages: [ { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 }, { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0, speed: 8000, arc: 'low' } ], driven: 'page' },
  { id: 'pitcher.roll-verified', control: '🎲 Roll (verified envelope)', trigger: 'a verified drop rolled by the host', messages: [ { type: 'sim', action: 'drop', roll: 'verified' } ], driven: 'page' },
  { id: 'lease.renew-cadence', control: "lease renewal (default 1 s)", trigger: "a frame each 999, 1000, 1999, 2000 ms: a claim at 0, 1000, 2000 (the boundary, both sides)", messages: [{"type":"claim","who":"playground"},{"type":"claim","who":"playground"},{"type":"claim","who":"playground"}], driven: 'page' },
  { id: 'lease.renew-set', control: "lease renewal (leaseRenewS 2)", trigger: "hello leaseRenewS 2: a claim at 0, 2000, 4000 only", messages: [{"type":"claim","who":"playground"},{"type":"claim","who":"playground"},{"type":"claim","who":"playground"}], driven: 'page' },
  { id: 'script.loop-off-path', control: "script loop after a run off its path", trigger: "its recording says it left its path: no re-run", messages: [{"type":"script","name":"routine","routine":"sway"}], driven: 'page' },
  { id: 'script.loop-stopped', control: "script loop after a stopped run", trigger: "its recording says stopped: no re-run", messages: [{"type":"script","name":"routine","routine":"sway"}], driven: 'page' },
  { id: 'pitcher.throw-speed-high', control: "throw by speed, arc high", trigger: "by speed with value 9 on a high arc: speed is value × 1000 (9000), arc high", messages: [{"type":"sim","action":"throw","aim":[0,0],"height":1000,"azimuth":0,"distance":3000,"speed":9000,"arc":"high"}], driven: 'page' },
  { id: 'pitcher.throw-spin', control: "throw with spin", trigger: "spin 1 rev/s at azimuth 0: the spin vector is (0, 2π, 0)", messages: [{"type":"sim","action":"throw","aim":[0,0],"height":1000,"azimuth":0,"distance":0,"spin":[0,6.283185307179586,0]}], driven: 'page' },
  ...DISTURB_ROWS,
];
