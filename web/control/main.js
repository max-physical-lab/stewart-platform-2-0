// User page entry (control.html): the operator's panel of the machine. The
// host (host/server.py, Python) is the only controller; this page sends it
// commands over /ws (link.js) and draws what it reports. Its own tab, its own
// scene: what the user does here never touches the agent's page (index.html).
//
// The solid machine is the platform where the machine says it is (the
// simulated world's true pose; a real machine's encoders); the translucent
// ghost is the target: the sliders' pose in Stream and Move, the host's
// setpoint in Script and Balance. Modes are the host's:
//   Script   a scripted trajectory (host/scripts.py), after a move home
//   Stream   the sliders stream the target; the host shapes it to 800 Hz
//   Move     the sliders place the target; Go: the host plans a min-jerk move
//   Balance  the host keeps a ball on the plate (camera → filter → balancer)
// The Ball card is in every mode: the ball is the simulated world's (drop it
// and steer the plate by hand in Stream, or let the host balance it).
// Every page connected sees the same machine: a mode chosen on one is shown
// on all. A floating window (eyecam.js) shows the camera under the cover.
import { boot } from '../boot.js';
import { makeBall } from '../ball.js';
import { makeBar } from './bar.js';
import { cameraCard, centerBetweenDocks } from './camera.js';
import { makeDash } from './dash.js';
import { eyeCam } from './eyecam.js';
import { makeGhost } from './ghost.js';
import { inspectPanel } from './inspect.js';
import { makeLink } from './link.js';
import { movePanel } from './move.js';
import { ballCard } from './ballcard.js';
import { attachPick } from './pick.js';
import { posePanel } from './pose.js';
import { scriptCard } from './scriptcard.js';
import { progress, status } from './status.js';
import { card, el, fold, shut } from './ui.js';

const HOME = [0, 0, 0, 0, 0, 0];
const MODES = ['script', 'stream', 'move', 'balance'];
const left = document.getElementById('left'), right = document.getElementById('right');
const bottom = document.getElementById('bottom');
const loading = document.getElementById('loading');

async function main() {
  const app = await boot(document.body, null, { coalesce: true }); // the panels are the readout
  let hello = null, ui = null, early = [];
  const link = makeLink({
    onHello: (h) => { hello = h; if (ui) ui.hello(h); else early.forEach((f) => f()); },
    onFrame: (f) => ui?.frame(f),
    onPlan: (p) => ui?.planned(p),
    onError: (m, fatal) => (ui ? ui.error(m, fatal) : (loading.textContent = `ERROR: ${m}`)),
    onDown: (m) => (ui ? ui.down(m) : loading.textContent.startsWith('ERROR') || (loading.textContent = m)),
  });
  if (!hello) await new Promise((r) => early.push(r)); // the drive limits and scripts come with it
  loading.remove();
  ui = build(app, link, hello);
  ui.hello(hello);
}

function build(app, link, first) {
  const ghost = makeGhost(app);
  const dash = makeDash(right, bottom, { rpmMax: first.rpmMax, torqueShare: first.torqueShare });
  // mode: the page's; pending: one it sent the host has not shown yet (older
  // frames still carry the last one); own: this page chose it (its sliders lead)
  let mode = null, pending = null, own = false, ball = null, plateTop = null, shown = null, h = first;
  let slowSent = null; // a timescale sent, not yet in the frames
  const PENDING_MS = 2000; // a sent mode or timescale not shown by then was refused (an error says why)
  const late = (sent) => performance.now() - sent.t > PENDING_MS;

  // ---- cards ----
  const pose = posePanel(app, {
    drive: (p) => ghost.setPose(p),
    onPose: (p) => { inspect.onPose(); own = true; if (mode === 'stream') link.send({ type: 'stream', pose: p }); },
    onSettle: () => inspect.onSettle(),
  });
  const camera = cameraCard(app.v);
  let pick = null; // attached below: it needs the Show card
  const inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus,
    onShow: () => pick?.sync() });
  const move = movePanel({ running: link.up, go: (target, speed) => { own = true; link.send({ type: 'move', target, speed }); },
    getTarget: pose.pose, check: inspect.check });
  const script = scriptCard(link.send);
  const ballTools = ballCard(link.sim); // every mode: the ball is the world's, not a mode's
  const balance = card('Balance', el('p', { class: 'hint' },
    'the host keeps the ball on the plate (camera → filter → balancer); put one on with the Ball card'));
  const [, showCard] = inspect.root;
  pick = attachPick(app, { show: inspect.show, shown: inspect.shown });
  left.querySelector('#left-body > .stack').append(pose.root, move.root, script.root, balance,
    inspect.collide, ballTools.root, showCard, camera.root);
  centerBetweenDocks(app.v, left, right, bottom);
  eyeCam(app); // floats over everything: placed after the docks

  const cards = { script: [script.root], stream: [pose.root, inspect.collide],
    move: [pose.root, move.root, inspect.collide], balance: [balance] };
  const slider = (m) => m === 'stream' || m === 'move'; // the target is the sliders'
  // m chosen here (send: tell the host) or on another page (shown only)
  function setMode(m, send = true) {
    own = send;
    if (send) pending = { mode: m, t: performance.now() };
    if (m === mode) return;
    mode = m;
    for (const c of [pose.root, move.root, script.root, balance, inspect.collide]) c.hidden = !cards[m].includes(c);
    dash.reset('…');
    move.cancel();
    script.cancel();
    if (!slider(m)) inspect.clear(); // no target of the user's to check: the heat map goes
    if (send) link.send({ type: 'mode', mode: m });
    if (slider(m)) {
      pose.hint(m === 'stream' ? 'streamed live' : 'then Go');
      ghost.setPose(pose.pose());
      if (send && m === 'stream') link.send({ type: 'stream', pose: pose.pose() });
    }
  }

  const bar = makeBar(document.getElementById('bar'), {
    modes: [['script', 'Script', 'a scripted trajectory'], ['stream', 'Stream', 'sliders streamed live (800 Hz)'],
      ['move', 'Move', 'set a target, then Go'], ['balance', 'Balance', 'the host keeps a ball on the plate']],
    toggles: [['ghost', 'Ghost', 'show the target pose', true], ['slow', 'Slow-mo', 'the simulation at ¼ speed', false]],
    onMode: setMode,
    onToggle: (id, on) => {
      if (id === 'ghost') ghost.show(on);
      if (id === 'slow') { // the session's: every page shows it (frames), once the host has it
        slowSent = { k: on ? 0.25 : 1, t: performance.now() };
        link.sim('timescale', { k: slowSent.k });
      }
    },
  });
  // folds to its title like the camera window, but stays docked, and the view stays put; phone: model first
  fold(document.getElementById('collapse'), 'stewart.left', window.innerWidth >= 640, (on) => {
    shut(document.getElementById('left-hint'), !on);
    shut(document.getElementById('left-body'), !on);
  });
  pose.set(HOME);

  return {
    hello(m) { // every (re)connect: the session may be new, or another page's
      h = m;
      dash.alert(''); // a stopped session's alarm ends with the new one
      script.configure(m.scripts);
      ballTools.configure(m.sim ?? null);
      bar.enable('slow', !!m.sim);
      if (m.sim) bar.set('slow', m.sim.k < 1);
      if ((m.sim?.plateTop ?? null) !== plateTop) { // a new plant, or a real machine (no simulated ball)
        ball?.dispose();
        plateTop = m.sim?.plateTop ?? null;
        ball = plateTop === null ? null : makeBall(app.v, app.rig, plateTop);
      }
      const want = MODES.includes(m.mode) ? m.mode : mode ?? (m.sim ? 'stream' : 'script');
      bar.show(want);
      mode = null; // the host may hold another mode than this page last chose: set it again
      setMode(want, m.mode !== want);
    },
    frame(f) {
      const host = f.host;
      if (pending) {
        if (host.mode === pending.mode || late(pending)) pending = null;
      }
      if (!pending && MODES.includes(host.mode) && host.mode !== mode) { bar.show(host.mode); setMode(host.mode, false); }
      if (f.sim) {
        if (slowSent) {
          if (f.sim.k === slowSent.k || late(slowSent)) slowSent = null;
        }
        if (!slowSent) bar.set('slow', f.sim.k < 1);
        ballTools.frame(f);
      }
      const drawn = f.sim ? f.sim.world : host.pose;
      if (!shown || drawn.some((x, k) => Math.abs(x - shown[k]) > 1e-6)) { app.kin.setPose(drawn); shown = drawn; }
      const mine = slider(mode) && own; // this page's sliders are the target; else the host's
      if (!mine) ghost.setPose(host.target);
      if (ball && f.sim) {
        ball.set(f.sim.ball, f.sim.kind, f.sim.radius);
        ball.estimate(host.est, drawn);
      }
      const goal = mine ? pose.pose() : host.target;
      dash.update({ t: host.t, pose: host.pose, setpoint: host.setpoint, goal, q: host.q, qTarget: host.qTarget,
        qd: host.qd, load: f.sim?.load ?? null, ratio: h.ratio,
        status: status(f, { mode, goal, ...h.balance }), progress: progress(f) });
      move.progress(host.move);
      script.frame(f);
    },
    planned: (p) => move.planned(p),
    error(m, fatal) { // every page hears every error: each card takes only its own
      move.failed(m);
      script.failed(m);
      if (/ball|plate/.test(m)) ballTools.failed(m);
      dash.alert(fatal ? `${m} — a new session starts when the page reconnects` : m, fatal);
      // a restarted machine is at home: this page's sliders still say where to go
      if (!fatal && mode === 'stream' && own && /restarted/.test(m)) link.send({ type: 'stream', pose: pose.pose() });
    },
    down: (m) => { dash.reset('offline'); if (!dash.sticky()) dash.alert(m); },
  };
}

main().catch((e) => {
  loading.textContent = `ERROR: ${e.message}`;
  throw e;
});
