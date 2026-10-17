// User page entry (control.html): the same twin as the agent page, operated by
// hand. Its own tab, its own scene: what the user does here never touches the
// agent's page (index.html, window.twin).
//
// The solid machine is the simulated platform (motor → platform); the
// translucent ghost is the target pose. Three ways to set the target:
//   Script  a scenario (sim/scenarios.js) computed in a worker, played back
//   Stream  the sliders stream the target live; the host shapes it to 800 Hz F5
//   Move    the sliders place the target; Go runs a minimum-jerk move to it
// Stream and Move share the live engine (sim/live.js), which keeps running.
// A floating window (eyecam.js) shows the camera under the cover, live.
import { boot } from '../boot.js';
import { makeBar } from './bar.js';
import { cameraCard, centerBetweenDocks } from './camera.js';
import { makeDash } from './dash.js';
import { eyeCam } from './eyecam.js';
import { makeGhost } from './ghost.js';
import { inspectPanel } from './inspect.js';
import { makeLive } from './live.js';
import { movePanel } from './move.js';
import { attachPick } from './pick.js';
import { posePanel } from './pose.js';
import { SCENARIOS } from '../sim/scenarios.js';
import { simPanel } from './simpanel.js';
import { fold, shut } from './ui.js';

const HOME = [0, 0, 0, 0, 0, 0];
const left = document.getElementById('left'), right = document.getElementById('right');
const bottom = document.getElementById('bottom');
const loading = document.getElementById('loading');

async function main() {
  const app = await boot(document.body, null, { coalesce: true }); // playback readout: the panels
  loading.remove();
  const ghost = makeGhost(app);
  let mode = null;

  const dash = makeDash(right, bottom);

  // ---- live engine telemetry (Stream / Move) -> panels ----
  const SETTLED = 0.05; // mm and deg: closer than this counts as there (the servo's P droop is ~0.02 mm)
  function liveStatus(f, goal) {
    const rt = `real time ×${f.rt.toFixed(2)}${f.behind ? ' (this machine is behind)' : ''}`;
    if (f.unreachable) return { text: 'holding', tone: 'alarm', detail: rt,
      say: 'a leg cannot reach the commanded pose: the host keeps sending the last reachable one' };
    if (f.move) return { text: `moving ${(100 * f.move.progress).toFixed(0)} %`, detail: rt, tone: 'hot',
      say: 'minimum-jerk move: zero speed and acceleration at both ends, timed by the busiest drive' };
    const near = Math.hypot(...[0, 1, 2].map((k) => f.pose[k] - goal[k])) < SETTLED
      && Math.max(...[3, 4, 5].map((k) => Math.abs(f.pose[k] - goal[k]))) < SETTLED;
    if (near) return { text: 'at target', detail: rt, tone: 'fine',
      say: `within ${SETTLED} mm / ${SETTLED}° of the target, held against gravity` };
    if (mode === 'move') return { text: 'waiting for Go', detail: rt, tone: 'cool',
      say: 'the ghost shows the target; Go plans the smoothest move at the set speed' };
    return { text: 'tracking', detail: rt, tone: 'cool',
      say: 'the host shapes the slider target into an 800 Hz F5 stream the drives can follow' };
  }
  function onFrame(f) {
    const goal = pose.pose();
    dash.update({ ...f, goal, status: liveStatus(f, goal),
      progress: f.move && { f: f.move.progress, label: `${(f.move.progress * f.move.T).toFixed(2)}/${f.move.T.toFixed(2)} s` } });
    move.progress(f.move);
  }
  function onError(m, fatal = false) {
    move.failed(m);
    dash.alert(fatal ? `${m} — switch mode to restart` : m);
    // a restarted engine aims at the target again; a stopped one waits for a mode change
    if (mode === 'stream' && !fatal) live.stream(pose.pose());
  }
  const live = makeLive(app, { onFrame, onPlan: (p) => move.planned(p), onError });

  // ---- cards ----
  const pose = posePanel(app, {
    drive: (p) => ghost.setPose(p),
    onPose: (p) => { inspect.onPose(); if (mode === 'stream') live.stream(p); },
    onSettle: () => inspect.onSettle(),
  });
  const camera = cameraCard(app.v);
  let pick = null; // attached below: it needs the Show card
  const inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v), focus: camera.focus,
    onShow: () => pick?.sync() });
  const move = movePanel({ live, getTarget: pose.pose, check: inspect.check });
  const script = simPanel(app, {
    onStart: () => dash.reset('computing…'),
    onFrame: (r, res, name, looping) => {
      ghost.setPose(r.target);
      const t0 = res.log[0].t, T = res.log[res.log.length - 1].t - t0, done = !looping && r.t === res.log[res.log.length - 1].t;
      dash.update({ ...r, t: r.t - t0, setpoint: r.target, goal: r.target, ratio: res.ratio,
        status: { text: done ? 'done' : 'playing', say: `${name}: ${SCENARIOS[name].label}`, tone: done ? 'fine' : 'cool',
          detail: `simulated in ${(res.computeMs / 1e3).toFixed(1)} s (worker)` },
        progress: { f: (r.t - t0) / T, label: `${(r.t - t0).toFixed(2)}/${T.toFixed(2)} s` } });
    },
    onStop: () => { app.kin.setPose(HOME); ghost.setPose(HOME); dash.reset(); },
  });
  const [, showCard] = inspect.root;
  pick = attachPick(app, { show: inspect.show, shown: inspect.shown });
  left.querySelector('#left-body > .stack').append(pose.root, move.root, script.root, inspect.collide, showCard, camera.root);
  centerBetweenDocks(app.v, left, right, bottom);
  eyeCam(app); // floats over everything: placed after the docks

  const shown = { script: [script.root], stream: [pose.root, inspect.collide],
    move: [pose.root, move.root, inspect.collide] };
  function setMode(m) {
    if (m === mode) return;
    mode = m;
    for (const c of [pose.root, move.root, script.root, inspect.collide]) c.hidden = !shown[m].includes(c);
    if (m === 'script') { live.stop(); inspect.clear(); } // no target to check: the heat map goes
    else script.stop(); // its onStop resets the panels: before ours
    dash.reset(m === 'script' ? 'pick a scenario, Run' : 'starting…');
    move.cancel();
    if (m === 'script') {
      app.kin.setPose(HOME);
      ghost.setPose(HOME);
    } else {
      live.start(); // may report an error (no servo model): after the reset, so it stays
      pose.hint(m === 'stream' ? 'streamed live' : 'then Go');
      ghost.setPose(pose.pose());
      if (m === 'stream') live.stream(pose.pose());
    }
  }

  const bar = makeBar(document.getElementById('bar'), {
    modes: [['script', 'Script', 'a scripted scenario'], ['stream', 'Stream', 'sliders streamed live (800 Hz F5)'],
      ['move', 'Move', 'set a target, then Go']],
    toggles: [['ghost', 'Ghost', 'show the target pose', true], ['slow', 'Slow-mo', 'live engine at ¼ speed', false]],
    onMode: setMode,
    onToggle: (id, on) => {
      if (id === 'ghost') ghost.show(on);
      if (id === 'slow') live.timescale(on ? 0.25 : 1);
    },
  });
  // folds to its title like the camera window, but stays docked, and the view stays put; phone: model first
  fold(document.getElementById('collapse'), 'stewart.left', window.innerWidth >= 640, (on) => {
    shut(document.getElementById('left-hint'), !on);
    shut(document.getElementById('left-body'), !on);
  });
  pose.set(HOME);
  bar.select(app.sim ? 'stream' : 'script'); // without the servo model only Script explains what is missing
}

main().catch((e) => {
  loading.textContent = `ERROR: ${e.message}`;
  throw e;
});
