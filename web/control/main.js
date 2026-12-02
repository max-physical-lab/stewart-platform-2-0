// User page entry (control.html): the operator's panel of the machine. The
// host (host/server.py, Python) is the only controller; this page sends it
// commands over /ws (link.js) and draws what it reports. Its own tab, its own
// scene: what the user does here never touches the agent's page (index.html).
//
// The solid machine is the platform where the machine says it is (the
// simulated world's true pose; a real machine's encoders); the translucent
// ghost is the target: the sliders' pose in Stream and Move, the host's
// setpoint in Script and Balance. One home, the host's (hello.home: the rest
// pose, motion_space.json's): the sliders and the Pose chart read from it.
// Changing mode moves nothing by itself: a slider mode takes the host's
// target as it is (sync.js adopter) and sends none until a slider moves;
// Balance and Script go home on the host. Modes, which may run, which controls exist and who drives are the host's
// (hello.modes, readiness, verbs; frame.lease): every page sees the same machine. The page is a desk of windows (win/desk.js) and one
// console fixed at the top right (console.js: the machine, who drives, E-stop, modes, a sim's time and world): controls (light cards: Power, Target, Script, Collision, Pitcher, Disturb),
// instruments (dark panels: Now, Pose · Cranks, Drives, Tracking, Ball, Camera); every time chart reads one feed (chart/timechart.js).
import { makeBall } from '../shared/ball.js';
import { makeConsole } from './console.js';
import { frameIn, orbit } from 'hwc/operator/camera.js';
import { makeCatch } from './catch/view.js';
import { makeFeed } from './chart/timechart.js';
import { makeDisturb } from './disturb/view.js';
import { attachDrag } from './drag.js';
import { settler } from './dragmath.js';
import { makeGhost } from './ghost.js';
import { hubSwitch } from './hubswitch.js';
import { ask } from '../shared/inspect.js';
import { inspectPanel } from './inspect.js';
import { fail } from './loader.js';
import { makeLease } from './lease.js';
import { machinePill } from './machinepill.js';
import { adoptHello, lockModes, modeList, newer } from './modebar.js';
import { createGate } from './gate/gate.js';
import { modeSwitch } from './modeswitch.js';
import { poseControl } from './posecontrol.js';
import { movePanel } from './move.js';
import { pauseControl } from './pause.js';
import { reloadPrompt } from './rebuilt.js';
import { makeRefusals } from './refusals.js';
import { bindAll } from './window/defineWindow.js';
import { rowOf, setVerbs } from './verbmsg.js';
import { cmd } from './proto/cmd.js';
import { modeNames, PLAN } from './plan.js';
import { byLeg } from './frameq.js';
import { instrumentsPanel } from './panels/instruments.js';
import { shadowTwin } from './compare/shadow.js';
import { twinBeside, widenView } from './compare/twin.js';
import { calibratePanel } from './calibrate/panel.js';
import { library, libraryMenu } from './library.js';
import { palette } from './palette.js';
import { nowPanel } from './panels/now.js';
import { attachPick } from './pick.js';
import { makeRouter } from './pointer.js';
import { posePanel } from './pose.js';
import { show } from 'hwc/ui/format.js';
import { setWords, words } from './hostwords.js';
import { powerCard } from './power.js';
import { scriptCard } from './scriptcard.js';
import { start } from './start.js';
import { adopter, askRanges, leader, machine, paused } from './sync.js';
import { inflight } from './proto/inflight.js';
import { certifyingOf } from './proto/certifying.js';
import { has, targetHint } from './status.js';
import { viewCube } from './viewcube.js';
import { makeDesk } from './win/desk.js';
import { phoneShell } from './win/phone.js';
import { legsPanel } from './panels/legs.js';
import { FRAME, HELLO, makeBus } from './bus.js';
const BOTH = new URLSearchParams(location.search).get('view') === 'both'; // the real machine and its shadow side by side (host/tools/hubs.py views)
function build(app, link, first) {
  const twin = BOTH ? twinBeside(app) : null; // Both: the shadow as a whole machine beside this one (compare/twin.js)
  if (twin) widenView(app.v, twin.offset); // before the orbit keeps its home
  const ghost = twin ? twin.intent(makeGhost(app)) : makeGhost(app), feed = makeFeed(); // the target: the intent, on both machines
  let bar = null, lib = null;
  const hubs = hubSwitch(); // top center: SIM | REAL, this tab's machine (hubswitch.js)
  const desk = library(makeDesk({ plan: PLAN, obstacles: () => [bar?.root, document.querySelector('.viewcube')].filter(Boolean),
    band: () => [bar?.root, hubs.root, lib?.fab] })); // the console, the switcher, Components: fixed, nothing laid over them
  // mode: the page's; lead: whether its sliders are the host's target (what it asked the host: proto/inflight.js)
  let mode = null, ball = null, plateTop = null, shown = null, h = first, powered = true, modes = [];
  let powerState = 'on', off = false, ready = first.readiness; // the power as the host reports it (hello, then frames): off is not on; which modes may run (hello, readiness)
  const lead = leader(), adopt = adopter(), wanted = paused(), built = machine();

  // ---- windows, in the order a phone stacks them ----
  // the one gate (gate/gate.js; facts read at each ask: the lease and the pause made above it; lock() tells the subscribers); the sliders' send waits for the Go (Move) or the target (Stream)
  const gate = createGate(() => ({ up: link.up(), paused: pause.paused(), off, state: powerState, lead: lease.view().lead, readiness: ready, row: rowOf }));
  const lease = makeLease({ send: link.send, up: link.up, refused: (r) => refusals.refused(r) }), pill = machinePill(); // who drives (lease.js); which machine
  const pause = pauseControl((on) => sim('pause', { on }), { busy: () => router.busy(), up: () => link.up(), changed: () => lock() }); // the session's: every page shows it
  const sendWhy = (m = mode) => gate.why(m === 'move' ? 'move' : 'stream');
  const now = nowPanel(desk);
  const power = powerCard(desk, link.send, { gate }), legs = legsPanel(desk, link.send, gate);
  let pose = null, inspect = null;
  const move = movePanel({ running: link.up, go: (target, speed) => { lead.sent(); adopt.sent(); cmd.run(link.send, 'move', null, { target, speed }, (r) => refusals.refused(r)); },
    getTarget: () => pose.pose(), check: () => inspect.check(), decided: () => pose.decided() });
  pose = posePanel({
    home: first.home, extent: first.space,
    host: (body, signal) => ask('place', body, { signal }), show: (v) => ghost.show(v), // target.js decides, the ghost draws
    onPose: () => inspect.onPose(),
    stream: (p) => stream(p), onDecided: () => move.decision(), // target.js decides when (Stream, the page leading); false: not sent (paused)
    onSettle: () => { if (slider(mode)) inspect.onSettle(); }, // a decision that lands after the mode left: no check
    onAsk: (p, box) => { // band.js; paused: asked on Resume
      askRanges({ slider: slider(mode), up: link.up(), hasRanges: has(h, 'ranges'), isPaused: pause.paused(), wanted, send: link.send, pose: p, box, onRefused: (r) => refusals.refused(r) });
    },
    tail: move.tail, after: move.notes,
  });
  const camera = orbit(app.v);
  const slider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'
  // the one owner of a press on the 3D view (pointer.js): Move where the plate can be dragged, Disturb elsewhere
  const router = makeRouter(app.v.renderer.domElement, { controls: camera.controls, canMove: () => slider(mode) && !sendWhy(),
    why: () => (slider(mode) ? sendWhy() : 'Move edits the target in Stream or Move mode'), say: (m) => bar?.say(m) });
  router.onCancel(() => W.get('target').cancel()); // Escape: a pending Go is dropped, never sent (the target window's cancel)
  let pick = null; // attached below: it needs Show (inspect.js)
  inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus, onShow: () => pick?.sync() });
  const script = scriptCard(link.send, gate);
  const sw = modeSwitch({ modes: modeList(first), onMode: (m) => setMode(m) }); // the host's modes, at the top of Pose control
  const poseCtl = poseControl(desk, { sw, pose, script });
  const collision = desk.add({ id: 'collision', kind: 'card', title: 'Collision', sizes: ['m'], widths: { m: 268 },
    body: inspect.collide }); // inspect.js's card body, on the desk (a Calibration window: Live | Off)
  const sim = (action, values = {}) => cmd.run(link.send, 'sim', action, values, (r) => refusals.refused(r)); // the simulated world's
  const catcher = makeCatch(app, { sim, desk, feed });
  const disturbs = makeDisturb(app, { send: link.send, desk, feed, controls: camera.controls, router, gate, onLoads: (on) => bar?.loads(on) }); // the world's loads (their gestures are the Disturb tool's)
  const shadow = shadowTwin(app, desk, { send: link.send, feed, twin, gate }); // the sim beside the real machine (compare/shadow.js): nothing built without one
  const calib = calibratePanel(desk, { send: link.send, gate }); // the Calibration windows and reads (calibrate/panel.js)
  lib = libraryMenu(desk); const pal = palette({ verbs: () => first.verbs ?? [] }); // Components (library.js); the ⌘K palette (palette.js)
  const calOn = () => calib.active(!desk.tabs.isAway('calibrate')); desk.tabs.onChange(calOn); calOn(); // its reads while it is on the desk
  document.body.append(pal.root); document.addEventListener('keydown', pal.shortcut);
  const { timeline, drives, sample } = instrumentsPanel(desk, app, feed, first, { now, disturbs, catcher, shadow }); // panels/instruments.js
  pick = attachPick(app, router, { show: inspect.show, shown: inspect.shown });
  const dropped = settler(); // Stream: after a drop, the target becomes where the host's walk along the wall ended
  attachDrag(app, camera, router, { active: () => slider(mode) && !sendWhy(), streaming: () => mode === 'stream', pose: () => pose.pose(),
    // the drag streams every pointer pose itself, then follow(p, sent): sent, the host has it (target.js streams it
    // no more); not sent (paused), the page leads and a resume tells it; the walk along the wall is the host's
    onDrag: (p) => { pose.follow(p, mode === 'stream' && stream(p)); },
    // the drop: in Stream the host's walk decides where it ends (dropped: adopted, its walls asked then); in Move the target, settled
    onDrop: (p) => {
      if (mode !== 'stream') { pose.set(p); return; }
      const sent = stream(p);
      pose.follow(p, sent);
      if (sent) dropped.arm();
    } });

  // the controls wait while the gate says why (each says it: title, chip, line); the router and the hint follow
  const lock = () => { for (const id of ['console', 'pitcher', 'power', 'target']) W.get(id).gate(); router.sync(); gate.changed(); }; // in this order
  // paused: nothing runs to take a target (the host would refuse it); the latest goes on Resume (frame)
  // -> sent (paused: not; the page still leads, so a resume tells the target: pose.retell)
  const stream = (p) => {
    if (pause.paused()) return false;
    dropped.cancel(); lead.sent(); adopt.sent(); cmd.run(link.send, 'stream', null, { target: p }, (r) => refusals.refused(r));
    return true;
  };
  // the host's machine was built anew (another ball on any page, a reset, a restart after a failure): it is at pose 0
  // with nobody's target. In Stream a page that leads tells its target again; one that does not takes the host's
  const rebuilt = () => {
    if (mode !== 'stream') return;
    if (pose.leads()) pose.retell(); else adopt.enter(mode);
  };
  // m chosen here (send: tell the host) or on another page (shown only)
  function setMode(m, send = true) {
    if (m === mode) return;
    mode = m;
    poseCtl.select(m); // its template: six axes (Stream, Move), the menu (Script), Auto's words, Hold's
    collision.show(slider(m), 'Streaming or Move');
    move.show(m === 'move');
    catcher.show(m === 'balance');
    now.reset('…');
    move.cancel();
    script.cancel();
    if (!slider(m)) inspect.clear(); // no target of the user's to check: the heat map goes
    if (send) cmd.run(link.send, 'mode', null, { mode: m }, (r) => refusals.refused(r)); // the send begins its wait (inflight.js)
    if (slider(m)) {
      pose.hint(targetHint(m, sendWhy(m)));
      pose.redraw(); // the target on the ghost and the sliders, its walls asked
      pose.streaming(m === 'stream');
      adopt.enter(m); // the host's target, from its first frame in m: nothing sent
    } else {
      pose.idle(); // the ghost is the host's target (frames): no slider question drawn over it
      pose.streaming(false);
      adopt.drop();
    }
  }

  bar = makeConsole({ machine: pill, lease: lease.root, tabs: lib.phone, palette: pal.button, gate,
    onGhost: (on) => ghost.visible(on && powered),
    onRate: (k) => sim('timescale', { k }), // the session's: every page shows it (frames)
    feed, onReset: () => desk.reset(), show: inspect.showControls, pause: pause.button, onEndLoads: () => disturbs.stopAll(),
  });
  bar.tools(router); // ✥ Move pose | ✋ Disturb: the tool of a press on the view
  const W = bindAll({ // each window's contract (window/defineWindow.js): gate (its locks), refused (its owned refusals; none: the Now panel)
    console: { gate: () => { lockModes(sw, gate.why); bar.lock(gate.why('mode')); poseCtl.readiness(ready); }, refused: (t, a, re) => { if (re === 'mode') { bar.say(t); now.alert(`mode refused: ${t}`); } else { bar.say(t); if (a === 'pause') pause.failed(); } } },
    pitcher: { gate: () => catcher.card.lock(gate.why('sim.drop')), refused: (t, a) => catcher.failed(t, a) }, power: { gate: () => power.gate(gate.why('power.enable'), gate.why('power.release')), refused: (t) => power.failed(t) },
    target: { gate: () => { pose.lock(mode === 'stream' ? gate.why('stream') : null); move.gate(gate.why('move')); if (slider(mode)) pose.hint(targetHint(mode, sendWhy())); }, refused: (t, a, re) => (re === 'move' ? move.failed(t) : /script/.test(re) ? script.failed(t) : pose.failed(t)), cancel: () => move.escape() },
    disturb: { gate: () => {}, refused: (t) => disturbs.failed(t) }, compare: { gate: () => {}, refused: (t) => shadow.refused(t) },
    calibrate: { gate: () => {}, refused: (t) => calib.refused(t) }, ...Object.fromEntries(['collision', 'legs', 'drives', 'tracking', 'ball', 'camera', 'now', 'time'].map((id) => [id, { gate: () => {}, refused: (t) => now.alert(t) }])),
  });
  const refusals = makeRefusals({ windows: W, fallback: (t) => now.alert(t), mode: () => mode });
  const reload = reloadPrompt();
  document.body.append(pause.badge, reload.root);
  viewCube(app.v, camera); // bottom right
  desk.ready();
  let refit = () => {};
  const phone = phoneShell({ desk: document.querySelector('.desk'), bar: bar.root, onCover: () => refit() });
  refit = frameIn(app.v, phone.cover); // a phone: the part its windows leave; else centered under them

  // ---- the windows on the bus (bus.js): what each does on a hello and on a frame, and at which stage. Registration order is the page's ----
  const bus = makeBus(), P = HELLO.page, F = FRAME;
  const isOn = (f) => !f.host.power || f.host.power.state === 'on'; // off: no target to show, nothing to drive
  bus.add('reload', { hello: [P, (m) => reload.hello(m.build)] });
  bus.add('words', { hello: [P, (m) => { h = m; setWords(m); sw.retitle('stream', `streaming: sliders streamed live (${show(words.f5Hz)} Hz)`); poseCtl.hello(m.modes); }] });
  bus.add('lead', { hello: [P, (m) => lead.hello(m.you)] });
  bus.add('modes', { hello: [P, (m) => { modes = modeNames(m); ready = adoptHello(m); }] }); // hello.modes: the host's registry (host/contract/modereg.py MODES)
  bus.add('verbs', { hello: [P, (m) => setVerbs(m.verbs)] }); // the verb rows: every card builds its messages from them (verbmsg.js); before the cards' hellos
  bus.add('lease', { hello: [P, (m) => { lease.hello(m); pill.hello(m); }], frame: [F.lease, (f) => { lease.frame(f); pill.frame(f); legs.frame(f.legs); }] });
  bus.add('power', { hello: [P, (m) => power.hello(m)], frame: [F.power, (f) => power.frame(f.host.power, f.power_can)] }); // host/safety/powerrules.py
  bus.add('inflight', { frame: [F.inflight, (f) => inflight.frame(f)] }); // the commands the frame shows are confirmed before the windows read them
  bus.add('pitcher', { hello: [P, (m) => catcher.card.win.show(!!has(m, 'sim', 'drop'))] }); // the Pitcher only where the hub has a simulated world
  bus.add('tabs', { hello: [P, (m) => desk.tabs.offer({ pitcher: has(m, 'sim', 'drop'), disturb: m.sim?.disturb, legs: m.machineInfo?.rig === 'crank-level', compare: m.shadow })] }); // Components
  bus.add('forget', { hello: [P, () => { built.forget(); refusals.forget(); inflight.clear(); now.alert(''); }] }); // a stopped session's alarm ends with the new one
  bus.add('stage', { hello: [P, (m) => { script.configure(m.scripts); pose.home(m.home, m.space); timeline.home(m.home); timeline.limits(m.crank ?? null, m.restDeg ?? 0); legs.hello(m); }] });
  bus.add('sim-windows', { hello: [P, (m) => { catcher.hello(m); shadow.hello(m); calib.hello(m); disturbs.hello(m); drives.configure(m); bar.configure(m.sim ?? null, m.kind); pause.hello(m.sim ?? null); }] });
  bus.add('gate', { hello: [HELLO.gate, (m) => { // the power as the host says it is before the first frame; then the gate, the ball, the mode
    powerState = m.power || 'on'; off = powerState !== 'on';
    lock();
    if ((m.sim?.plateTop ?? null) !== plateTop) { // a new plant, or a real machine (no simulated ball)
      ball?.dispose(); plateTop = m.sim?.plateTop ?? null;
      ball = plateTop === null ? null : makeBall(app.v, app.rig, plateTop);
    }
    const want = modes.includes(m.mode) ? m.mode : 'idle'; // the host's: a page never picks one on connect
    sw.show(want);
    mode = null; // the host may hold another mode than this page last chose: set it again
    setMode(want, false);
  }] });
  bus.add('mode', { frame: [F.mode, (f) => { // a mode whose way in is being certified (host/safety/certify.py) is the one asked, not refused yet
    const m = inflight.askedValues('mode')?.mode ?? f.host.certifying?.mode ?? f.host.mode, on = isOn(f);
    if (on !== powered) { powered = on; ghost.visible(on && bar.ghost()); }
    if (modes.includes(m) && m !== mode) { sw.show(m); setMode(m, false); }
  }] });
  bus.add('pause', { frame: [F.pause, (f) => {
    if (!f.sim) return;
    const was = pause.paused();
    bar.frame(f.k, f.sim.rtMax ?? null);
    pause.frame(f);
    if (was && !pause.paused()) { // resumed: the target again (target.js tells it if the page leads), the walls asked meanwhile
      if (mode === 'stream') pose.retell();
      if (wanted.take()) pose.ask();
    }
  }] });
  bus.add('gate', { frame: [F.gate, (f) => { powerState = f.host.power ? f.host.power.state : 'on'; off = powerState !== 'on'; lock(); }] });
  bus.add('refusals', { frame: [F.refusals, () => refusals.frame()] });
  bus.add('world', { frame: [F.world, (f) => { if (f.sim && built.see(f)) rebuilt(); }] });
  bus.add('sim-frames', { frame: [F.sim, (f) => { catcher.frame(f); shadow.frame(f); disturbs.frame(f); }] });
  bus.add('kin', { frame: [F.pose, (f) => {
    const drawn = f.base.pose, joints = byLeg(f.q, app.rig.legs.length); // drawn as q says, no IK here (host/session/hostframe.py envelope)
    if (joints && (!shown || drawn.some((x, k) => Math.abs(x - shown.pose[k]) > 1e-6) || joints.some((q, i) => q.some((x, k) => x !== shown.joints[i][k])))) {
      app.kin.place(drawn, joints);
      shown = { pose: drawn, joints };
    }
  }] });
  bus.add('adopt', { frame: [F.pose, (f) => {
    const host = f.host, on = isOn(f);
    // this page's sliders are the target (in Move also before any page's Go: the host's own is only where it holds, and "at target" there
    // said a collapsed machine had arrived); else the host's
    const mine = slider(mode) && (lead.leads(host.targetBy) || (mode === 'move' && host.targetBy == null));
    const took = slider(mode) && on ? adopt.see(host, mine) : null;
    if (took) pose.adopt(took);
    const settled = mode === 'stream' && on ? dropped.see(host.walking ? null : host.target) : null;
    if (settled && settled.some((x, k) => Math.abs(x - pose.pose()[k]) > 1e-6)) pose.adopt(settled);
    if (!slider(mode)) ghost.place(host.target, host.targetJoints); // in Stream and Move the sliders are the target (adopted when the host's)
  }] });
  bus.add('ball', { frame: [F.ball, (f) => { if (ball && f.sim) { ball.set(f.sim.ball, f.sim.kind, f.sim.radius); ball.estimate(f.host.est, f.base.pose); } }] });
  bus.add('instruments', { frame: [F.instruments, (f) => {
    const host = f.host;
    sample(f, host, slider(mode) ? pose.pose() : host.target, mode, h); // the feed, then the instruments' numbers
    move.progress(host.move, certifyingOf(f, 'move')); // the Go's planning: the shared reader (proto/certifying.js)
    script.frame(f);
  }] });

  return {
    hello: (m) => bus.hello(m), // every (re)connect: the session may be new, or another page's
    frame: (f) => bus.frame(f), lock, // (lock: the link is back, start.js)
    planned: (p) => move.planned(p), // this page's Go
    ranges: (r) => pose.ranges(r), // this page's sliders' walls
    thrown: (t) => catcher.thrown(t), // any page's throw, with the host's arc
    preview: (t) => catcher.preview(t), // this page's aim
    readiness: (r) => { ready = newer(ready, r); lock(); }, // the modes that may run, anew (a reply carries `to`: the hub delivers it only to that page, hwc/serve/app.py:123, merged the same way; the broadcast push has none)
    cal: (m) => calib.reply(m), // the host's cal reads and calrun replies (calibrate/panel.js)
    trial: (t) => now.alert(`trial ${t.stage} ${t.mode} ${t.ended}: ${t.ok ? 'passed' : 'not passed'}`), // the Now panel's line, every page
    recorded: (r) => now.alert(`recorded ${r.name} (${r.samples} samples, ${r.ended})`), // every page: the file is written
    refused: (r) => refusals.refused(r), // one of this page's commands, by its type (refusals.js)
    error(e) { // the session's or the world's: every page
      now.alert(e.fatal ? `${e.message} — a new session on reconnect` : e.message, !!e.fatal);
      if (e.restarted) built.restarted(); // its first frame is the new machine's: rebuilt()
    },
    down: (m) => { now.reset('offline'); if (!now.sticky()) now.alert(m); lock(); },
  };
}

start(build).catch((e) => {
  fail(null, e.message); // the stage under way
  throw e;
});
