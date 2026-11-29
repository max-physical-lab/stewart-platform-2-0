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
// console fixed at the top right (console.js: the machine, who drives, E-stop, modes, a sim's time and world): controls (light cards: Power, Target, Script, Collision, Pitcher, Return, Rally, Disturb),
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
import { lockModes, modeList, newer } from './modebar.js';
import { modeSwitch } from './modeswitch.js';
import { poseControl } from './posecontrol.js';
import { movePanel } from './move.js';
import { pauseControl } from './pause.js';
import { reloadPrompt } from './rebuilt.js';
import { makeRefusals } from './refusals.js';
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
import { setWords, words } from './hostwords.js';
import { powerCard } from './power.js';
import { scriptCard } from './scriptcard.js';
import { start } from './start.js';
import { adopter, leader, machine, paused, pending } from './sync.js';
import { gateFrom, has, targetHint, whyNot } from './status.js';
import { viewCube } from './viewcube.js';
import { makeDesk } from './win/desk.js';
import { phoneShell } from './win/phone.js';
import { legsPanel } from './panels/legs.js';
const BOTH = new URLSearchParams(location.search).get('view') === 'both'; // the real machine and its shadow side by side (host/hubs.py views)
function build(app, link, first) {
  const twin = BOTH ? twinBeside(app) : null; // Both: the shadow as a whole machine beside this one (compare/twin.js)
  if (twin) widenView(app.v, twin.offset); // before the orbit keeps its home
  const ghost = twin ? twin.intent(makeGhost(app)) : makeGhost(app), feed = makeFeed(); // the target: the intent, on both machines
  let bar = null, lib = null;
  const hubs = hubSwitch(); // top center: SIM | REAL, this tab's machine (hubswitch.js)
  const desk = library(makeDesk({ plan: PLAN, obstacles: () => [bar?.root, document.querySelector('.viewcube')].filter(Boolean),
    band: () => [bar?.root, hubs.root, lib?.fab] })); // the console, the switcher, Components: fixed, nothing laid over them
  // mode: the page's; modeAsked: what it asked the host and the frames do not show yet; lead: whether its sliders are the host's target
  let mode = null, ball = null, plateTop = null, shown = null, h = first, powered = true, modes = [];
  let off = false, ready = first.readiness; // the power is not on (hello, then frames); which modes may run (hello, readiness)
  const modeAsked = pending(), lead = leader(), adopt = adopter(), wanted = paused(), built = machine();

  // ---- windows, in the order a phone stacks them ----
  const now = nowPanel(desk);
  const power = powerCard(desk, link.send), legs = legsPanel(desk, link.send);
  let pose = null, inspect = null;
  const move = movePanel({ running: link.up, go: (target, speed) => { lead.sent(); adopt.sent(); link.send({ type: 'move', target, speed }); },
    getTarget: () => pose.pose(), check: () => inspect.check() });
  pose = posePanel({
    home: first.home, extent: first.space,
    host: (body, signal) => ask('place', body, { signal }), show: (v) => ghost.show(v), // target.js decides, the ghost draws
    onPose: () => inspect.onPose(),
    stream: (p) => stream(p), // target.js decides when (Stream, the page leading); false: not sent (paused)
    onSettle: () => { if (slider(mode)) inspect.onSettle(); }, // a decision that lands after the mode left: no check
    onAsk: (p, box) => { // band.js; paused: asked on Resume
      if (slider(mode) && link.up() && has(h, 'ranges')) { if (pause.paused()) wanted.mark(); else link.send({ type: 'ranges', pose: p, box }); }
    },
    tail: move.tail, after: move.notes,
  });
  const camera = orbit(app.v);
  const slider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'
  // the page's one gate (status.js): what it may send the host now; every control reads it
  const lease = makeLease({ send: link.send, up: link.up }), pill = machinePill(); // who drives (lease.js); which machine
  const gateOf = () => gateFrom({ up: link.up(), paused: pause.paused(), off, lead: lease.view().lead });
  // the one owner of a press on the 3D view (pointer.js): Move where the plate can be dragged, Disturb elsewhere
  const router = makeRouter(app.v.renderer.domElement, { controls: camera.controls, canMove: () => slider(mode) && gateOf().ok,
    why: () => (slider(mode) ? whyNot(gateOf()) : 'Move edits the target in Stream or Move mode'), say: (m) => bar?.say(m) });
  router.onCancel(() => move.escape()); // Escape: a pending Go is dropped, never sent
  let pick = null; // attached below: it needs Show (inspect.js)
  inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus, onShow: () => pick?.sync() });
  const script = scriptCard(link.send);
  const sw = modeSwitch({ modes: modeList(first), onMode: (m) => setMode(m) }); // the host's modes, at the top of Pose control
  const poseCtl = poseControl(desk, { sw, pose, script });
  const collision = desk.add({ id: 'collision', kind: 'card', title: 'Collision', sizes: ['m'], widths: { m: 268 },
    body: inspect.collide }); // inspect.js's card body, on the desk (a Calibration window: Live | Off)
  const catcher = makeCatch(app, { sim: link.sim, desk, feed });
  const disturbs = makeDisturb(app, { send: link.send, desk, feed, controls: camera.controls, router, onLoads: (on) => bar?.loads(on) }); // the world's loads (their gestures are the Disturb tool's)
  const shadow = shadowTwin(app, desk, { send: link.send, feed, twin }); // the sim beside the real machine (compare/shadow.js): nothing built without one
  const calib = calibratePanel(desk, { send: link.send }); // the Calibration windows and reads (calibrate/panel.js)
  lib = libraryMenu(desk); const pal = palette({ verbs: () => first.verbs ?? [] }); // Components (library.js); the ⌘K palette (palette.js)
  const calOn = () => calib.active(!desk.tabs.isAway('calibrate')); desk.tabs.onChange(calOn); calOn(); // its reads while it is on the desk
  document.body.append(pal.root); document.addEventListener('keydown', pal.shortcut);
  const { timeline, drives, sample } = instrumentsPanel(desk, app, feed, first, { now, disturbs, catcher, shadow }); // panels/instruments.js
  pick = attachPick(app, router, { show: inspect.show, shown: inspect.shown });
  const dropped = settler(); // Stream: after a drop, the target becomes where the host's walk along the wall ended
  attachDrag(app, camera, router, { active: () => slider(mode) && gateOf().ok, streaming: () => mode === 'stream', pose: () => pose.pose(),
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

  const pause = pauseControl((on) => link.sim('pause', { on }), { busy: () => router.busy(), up: () => link.up() }); // the session's: every page shows it
  // the controls wait while the gate says why (each says it: title, chip, line); the router and the hint follow
  const lock = () => {
    const g = gateOf();
    lockModes(sw, ready, whyNot(g)); bar.lock(whyNot(g)); poseCtl.readiness(ready);
    catcher.card.lock(whyNot(g, { off: false }));
    power.gate(whyNot(g, { off: false }), whyNot(g, { off: false, paused: false }));
    pose.lock(mode === 'stream' ? whyNot(g) : null); // Stream's sliders and Rest send; Move's draft stays editable
    move.gate(whyNot(g));
    if (slider(mode)) pose.hint(targetHint(mode, whyNot(g))); // the Target's line: only where its sliders are the target
    router.sync();
  };
  // paused: nothing runs to take a target (the host would refuse it); the latest goes on Resume (frame)
  // -> sent (paused: not; the page still leads, so a resume tells the target: pose.retell)
  const stream = (p) => {
    if (pause.paused()) return false;
    dropped.cancel(); lead.sent(); adopt.sent(); link.send({ type: 'stream', target: p });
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
    if (send) modeAsked.ask(m);
    if (m === mode) return;
    mode = m;
    poseCtl.select(m); // its template: six axes (Stream, Move), the menu (Script), Auto's words, Hold's
    collision.show(slider(m), 'Streaming or Move');
    for (const n of [...move.tail, ...move.notes]) n.hidden = m !== 'move';
    catcher.show(m === 'balance');
    now.reset('…');
    move.cancel();
    script.cancel();
    if (!slider(m)) inspect.clear(); // no target of the user's to check: the heat map goes
    if (send) link.send({ type: 'mode', mode: m });
    if (slider(m)) {
      pose.hint(targetHint(m, whyNot(gateOf())));
      pose.redraw(); // the target on the ghost and the sliders, its walls asked
      pose.streaming(m === 'stream');
      adopt.enter(m); // the host's target, from its first frame in m: nothing sent
    } else {
      pose.idle(); // the ghost is the host's target (frames): no slider question drawn over it
      pose.streaming(false);
      adopt.drop();
    }
  }

  bar = makeConsole({ machine: pill, lease: lease.root, tabs: lib.phone, palette: pal.button,
    onGhost: (on) => ghost.visible(on && powered),
    onRate: (k) => link.sim('timescale', { k }), // the session's: every page shows it (frames)
    feed, onReset: () => desk.reset(), show: inspect.showControls, pause: pause.button, onEndLoads: () => disturbs.stopAll(),
  });
  bar.tools(router); // ✥ Move pose | ✋ Disturb: the tool of a press on the view
  const refusals = makeRefusals({ now, pose, move, script, catcher, power, disturbs, modeAsked, bar, pause, mode: () => mode });
  const reload = reloadPrompt();
  document.body.append(pause.badge, reload.root);
  viewCube(app.v, camera); // bottom right
  desk.ready();
  let refit = () => {};
  const phone = phoneShell({ desk: document.querySelector('.desk'), bar: bar.root, onCover: () => refit() });
  refit = frameIn(app.v, phone.cover); // a phone: the part its windows leave; else centered under them

  return {
    hello(m) { // every (re)connect: the session may be new, or another page's
      h = m;
      reload.hello(m.build);
      setWords(m);
      sw.retitle('stream', `streaming: sliders streamed live (${words.f5Hz} Hz)`); poseCtl.hello(m.modes);
      lead.hello(m.you);
      modes = modeNames(m); // hello.modes: the host's registry (host/modereg.py MODES)
      ready = m.readiness; lease.hello(m); pill.hello(m); power.hello(m);
      catcher.card.win.show(!!has(m, 'sim', 'drop')); // the Pitcher only where the hub has a simulated world
      desk.tabs.offer({ pitcher: has(m, 'sim', 'drop'), disturb: m.sim?.disturb, legs: m.machineInfo?.rig === 'crank-level', compare: m.shadow }); // Components: this machine's
      built.forget();
      refusals.forget();
      modeAsked.clear();
      now.alert(''); // a stopped session's alarm ends with the new one
      script.configure(m.scripts);
      pose.home(m.home, m.space);
      timeline.home(m.home); timeline.limits(m.crank ?? null, m.restDeg ?? 0);
      catcher.hello(m); shadow.hello(m); calib.hello(m);
      disturbs.hello(m);
      drives.configure(m);
      bar.configure(m.sim ?? null, m.kind); pause.hello(m.sim ?? null);
      off = !!m.power && m.power !== 'on'; // before the first frame says so
      lock();
      if ((m.sim?.plateTop ?? null) !== plateTop) { // a new plant, or a real machine (no simulated ball)
        ball?.dispose();
        plateTop = m.sim?.plateTop ?? null;
        ball = plateTop === null ? null : makeBall(app.v, app.rig, plateTop);
      }
      const want = modes.includes(m.mode) ? m.mode : 'idle'; // the host's: a page never picks one on connect
      sw.show(want);
      mode = null; // the host may hold another mode than this page last chose: set it again
      setMode(want, false);
    },
    frame(f) {
      // a mode whose way in is being certified (host/certify.py) is the one asked, not refused yet
      const host = f.host, m = modeAsked.see(host.certifying?.mode ?? host.mode);
      power.frame(host.power, f.power_can); // what the host says may run now (host/powerrules.py)
      lease.frame(f); pill.frame(f); legs.frame(f.legs); // (the crank-level rig's card: hidden unless frame.legs is there, panels/legs.js)
      const on = !host.power || host.power.state === 'on'; // off: no target to show, nothing to drive
      if (on !== powered) { powered = on; ghost.visible(on && bar.ghost()); }
      if (modes.includes(m) && m !== mode) { sw.show(m); setMode(m, false); }
      if (f.sim) {
        const was = pause.paused();
        bar.frame(f.k, f.sim.rtMax ?? null);
        pause.frame(f);
        if (was && !pause.paused()) { // resumed: the target again (target.js tells it if the page leads), the walls asked meanwhile
          if (mode === 'stream') pose.retell();
          if (wanted.take()) pose.ask();
        }
      }
      off = !on;
      lock();
      refusals.frame();
      if (f.sim && built.see(f)) rebuilt();
      catcher.frame(f); shadow.frame(f);
      disturbs.frame(f);
      const drawn = f.sim ? f.base.pose : host.drawn ?? host.pose; // the real host's `drawn`: the pose its joints are drawn at (the measured one, else the nearest the encoders close on)
      const joints = f.sim ? byLeg(f.q, app.rig.legs.length) : host.joints; // the host's: drawn as they are, no IK here (host/report.py)
      if (joints && (!shown || drawn.some((x, k) => Math.abs(x - shown.pose[k]) > 1e-6)
        || joints.some((q, i) => q.some((x, k) => x !== shown.joints[i][k])))) {
        app.kin.place(drawn, joints);
        shown = { pose: drawn, joints };
      }
      // this page's sliders are the target (in Move also before any page's Go: the host's own is
      // only where it holds, and "at target" there said a collapsed machine had arrived); else the host's
      const mine = slider(mode) && (lead.leads(host.targetBy) || (mode === 'move' && host.targetBy == null));
      const took = slider(mode) && on ? adopt.see(host, mine) : null;
      if (took) pose.adopt(took);
      const settled = mode === 'stream' && on ? dropped.see(host.walking ? null : host.target) : null;
      if (settled && settled.some((x, k) => Math.abs(x - pose.pose()[k]) > 1e-6)) pose.adopt(settled);
      if (!slider(mode)) ghost.place(host.target, host.targetJoints); // in Stream and Move the sliders are the target (adopted when the host's)
      if (ball && f.sim) {
        ball.set(f.sim.ball, f.sim.kind, f.sim.radius);
        ball.estimate(host.est, drawn);
      }
      const goal = slider(mode) ? pose.pose() : host.target;
      sample(f, host, goal, mode, h); // the feed, then the instruments' numbers
      move.progress(host.move, host.certifying?.move ? host.certifying : null);
      script.frame(f);
    },
    planned: (p) => move.planned(p), // this page's Go
    ranges: (r) => pose.ranges(r), // this page's sliders' walls
    thrown: (t) => catcher.thrown(t), // any page's throw, with the host's arc
    preview: (t) => catcher.preview(t), // this page's aim
    readiness: (r) => { ready = newer(ready, r); lock(); }, // the modes that may run, anew
    cal: (m) => calib.reply(m), // the host's cal reads and calrun replies (calibrate/panel.js)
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
