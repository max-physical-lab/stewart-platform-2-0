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
//   Stream   the sliders stream the target; the host shapes it to the F5 rate (hostwords f5Hz)
//   Move     the sliders place the target; Go: the host plans a min-jerk move
//   Balance  the host keeps a ball on the plate (camera → filter → balancer)
// Every page connected sees the same machine: a mode chosen on one is shown
// on all. The page is a desk of windows (win/desk.js) under one top bar
// (bar.js): controls (light cards: Power, Target, Script, Collision,
// Pitcher, Disturb), instruments (dark panels: Now, Pose · Cranks, Drives, Tracking,
// Ball, Camera); every time chart reads one feed (chart/timechart.js).
import { makeBall } from '../shared/ball.js';
import { makeBar } from './bar.js';
import { frameIn, orbit } from './camera.js';
import { makeCatch } from './catch/view.js';
import { makeFeed } from './chart/timechart.js';
import { makeDisturb } from './disturb/view.js';
import { attachDrag } from './drag.js';
import { settler } from './dragmath.js';
import { makeGhost } from './ghost.js';
import { ask } from '../shared/inspect.js';
import { inspectPanel } from './inspect.js';
import { fail } from './loader.js';
import { movePanel } from './move.js';
import { pauseControl } from './pause.js';
import { reloadPrompt } from './rebuilt.js';
import { MODES, PLAN } from './plan.js';
import { cameraPanel } from './panels/camera.js';
import { drivesPanel, trackingPanel } from './panels/drives.js';
import { nowPanel } from './panels/now.js';
import { timelinePanel } from './panels/timeline.js';
import { attachPick } from './pick.js';
import { posePanel } from './pose.js';
import { setWords, words } from './hostwords.js';
import { powerCard } from './power.js';
import { scriptCard } from './scriptcard.js';
import { start } from './start.js';
import { adopter, leader, machine, paused, pending } from './sync.js';
import { progress, status } from './status.js';
import { ang, dist, RPM } from './units.js';
import { viewCube } from './viewcube.js';
import { makeDesk } from './win/desk.js';
import { phoneShell } from './win/phone.js';

function build(app, link, first) {
  const ghost = makeGhost(app), feed = makeFeed();
  let bar = null;
  const desk = makeDesk({ plan: PLAN, obstacles: () => [bar?.root, document.querySelector('.viewcube')].filter(Boolean) });
  // mode: the page's; modeAsked: what it asked the host and the frames do not show yet; lead: whether its sliders are the host's target
  let mode = null, ball = null, plateTop = null, shown = null, h = first, powered = true;
  const modeAsked = pending(), lead = leader(), adopt = adopter(), wanted = paused(), built = machine();
  let modeRefused = -Infinity; // when the host last refused a mode (its first stream target is refused after it)
  let lateStream = null, lateTimer = 0; // a stream refusal, judged by the frame after it (or LATE_MS on)

  // ---- windows, in the order a phone stacks them ----
  const now = nowPanel(desk);
  const power = powerCard(desk, link.send);
  let pose = null, inspect = null;
  const move = movePanel({ running: link.up, go: (target, speed) => { lead.sent(); adopt.sent(); link.send({ type: 'move', target, speed }); },
    getTarget: () => pose.pose(), check: () => inspect.check() });
  pose = posePanel(desk, {
    home: first.home, extent: first.space,
    host: (body, signal) => ask('place', body, { signal }), show: (v) => ghost.show(v), // target.js decides, the ghost draws
    onPose: () => inspect.onPose(),
    stream: (p) => stream(p), // target.js decides when (Stream, the page leading); false: not sent (paused)
    onSettle: () => { if (slider(mode)) inspect.onSettle(); }, // a decision that lands after the mode left: no check
    onAsk: (p, box) => { // band.js; paused: asked on Resume
      if (slider(mode) && link.up()) { if (pause.paused()) wanted.mark(); else link.send({ type: 'ranges', pose: p, box }); }
    },
    tail: move.tail, after: move.notes,
  });
  const camera = orbit(app.v);
  let pick = null; // attached below: it needs Show (inspect.js)
  inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus, onShow: () => pick?.sync() });
  const script = scriptCard(desk, link.send);
  const collision = desk.add({ id: 'collision', kind: 'card', title: 'Collision', sizes: ['m'], widths: { m: 268 },
    body: inspect.collide }); // inspect.js's card body, on the desk
  const catcher = makeCatch(app, { sim: link.sim, desk, feed });
  const disturbs = makeDisturb(app, { send: link.send, desk, feed, controls: camera.controls }); // the world's loads
  const timeline = timelinePanel(desk, feed);
  const tracking = trackingPanel(desk, feed);
  const drives = drivesPanel(desk, feed, { rpmMax: first.rpmMax, torqueShare: first.torqueShare });
  const eye = cameraPanel(desk, app);
  pick = attachPick(app, { show: inspect.show, shown: inspect.shown });
  const dropped = settler(); // Stream: after a drop, the target becomes where the host's walk along the wall ended
  attachDrag(app, camera, { active: () => slider(mode) && powered && link.up(), pose: () => pose.pose(),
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

  const pause = pauseControl((on) => link.sim('pause', { on })); // the session's: every page shows it
  // paused, the host takes no mode and no other ball (it says: Resume first) and no frame comes to put the page back
  // in the one it had: the controls wait; a machine that is not on takes no mode either
  const lock = (off) => { bar.lock(off || pause.paused()); catcher.card.lock(pause.paused()); };
  const slider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'
  // paused: nothing runs to take a target (the host would refuse it); the latest goes on Resume (frame)
  // -> sent (paused: not; the page still leads, so a resume tells the target: pose.retell)
  const stream = (p) => {
    if (pause.paused()) return false;
    dropped.cancel(); lead.sent(); adopt.sent(); link.send({ type: 'stream', pose: p });
    return true;
  };
  // the host's machine was built anew (another ball on any page, a reset, a restart after a failure): it is at pose 0
  // with nobody's target. In Stream a page that leads tells its target again; one that does not takes the host's
  const rebuilt = () => {
    if (mode !== 'stream') return;
    if (pose.leads()) pose.retell(); else adopt.enter(mode);
  };
  // a stream the host refused is moot when this page is no longer in Stream (another page left it: its frame
  // says so, and follows the refusal) or a mode was just refused (the first target after it): judged on that frame
  const LATE_MS = 300; // no frame comes (paused): judged anyway
  const judge = () => {
    clearTimeout(lateTimer);
    const r = lateStream;
    lateStream = null;
    if (r && mode === 'stream' && performance.now() - modeRefused >= 1000) report(r);
  };
  function report(r) { // a refused command of this page: on its card by its type, else on the Now panel
    if (r.re === 'mode') modeRefused = performance.now();
    const card = r.re === 'sim' && ['disturb', 'undisturb'].includes(r.action) ? disturbs
      : { move, script, stopScript: script, sim: catcher, power }[r.re];
    if (card) card.failed(r.message, r.action);
    else now.alert(`${r.re ?? 'command'}: ${r.message}`);
    if (r.re === 'mode') modeAsked.clear(); // follow the host's mode again
    if (r.re === 'sim') { // by its action (the host says which; else both: they may have been)
      if (!r.action || r.action === 'timescale') bar.failedRate();
      if (!r.action || r.action === 'pause') pause.failed();
    }
  }
  // m chosen here (send: tell the host) or on another page (shown only)
  function setMode(m, send = true) {
    if (send) modeAsked.ask(m);
    if (m === mode) return;
    mode = m;
    pose.window.show(slider(m));
    collision.show(slider(m));
    for (const n of [...move.tail, ...move.notes]) n.hidden = m !== 'move';
    script.win.show(m === 'script');
    catcher.show(m === 'balance' || m === 'catch');
    now.reset('…');
    move.cancel();
    script.cancel();
    if (!slider(m)) inspect.clear(); // no target of the user's to check: the heat map goes
    if (send) link.send({ type: 'mode', mode: m });
    if (slider(m)) {
      pose.hint(m === 'stream' ? 'streamed live' : 'then Go');
      pose.redraw(); // the target on the ghost and the sliders, its walls asked
      pose.streaming(m === 'stream');
      adopt.enter(m); // the host's target, from its first frame in m: nothing sent
    } else {
      pose.idle(); // the ghost is the host's target (frames): no slider question drawn over it
      pose.streaming(false);
      adopt.drop();
    }
  }

  bar = makeBar({
    modes: [['balance', 'Balance', 'the host keeps a ball on the plate', 'Auto'],
      ['catch', 'Catch', 'the host catches a dropped ball, then balances it', 'Auto'],
      ['script', 'Script', 'a scripted trajectory', 'Manual'], ['move', 'Move', 'set a target, then Go', 'Manual'],
      ['stream', 'Stream', 'sliders streamed live', 'Manual']],
    onMode: setMode,
    onGhost: (on) => ghost.visible(on && powered),
    onRate: (k) => link.sim('timescale', { k }), // the session's: every page shows it (frames)
    feed, onReset: () => desk.reset(), show: inspect.showControls, pause: pause.button,
  });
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
      bar.retitle('stream', `manual: sliders streamed live (${words.f5Hz} Hz)`);
      lead.hello(m.you);
      built.forget();
      lateStream = null;
      modeAsked.clear();
      now.alert(''); // a stopped session's alarm ends with the new one
      script.configure(m.scripts);
      pose.home(m.home, m.space);
      timeline.home(m.home);
      timeline.limits(m.crank ?? null);
      catcher.hello(m);
      disturbs.hello(m);
      drives.configure(m);
      bar.configure(m.sim ?? null);
      pause.hello(m.sim ?? null);
      lock(!!m.power && m.power !== 'on'); // before the first frame says so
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
      if (on !== powered) { powered = on; ghost.visible(on && bar.ghost()); }
      if (MODES.includes(m) && m !== mode) { bar.show(m); setMode(m, false); }
      if (f.sim) {
        const was = pause.paused();
        bar.frame(f.sim.k, f.sim.rtMax ?? null);
        pause.frame(f.sim);
        if (was && !pause.paused()) { // resumed: the target again (target.js tells it if the page leads), the walls asked meanwhile
          if (mode === 'stream') pose.retell();
          if (wanted.take()) pose.ask();
        }
      }
      lock(!on);
      if (lateStream) judge(); // the mode is this frame's now
      if (f.sim && built.see(f.sim)) rebuilt();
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
    thrown: (t) => catcher.thrown(t), // any page's throw, with the host's arc
    preview: (t) => catcher.preview(t), // this page's aim
    refused(r) { // one of this page's commands, by its type; a stream's is judged on the next frame (judge)
      if (r.re !== 'stream') { report(r); return; }
      lateStream = r;
      clearTimeout(lateTimer);
      lateTimer = setTimeout(judge, LATE_MS);
    },
    error(e) { // the session's or the world's: every page
      now.alert(e.fatal ? `${e.message} — a new session on reconnect` : e.message, !!e.fatal);
      if (e.restarted) built.restarted(); // its first frame is the new machine's: rebuilt()
    },
    down: (m) => { now.reset('offline'); if (!now.sticky()) now.alert(m); },
  };
}

start(build).catch((e) => {
  fail(null, e.message); // the stage under way
  throw e;
});
