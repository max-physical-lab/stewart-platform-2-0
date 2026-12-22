// The golden table: every message the control page sends, by the control that sends it (Phase 0a: no behaviour change).
// One row per (control, trigger). `messages` is what the host receives, in order, after the trigger (deep-equal, key presence
// included); [] is a trigger that sends nothing (a first press that arms, a refused value). `viaVerbMsg`: built by verbMsg (the row of
// hello.verbs, verbmsg.js: true) or hand-written (false: a raw site, the Phase 1 checklist). `site`: "file > needle", a code fragment
// that must occur on exactly one code line of that file (not a line number: lines shift). control_golden_sites.test.mjs checks that
// every site resolves and that every message-building line of web/control has a row or a reasoned exclusion there. One row may list
// several sites. `driven`: page (the control runs through its module and the link wire) or main (web/control/main.js is one closure that needs
// the 3D app: the call is replayed here, and `pin` must appear in web/control/main.js code). Rows keyed by `id` are run by
// control_golden_drivers.mjs. Not asserted: widget tags (tag(node, verb, widget)), e.g. power.enable. They are DOM, not wire, so
// no row carries one; control_tags.mjs guards the tag literals' form, not their values.
// Not wire sends of the link, so no rows: the HTTP requests (target.js place, heat POST, hubswitch, inspect, boot) are fetches, not the
// socket. Not run: web/control/main.js `ranges`, its paused branch (`if (pause.paused()) wanted.mark()`) needs the 3D app until Phase 1 moves it.

import { DISTURB_ROWS } from './control_golden_disturb.mjs';
const LEASE = { type: 'claim', who: 'playground' };
export const POSE = [1, 2, 3, 0, 0, 0];
const SWAY = 'routine', ROUTINE = 'sway'; // a Script run: the saved routine named, by name

export const GOLDEN = [
  // ---- lease (lease.js) ----
  { id: 'lease.renew', control: 'lease chip (renew)', trigger: 'a frame says this page drives; the renewal sends', messages: [LEASE], viaVerbMsg: true, site: "lease.js > cmd.run(send, 'claim', null, { who: WHO }, refused)", driven: 'page' },
  { id: 'lease.take-live', control: 'Take control', trigger: 'another page holds a live lease: two presses within ARM_MS', messages: [{ type: 'claim', action: 'take', who: 'playground' }], viaVerbMsg: true, site: ["lease.js > export const takeMsg", "lease.js > cmd.run(send, 'claim', m.action ?? null, { who: WHO, you }, refused)"], driven: 'page' },
  { id: 'lease.claim-lapsed', control: 'Take control', trigger: 'the other holder lapsed (ttl 0): one press', messages: [LEASE], viaVerbMsg: true, site: ["lease.js > export const takeMsg", "lease.js > cmd.run(send, 'claim', m.action ?? null, { who: WHO, you }, refused)"], driven: 'page' },

  // ---- power (power.js) ----
  { id: 'power.enable', control: 'Enable', trigger: 'one press (drives off)', messages: [{ type: 'power', action: 'enable' }], viaVerbMsg: true, site: ["power.js > const enable = tag(button('Enable', () => act('enable')", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.release-arm', control: 'Release', trigger: 'first press only: arms, sends nothing', messages: [], viaVerbMsg: true, site: ["power.js > twice('release', () => act('release'))", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.release', control: 'Release', trigger: 'second press within ARM_MS', messages: [{ type: 'power', action: 'release' }], viaVerbMsg: true, site: ["power.js > twice('release', () => act('release'))", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.stop', control: 'E-stop', trigger: 'one press (locked only while the link is down)', messages: [{ type: 'power', action: 'stop' }], viaVerbMsg: true, site: ["power.js > button('E-stop', () => act('stop')", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.park', control: 'Park', trigger: 'one press (drives on)', messages: [{ type: 'park' }], viaVerbMsg: true, site: ["power.js > const park = bindLock(tag(button('Park',", "power.js > cmd.run(send, 'park', null, {}"], driven: 'page' },
  { id: 'power.clear', control: 'Clear', trigger: 'one press (a fault frame)', messages: [{ type: 'power', action: 'clear' }], viaVerbMsg: true, site: ["power.js > const clear = tag(button('Clear', () => act('clear')", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.motor-on', control: 'Motor on', trigger: 'one press (the supply off)', messages: [{ type: 'power', action: 'motor', state: 'on' }], viaVerbMsg: true, site: ["power/motor.js > const press = () => (at === 'off'", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.motor-off-arm', control: 'Motor off', trigger: 'first press only: arms, sends nothing', messages: [], viaVerbMsg: true, site: ["power/motor.js > const press = () => (at === 'off'", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'power.motor-off', control: 'Motor off', trigger: 'second press within ARM_MS', messages: [{ type: 'power', action: 'motor', state: 'off' }], viaVerbMsg: true, site: ["power/motor.js > const press = () => (at === 'off'", "power.js > cmd.run(send, 'power', action, extra"], driven: 'page' },
  { id: 'calrun.dismiss', control: '×', trigger: 'one press (the machine was turned by hand: the rotation warning stands)', messages: [{ type: 'calrun', action: 'dismiss' }], viaVerbMsg: true, site: "power/recovery.js > cmd.run(send, 'calrun', 'dismiss'", driven: 'page' },
  { id: 'sim.reset', control: 'Restart', trigger: 'one press (a doubted position on a machine no camera sees)', messages: [{ type: 'sim', action: 'reset' }], viaVerbMsg: true, site: "power/recovery.js > cmd.run(send, 'sim', 'reset'", driven: 'page' },
  { id: 'calrun.recalibrate', control: 'Calibrate', trigger: 'one press (a doubt about the legs is the alarm, and Calibrate is the way out)', messages: [{ type: 'calrun', action: 'recalibrate' }], viaVerbMsg: true, site: "power/recovery.js > cmd.run(send, 'calrun', 'recalibrate'", driven: 'page' },

  // ---- script card (scriptcard.js) ----
  { id: 'script.run', control: 'Script Run', trigger: 'Run with the picked script', messages: [{ type: 'script', name: SWAY, routine: ROUTINE }], viaVerbMsg: true, site: "scriptcard.js > cmd.run(send, 'script', null, { name: 'routine', routine }", driven: 'page' },
  { id: 'script.stop', control: 'Script Stop (stopScript)', trigger: 'Stop', messages: [{ type: 'stopScript' }], viaVerbMsg: true, site: "scriptcard.js > cmd.run(send, 'stopScript'", driven: 'page' },
  { id: 'script.loop', control: 'Script Run with loop', trigger: 'Run, then its recording is written and it finished: the re-run', messages: [{ type: 'script', name: SWAY, routine: ROUTINE }, { type: 'script', name: SWAY, routine: ROUTINE }], viaVerbMsg: true, site: "scriptcard.js > cmd.run(send, 'script', null, { name: 'routine', routine }", driven: 'page' },

  // ---- Move Go (move.js; web/control/main.js wiring) ----
  { id: 'move.go', control: 'Go (Move)', trigger: 'Go, speed 60 %', messages: [{ type: 'move', target: POSE, speed: 0.6 }], viaVerbMsg: true, site: ["move.js > send(getTarget(), speed.get() / 100);", "page.js > cmd.run(link.send, 'move', null, { target: at, speed }"], driven: 'main',
    pin: "cmd.run(link.send, 'move', null, { target: at, speed }, (r) => refusals.refused(r))" },

  // ---- Target, mode, ranges, timescale, pause (web/control/main.js wiring; web/control/link.js sim helper) ----
  { id: 'stream', control: 'Target sliders (Stream)', trigger: 'a slider drag lands (the stream of the pose)', messages: [{ type: 'stream', target: POSE, omega: 80 }], viaVerbMsg: true, site: ["drag.js > send(press.last = dragPose(", "page.js > cmd.run(link.send, 'stream', null, { target: p, ...follow.arg() }, (r) => refusals.refused(r))"], driven: 'main',
    pin: "cmd.run(link.send, 'stream', null, { target: p, ...follow.arg() }, (r) => refusals.refused(r))" },
  { id: 'ranges', control: 'Target band walls', trigger: 'a slider move in Stream or Move asks the walls', messages: [{ type: 'ranges', pose: POSE, box: [[0, 1], [0, 1], [0, 1], [0, 0], [0, 0], [0, 0]] }], viaVerbMsg: true, site: "sync.js > return cmd.run(send, 'ranges', null, { pose, box }, onRefused)", driven: 'main',
    pin: "askRanges({ slider: slider(modeOf()), up: link.up(), hasRanges: has('ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) })" },
  { id: 'ranges.paused', control: 'Target band walls (paused)', trigger: 'a slider move asks the walls while paused: nothing is sent; the ask waits for Resume', messages: [], viaVerbMsg: true, site: "sync.js > wanted.mark();", driven: 'main',
    pin: "askRanges({ slider: slider(modeOf()), up: link.up(), hasRanges: has('ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) })" },
  { id: 'mode', control: 'mode switch (bar.modes)', trigger: 'switch to Stream', messages: [{ type: 'mode', mode: 'stream' }], viaVerbMsg: true, site: "page.js > cmd.run(link.send, 'mode', null, { mode: m }", driven: 'main',
    pin: "cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r))" },
  { id: 'mode.balance', control: 'mode switch (bar.modes): Balance', trigger: 'switch to Balance: the trial seconds come from the mode row (hello valueDefaults, 20 s); the host refuses a Balance without them', messages: [{ type: 'mode', mode: 'balance', secs: 20 }], viaVerbMsg: true, site: "page.js > cmd.run(link.send, 'mode', null, { mode: m }", driven: 'main',
    pin: "cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r))" },
  { id: 'sim.timescale', control: 'Rate (bar.rate)', trigger: 'a rate of 2', messages: [{ type: 'sim', action: 'timescale', k: 2 }], viaVerbMsg: true, site: ["page.js > onRate: (k) => sim('timescale', { k }),", "page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'main',
    pin: "sim('timescale', { k })" },
  { id: 'sim.pause', control: 'Pause (bar.pause)', trigger: 'press while running', messages: [{ type: 'sim', action: 'pause', on: true }], viaVerbMsg: true, site: ["pause.js > send(on);", "page.js > const pause = pauseControl((on) => sim(", "page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'page',
    pin: "sim('pause', { on })" },
  { id: 'sim.resume', control: 'Resume (badge)', trigger: 'press while paused', messages: [{ type: 'sim', action: 'pause', on: false }], viaVerbMsg: true, site: ["pause.js > send(on);", "page.js > const pause = pauseControl((on) => sim(", "page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'page',
    pin: "sim('pause', { on })" },



  // ---- calibrate (the Machine's Stop: the one calibration control on the page) ----
  { id: 'calrun.job-stop', control: 'Stop (Calibrate)', trigger: 'Stop pressed while a calibration runs', messages: [{ type: 'calrun', action: 'job.stop' }], viaVerbMsg: true, site: "power/recovery.js > cmd.run(send, 'calrun', 'job.stop'", driven: 'page' },
  { id: 'pitcher.kind', control: 'ball kind select', trigger: 'pick ping-pong', messages: [ { type: 'sim', action: 'kind', kind: 'pingpong' } ], viaVerbMsg: true, site: "catch/pitcher.js > sim('kind', { kind: k })", driven: 'page' },
  { id: 'pitcher.remove', control: '× (take the ball away)', trigger: 'press', messages: [ { type: 'sim', action: 'remove' } ], viaVerbMsg: true, site: "catch/pitcher.js > sim('remove')", driven: 'page' },
  { id: 'pitcher.flick', control: 'Flick', trigger: 'press', messages: [ { type: 'sim', action: 'flick' } ], viaVerbMsg: true, site: ["catch/pitcher.js > const flickBtn = tag(act(", "catch/pitcher.js > sim(action);","page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'page' },
  { id: 'pitcher.push', control: 'Push', trigger: 'press', messages: [ { type: 'sim', action: 'push' } ], viaVerbMsg: true, site: ["catch/pitcher.js > const pushBtn = tag(act(", "catch/pitcher.js > sim(action);","page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'page' },
  { id: 'pitcher.place', control: 'Place', trigger: 'press', messages: [ { type: 'sim', action: 'place' } ], viaVerbMsg: true, site: ["catch/pitcher.js > const placeBtn = tag(act(", "catch/pitcher.js > sim(action);","page.js > const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values"], driven: 'page' },
  { id: 'pitcher.throw', control: 'Throw', trigger: 'press (the aim as set)', messages: [ { type: 'sim', action: 'throw', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 } ], viaVerbMsg: true, site: ["catch/pitcher.js > sim('throw', command(shot))","catch/throwspec.js > export function command(s)"], driven: 'page' },
  { id: 'pitcher.preview', control: 'by select (speed)', trigger: 'configure asks the aim (the hello preview), then the by select is set to speed: each preview after its debounce', messages: [ { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0 }, { type: 'sim', action: 'preview', aim: [ 0, 0 ], height: 1000, azimuth: 0, distance: 0, speed: 8000, arc: 'low' } ], viaVerbMsg: true, site: ["catch/pitcher.js > sim('preview', command(shot))","catch/throwspec.js > export function command(s)"], driven: 'page' },
  { id: 'pitcher.roll-verified', control: '🎲 Roll (verified envelope)', trigger: 'a verified drop rolled by the host', messages: [ { type: 'sim', action: 'drop', roll: 'verified' } ], viaVerbMsg: true, site: "catch/pitcher.js > sim('drop', { roll: 'verified' })", driven: 'page' },
  { id: 'lease.renew-cadence', control: "lease renewal (default 1 s)", trigger: "a frame each 999, 1000, 1999, 2000 ms: a claim at 0, 1000, 2000 (the boundary, both sides)", messages: [{"type":"claim","who":"playground"},{"type":"claim","who":"playground"},{"type":"claim","who":"playground"}], viaVerbMsg: true, site: "lease.js > cmd.run(send, 'claim', null, { who: WHO }, refused)", driven: 'page' },
  { id: 'lease.renew-set', control: "lease renewal (leaseRenewS 2)", trigger: "hello leaseRenewS 2: a claim at 0, 2000, 4000 only", messages: [{"type":"claim","who":"playground"},{"type":"claim","who":"playground"},{"type":"claim","who":"playground"}], viaVerbMsg: true, site: "lease.js > cmd.run(send, 'claim', null, { who: WHO }, refused)", driven: 'page' },
  { id: 'script.loop-off-path', control: "script loop after a run off its path", trigger: "its recording says it left its path: no re-run", messages: [{"type":"script","name":"routine","routine":"sway"}], viaVerbMsg: true, site: "scriptcard.js > cmd.run(send, 'script', null, { name: 'routine', routine }", driven: 'page' },
  { id: 'script.loop-stopped', control: "script loop after a stopped run", trigger: "its recording says stopped: no re-run", messages: [{"type":"script","name":"routine","routine":"sway"}], viaVerbMsg: true, site: "scriptcard.js > cmd.run(send, 'script', null, { name: 'routine', routine }", driven: 'page' },
  { id: 'pitcher.throw-speed-high', control: "throw by speed, arc high", trigger: "by speed with value 9 on a high arc: speed is value × 1000 (9000), arc high", messages: [{"type":"sim","action":"throw","aim":[0,0],"height":1000,"azimuth":0,"distance":3000,"speed":9000,"arc":"high"}], viaVerbMsg: true, site: "catch/throwspec.js > export function command(s)", driven: 'page' },
  { id: 'pitcher.throw-spin', control: "throw with spin", trigger: "spin 1 rev/s at azimuth 0: the spin vector is (0, 2π, 0)", messages: [{"type":"sim","action":"throw","aim":[0,0],"height":1000,"azimuth":0,"distance":0,"spin":[0,6.283185307179586,0]}], viaVerbMsg: true, site: "catch/throwspec.js > export function command(s)", driven: 'page' },
  ...DISTURB_ROWS,
];
