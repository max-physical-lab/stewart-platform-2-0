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
// Balance and Script go home on the host. Modes are the host's:
//   Script   a scripted trajectory (host/scripts.py), after a move home
//   Stream   the sliders stream the target; the host shapes it to 800 Hz
//   Move     the sliders place the target; Go: the host plans a min-jerk move
//   Balance  the host keeps a ball on the plate (camera → filter → balancer)
// Every page connected sees the same machine: a mode chosen on one is shown
// on all. The page is a desk of windows (win/desk.js) under one top bar
// (bar.js): controls (light cards: Power, Target, Script, Collision,
// Pitcher, Disturb), instruments (dark panels: Now, Pose · Cranks, Drives, Tracking,
// Ball, Camera); every time chart reads one feed (chart/timechart.js).
import { boot } from '../boot.js';
import { makeBall } from '../ball.js';
import { makeBar } from './bar.js';
import { frameIn, orbit } from './camera.js';
import { makeCatch } from './catch/view.js';
import { makeFeed } from './chart/timechart.js';
import { makeDisturb } from './disturb/view.js';
import { makeGhost } from './ghost.js';
import { inspectPanel } from './inspect.js';
import { makeLink } from './link.js';
import { codeLoaded, draw, fail, finish, startup } from './loader.js';
import { movePanel } from './move.js';
import { pauseControl } from './pause.js';
import { cameraPanel } from './panels/camera.js';
import { drivesPanel, trackingPanel } from './panels/drives.js';
import { nowPanel } from './panels/now.js';
import { timelinePanel } from './panels/timeline.js';
import { attachPick } from './pick.js';
import { posePanel } from './pose.js';
import { powerCard } from './power.js';
import { scriptCard } from './scriptcard.js';
import { adopter, leader, pending } from './sync.js';
import { progress, status } from './status.js';
import { viewCube } from './viewcube.js';
import { makeDesk } from './win/desk.js';
import { phoneShell } from './win/phone.js';

const MODES = ['idle', 'script', 'stream', 'move', 'balance']; // idle: no mode (the host holds; the machine may be off)
const RPM = 60 / (2 * Math.PI);
const PLAN = { left: ['power', 'target', 'script', 'collision', 'pitcher', 'disturb'], right: ['drives', 'tracking', 'ball', 'camera'],
  bottom: ['now', 'time'], fill: 'time',
  sizes: { power: 'm', target: 'm', script: 'm', collision: 'm', pitcher: 'm', disturb: 'm', now: 'm', time: 'm', drives: 'm',
    tracking: 'm', ball: 'm', camera: 's' } };
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); // mm
const ang = (a, b) => Math.max(...[3, 4, 5].map((k) => Math.abs(a[k] - b[k]))); // deg: the largest axis off

// Startup (loader.js draws each stage as it goes): the host's line opens at
// once, so its session builds while the model downloads (boot.js); the
// panels are built on its hello, and the page is up once the first frame is drawn.
async function main() {
  codeLoaded();
  // held: the latest frame before the panels; alarms: the session's errors before them (shown by them)
  let hello = null, ui = null, early = [], drawn = false, held = null;
  const alarms = [];
  const tell = (f) => (...a) => { f(...a); draw(); };
  startup.begin('host', 'connecting');
  const link = makeLink({
    onOpen: tell(() => startup.wait('host', 'waiting for the session')),
    onWarming: tell((m) => startup.steps('host', m.step, m.of, `building: ${m.name}`)),
    onHello: (h) => {
      hello = h;
      held = null; // the session's frames are the ones after its hello
      alarms.length = 0; // an earlier session's
      startup.end('host', h.build ? `build ${h.build.slice(0, 7)}` : '');
      if (ui) ui.hello(h); else early.forEach((f) => f());
    },
    onFrame: (f) => { if (ui) shown(f); else held = f; }, // a paused session sends one (its still) and no more
    onPlan: (p) => ui?.planned(p),
    onRanges: (r) => ui?.ranges(r),
    onRefused: (r) => ui?.refused(r),
    onError: (e) => { // a fatal one closes the line: a new session on reconnect
      if (ui) ui.error(e);
      else if (e.fatal) lost(`${e.message} — reconnecting`); else alarms.push(e);
    },
    onDown: (m) => (ui ? ui.down(m) : lost(m)),
  });
  function lost(why) { // the line dropped before the panels: they wait for the next session's hello
    hello = held = null;
    startup.reopen('host', why);
    draw();
  }
  const app = await boot(document.body, null, { coalesce: true, progress: { // the windows are the readout
    begin: tell(startup.begin), bytes: tell(startup.bytes), end: tell(startup.end) } });
  if (!hello) await new Promise((r) => early.push(r)); // the drive limits and scripts come with it
  startup.begin('ui');
  ui = build(app, link, hello);
  ui.hello(hello);
  startup.end('ui');
  startup.begin('frame', 'waiting for the host');
  draw();
  if (held) shown(held);
  held = null;
  alarms.splice(0).forEach((e) => ui.error(e));

  function shown(f) {
    ui.frame(f);
    if (!drawn) { drawn = true; firstFrame(app.v); }
  }
}

// the first frame is up once it is drawn: now, not in the next animation frame (its shaders
// compile in this draw; the bar goes in the same paint the frame comes up in)
function firstFrame(v) {
  v.flush();
  startup.end('frame');
  finish();
}

function build(app, link, first) {
  const ghost = makeGhost(app), feed = makeFeed();
  let bar = null;
  const desk = makeDesk({ plan: PLAN, obstacles: () => [bar?.root, document.querySelector('.viewcube')].filter(Boolean) });
  // mode: the page's; modeAsked: what it asked the host and the frames do not show yet; lead: whether its sliders are the host's target
  let mode = null, ball = null, plateTop = null, shown = null, h = first, led = false, powered = true;
  const modeAsked = pending(), lead = leader(), adopt = adopter();
  let modeRefused = -Infinity; // when the host last refused a mode (its first stream target is refused after it)

  // ---- windows, in the order a phone stacks them ----
  const now = nowPanel(desk);
  const power = powerCard(desk, link.send);
  let pose = null, inspect = null;
  const move = movePanel({ running: link.up, go: (target, speed) => { lead.sent(); adopt.sent(); link.send({ type: 'move', target, speed }); },
    getTarget: () => pose.pose(), check: () => inspect.check() });
  pose = posePanel(desk, {
    home: first.home, extent: first.space,
    drive: (p) => ghost.setPose(p),
    onPose: (p, { adopted }) => { inspect.onPose(); if (mode === 'stream' && !adopted) stream(p); },
    onSettle: () => inspect.onSettle(),
    onAsk: (p, box) => { if (slider(mode) && link.up()) link.send({ type: 'ranges', pose: p, box }); }, // band.js
    tail: move.tail, after: move.notes,
  });
  const camera = orbit(app.v);
  let pick = null; // attached below: it needs Show (inspect.js)
  inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus, onShow: () => pick?.sync() });
  const script = scriptCard(desk, link.send);
  const collision = desk.add({ id: 'collision', kind: 'card', title: 'Collision', sizes: ['m'], widths: { m: 268 },
    body: [...inspect.collide.querySelector('.fold > div').childNodes] }); // inspect.js's card, on the desk
  const catcher = makeCatch(app, { sim: link.sim, desk, feed });
  const disturbs = makeDisturb(app, { send: link.send, desk, feed, controls: camera.controls }); // the world's loads
  const timeline = timelinePanel(desk, feed, app.crankLimits);
  const tracking = trackingPanel(desk, feed);
  const drives = drivesPanel(desk, feed, { rpmMax: first.rpmMax, torqueShare: first.torqueShare });
  const eye = cameraPanel(desk, app);
  pick = attachPick(app, { show: inspect.show, shown: inspect.shown });

  const pause = pauseControl((on) => link.sim('pause', { on })); // the session's: every page shows it
  const slider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'
  // paused: nothing runs to take a target (the host would refuse it); the latest goes on Resume (frame)
  const stream = (p) => { if (pause.paused()) return; lead.sent(); adopt.sent(); link.send({ type: 'stream', pose: p }); };
  // m chosen here (send: tell the host) or on another page (shown only)
  function setMode(m, send = true) {
    if (send) modeAsked.ask(m);
    if (m === mode) return;
    mode = m;
    pose.window.show(slider(m));
    collision.show(slider(m));
    for (const n of [...move.tail, ...move.notes]) n.hidden = m !== 'move';
    script.win.show(m === 'script');
    catcher.show(m === 'balance');
    now.reset('…');
    move.cancel();
    script.cancel();
    if (!slider(m)) inspect.clear(); // no target of the user's to check: the heat map goes
    if (send) link.send({ type: 'mode', mode: m });
    if (slider(m)) {
      pose.hint(m === 'stream' ? 'streamed live' : 'then Go');
      ghost.setPose(pose.pose());
      adopt.enter(m); // the host's target, from its first frame in m: nothing sent
      pose.ask(); // the sliders' walls at the target
    } else adopt.drop();
  }

  bar = makeBar({
    modes: [['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto'],
      ['script', 'Script', 'a scripted trajectory', 'Manual'], ['move', 'Move', 'set a target, then Go', 'Manual'],
      ['stream', 'Stream', 'sliders streamed live (800 Hz)', 'Manual']],
    onMode: setMode,
    onGhost: (on) => ghost.show(on && powered),
    onRate: (k) => link.sim('timescale', { k }), // the session's: every page shows it (frames)
    feed, onReset: () => desk.reset(), show: inspect.showControls, pause: pause.button,
  });
  document.body.append(pause.badge);
  viewCube(app.v, camera); // bottom right
  desk.ready();
  let refit = () => {};
  const phone = phoneShell({ desk: document.querySelector('.desk'), bar: bar.root, onCover: () => refit() });
  refit = frameIn(app.v, phone.cover); // a phone: the part its windows leave; else centered under them

  return {
    hello(m) { // every (re)connect: the session may be new, or another page's
      h = m;
      lead.hello(m.you);
      modeAsked.clear();
      now.alert(''); // a stopped session's alarm ends with the new one
      script.configure(m.scripts);
      pose.home(m.home, m.space);
      timeline.home(m.home);
      catcher.hello(m);
      disturbs.hello(m);
      drives.configure(m);
      bar.configure(m.sim ?? null);
      pause.hello(m.sim ?? null);
      bar.lock(!!m.power && m.power !== 'on'); // before the first frame says so
      if ((m.sim?.plateTop ?? null) !== plateTop) { // a new plant, or a real machine (no simulated ball)
        ball?.dispose();
        plateTop = m.sim?.plateTop ?? null;
        ball = plateTop === null ? null : makeBall(app.v, app.rig, plateTop);
      }
      const want = MODES.includes(m.mode) ? m.mode : 'idle'; // the host's: a page never picks one on connect
      bar.show(want);
      mode = null; // the host may hold another mode than this page last chose: set it again
      setMode(want, false);
    },
    frame(f) {
      // a mode whose way in is being certified (host/certify.py) is the one asked, not refused yet
      const host = f.host, m = modeAsked.see(host.certifying?.mode ?? host.mode);
      power.frame(host.power);
      const on = !host.power || host.power.state === 'on'; // off: no target to show, nothing to drive
      if (on !== powered) { powered = on; ghost.show(on && bar.ghost()); }
      bar.lock(!on);
      if (MODES.includes(m) && m !== mode) { bar.show(m); setMode(m, false); }
      if (f.sim) {
        const was = pause.paused();
        bar.frame(f.sim.k, f.sim.rtMax ?? null);
        pause.frame(f.sim);
        if (was && !pause.paused() && mode === 'stream' && led) stream(pose.pose()); // resumed: the sliders' latest
      }
      catcher.frame(f);
      disturbs.frame(f);
      const drawn = f.sim ? f.sim.world : host.pose;
      const joints = f.sim ? f.sim.joints : host.joints; // the host's: drawn as they are, no IK here (host/report.py)
      if (joints && (!shown || drawn.some((x, k) => Math.abs(x - shown.pose[k]) > 1e-6)
        || joints.some((q, i) => q.some((x, k) => x !== shown.joints[i][k])))) {
        app.kin.place(drawn, joints);
        shown = { pose: drawn, joints };
      }
      // this page's sliders are the target (in Move also before any page's Go: the host's own is
      // only where it holds, and "at target" there said a collapsed machine had arrived); else the host's
      const mine = led = slider(mode) && (lead.leads(host.targetBy) || (mode === 'move' && host.targetBy == null));
      const took = slider(mode) && on ? adopt.see(host, mine) : null;
      if (took) pose.adopt(took);
      if (!slider(mode)) ghost.place(host.target, host.targetJoints); // in Stream and Move the sliders are the target (adopted when the host's)
      if (ball && f.sim) {
        ball.set(f.sim.ball, f.sim.kind, f.sim.radius);
        ball.estimate(host.est, drawn);
      }
      const goal = slider(mode) ? pose.pose() : host.target;
      const load = f.sim?.load ?? null, rpm = host.qd ? Math.max(...host.qd.map((w) => Math.abs(w) * h.ratio * RPM)) : null;
      const toGoal = dist(host.pose, goal), lag = dist(host.pose, host.setpoint), b = catcher.ball();
      feed.push({ ...disturbs.sample(f), t: host.t, goal, pose: host.pose, q: host.q, qTarget: host.qTarget,
        loadMax: load ? 100 * Math.max(...load) : null, wMax: rpm == null ? null : (100 * rpm) / h.rpmMax,
        dist: toGoal, lag, ballR: b ? Math.hypot(...b.pos) : null, estR: host.est ? Math.hypot(...host.est.pos) : null });
      const toDeg = ang(host.pose, goal), lagDeg = ang(host.pose, host.setpoint);
      now.update({ status: catcher.status(status(f, { mode, goal, ...h.balance })), progress: progress(f), dist: toGoal,
        deg: toDeg, t: host.t });
      timeline.update(feed.hist.last(), lag);
      drives.update(load);
      tracking.update(toGoal, lag, toDeg, lagDeg);
      eye.update(host);
      move.progress(host.move, host.certifying?.move ? host.certifying : null);
      script.frame(f);
    },
    planned: (p) => move.planned(p), // this page's Go
    ranges: (r) => pose.ranges(r), // this page's sliders' walls
    refused(r) { // one of this page's commands, by its type
      // a drag sent as another page left Stream, or the first target after a refused Stream: moot (the mode's says why)
      if (r.re === 'stream' && (mode !== 'stream' || performance.now() - modeRefused < 1000)) return;
      if (r.re === 'mode') modeRefused = performance.now();
      const card = r.re === 'sim' && ['disturb', 'undisturb'].includes(r.action) ? disturbs
        : { move, script, stopScript: script, sim: catcher, power }[r.re];
      if (card) card.failed(r.message);
      else now.alert(`${r.re ?? 'command'}: ${r.message}`);
      if (r.re === 'mode') modeAsked.clear(); // follow the host's mode again
      if (r.re === 'sim') { // by its action when the host says (else both: they may have been)
        if (!r.action || r.action === 'timescale') bar.failedRate();
        if (!r.action || r.action === 'pause') pause.failed();
      }
    },
    error(e) { // the session's or the world's: every page
      now.alert(e.fatal ? `${e.message} — a new session on reconnect` : e.message, !!e.fatal);
      // a restarted machine is on at pose 0, the mode kept: the leading page's sliders still say where to go
      if (e.restarted && mode === 'stream' && led) stream(pose.pose());
    },
    down: (m) => { now.reset('offline'); if (!now.sticky()) now.alert(m); },
  };
}

main().catch((e) => {
  fail(null, e.message); // the stage under way
  throw e;
});
