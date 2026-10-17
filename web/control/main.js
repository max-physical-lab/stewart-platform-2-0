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
import { boot } from '../boot.js';
import { makeBar } from './bar.js';
import { cameraCard, centerBetweenDocks } from './camera.js';
import { makeGhost } from './ghost.js';
import { inspectPanel } from './inspect.js';
import { makeLive } from './live.js';
import { movePanel } from './move.js';
import { posePanel } from './pose.js';
import { simPanel } from './simpanel.js';
import { card, el, note } from './ui.js';

const HOME = [0, 0, 0, 0, 0, 0];
const left = document.getElementById('left'), right = document.getElementById('right');
const loading = document.getElementById('loading');

async function main() {
  const readout = el('pre', { class: 'readout' });
  const app = await boot(document.body, readout);
  loading.remove();
  const ghost = makeGhost(app);
  let mode = null;

  // ---- live engine telemetry (Stream / Move) ----
  const liveNote = note(), liveText = el('pre', { class: 'readout' });
  const liveCard = card('Live engine', liveNote.root, liveText);
  const fmt = (a, d = 2) => a.map((x) => x.toFixed(d).padStart(7)).join('');
  function onFrame(f) {
    const err = f.pose.map((x, k) => x - f.setpoint[k]), tgt = pose.pose();
    const toTarget = Math.hypot(...f.pose.slice(0, 3).map((x, k) => x - tgt[k]));
    const tq = Math.max(...f.torqueRange.flatMap(([lo, hi]) => [Math.abs(lo), Math.abs(hi)])) / f.saturation;
    const rpm = Math.max(...f.qd.map(Math.abs)) * f.ratio * 60 / (2 * Math.PI);
    liveNote.set(f.unreachable ? 'setpoint unreachable: holding the last reachable one'
      : `real time ×${f.rt.toFixed(2)}`, f.unreachable ? 'bad' : f.rt < 0.95 ? 'warn' : '');
    liveText.textContent = `t ${f.t.toFixed(2)} s   to target ${toTarget.toFixed(2)} mm\n`
      + `pose     ${fmt(f.pose)}\nlag      ${fmt(err, 3)}\n`
      + `torque ${(100 * tq).toFixed(0)} % of ceiling   motor ${rpm.toFixed(0)} RPM`;
    move.progress(f.move);
  }
  const live = makeLive(app, { onFrame, onPlan: (p) => move.planned(p), onError: (m) => move.failed(m) });

  // ---- cards ----
  const pose = posePanel(app, {
    drive: (p) => ghost.setPose(p),
    onPose: (p) => { inspect.onPose(); if (mode === 'stream') live.stream(p); },
    onSettle: () => inspect.onSettle(),
  });
  const inspect = inspectPanel(app, pose.pose, { onResult: (v) => move.verdict(v) });
  const move = movePanel({ live, getTarget: pose.pose, check: inspect.check });
  const script = simPanel(app, readout, {
    onStart: () => {}, onFrame: (r) => ghost.setPose(r.target),
    onStop: () => { app.kin.setPose(HOME); ghost.setPose(HOME); },
  });
  const [, showCard] = inspect.root;
  left.append(pose.root, move.root, script.root, liveCard, inspect.collide, showCard, cameraCard(app.v));
  const fit = centerBetweenDocks(app.v, left, right);

  const shown = { script: [script.root], stream: [pose.root, liveCard, inspect.collide],
    move: [pose.root, move.root, liveCard, inspect.collide] };
  function setMode(m) {
    if (m === mode) return;
    mode = m;
    for (const c of [pose.root, move.root, script.root, liveCard, inspect.collide]) c.hidden = !shown[m].includes(c);
    if (m === 'script') {
      live.stop();
      app.kin.setPose(HOME);
      ghost.setPose(HOME);
    } else {
      script.stop();
      live.start();
      pose.hint(m === 'stream' ? 'streamed live' : 'then Go');
      ghost.setPose(pose.pose());
      if (m === 'stream') live.stream(pose.pose());
    }
    fit();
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
  document.getElementById('collapse').addEventListener('click', (e) => {
    const collapsed = left.classList.toggle('collapsed');
    e.currentTarget.textContent = collapsed ? '+' : '–';
    fit();
  });
  if (window.innerWidth < 640) document.getElementById('collapse').click(); // phone: model first
  pose.set(HOME);
  bar.select('stream');
}

main().catch((e) => {
  loading.textContent = `ERROR: ${e.message}`;
  throw e;
});
