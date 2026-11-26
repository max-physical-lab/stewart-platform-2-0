// Replay page entry (replay.html): recorded runs of the simulated machine (host/record.py, hwc.run/1, served at /runs/)
// played back on the twin. hwc's replay page (hwc/replay/page.js: the run list, the transport, the orbit camera, the
// player, drawing q and base with the tree FK: no IK in the page) plus what is this machine's: the solid machine is the
// simulated platform (its true pose), the translucent ghost the host's setpoint, the ball the simulated ball, the blue
// ring the host's estimate of it; the camera window shows what the camera under the cover saw. The run's own arrays are
// run.extra (setpoint, setpoint_joints, ball_pos, ball_quat, truth, est), what is not per frame run.meta (host/record.py).
// ?run=<name> opens that run. A failure stays on the page: the .sys status line, which is not the startup overlay.
import { startReplay } from 'hwc/replay/page.js';
import { boot } from '../shared/boot.js';
import { makeBall } from '../shared/ball.js';
import { eyeCam } from './eyecam.js';
import { makeGhost } from '../control/ghost.js';
import { num } from '../control/readout.js';
import * as ui from '../control/ui.js';
import { viewCube } from '../control/viewcube.js';
import { runPlot } from './plot.js';

// the band a settled ball stays in: balance/scenarios.py's SETTLE_MM, the default for a run without its own settle_mm
const SETTLE_MM = 5;
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

let ghost, ball = null, wall = null, plot;
const word = ui.el('div', { class: 'big' }, '−'), say = ui.el('div', { class: 'say' }, '');
const now = ui.el('div', { class: 'muted keep2' }, ''), facts = ui.el('div', { class: 'muted' }, '');
let showEst, showGhost;

startReplay({
  boot, ui, themeKey: 'stewart-control-theme', // the key the control page (bar.js) and earlier visits wrote
  rerecord: 'uv run python -m host.record', interp: { ball_quat: 'quat' },

  setup(ctx) {
    ghost = makeGhost(ctx);
    plot = runPlot({ settleMm: SETTLE_MM, onSeek: (s) => { ctx.player.pause(); ctx.player.seek(s); } });
    document.getElementById('right').append(ui.el('section', { class: 'panel' }, ui.el('h2', {}, 'What happened',
      ui.el('small', {}, ui.el('span', { class: 'cool' }, '— ball '), ui.el('span', { class: 'hot' }, '— host’s estimate'))),
    word, say, now, plot.root, facts));
  },

  controls(ctx) {
    showGhost = ui.checkbox('setpoint ghost', true, (on) => ghost.visible(on));
    showEst = ui.checkbox('host’s estimate', true, (on) => { ball?.showEstimate(on); ctx.v.render(); });
    return [showGhost.root, showEst.root];
  },

  ready(ctx) {
    viewCube(ctx.v, ctx.orbit);
    eyeCam(ctx);
  },

  onLoad(run, ctx) {
    if (run.meta.kind === 'script') { // a script of the served machine (host/realrecord.py): no ball, no camera, no plot
      ball?.dispose();
      ball = wall = null;
      put(say, run.label);
      put(facts, `${run.meta.script} ${JSON.stringify(run.meta.params)} · ended: ${run.meta.ended}`);
      return `${run.t.length} samples`;
    }
    const { metrics: m, plate_top: plateTop, frames } = run.meta;
    ball?.dispose();
    ball = makeBall(ctx.v, ctx.rig, plateTop);
    ball.showEstimate(showEst.get());
    put(say, run.label);
    wall = showWall(ctx.v, ctx.rig, run.meta.wall, wall); // a wall rally's face (rally/record.py), else none
    put(facts, m.hits !== undefined ? `${m.hits} hits · ended: ${m.end} · peak tilt ${m.peak_tilt.toFixed(1)}°`
      : `settled ${m.settle === null ? 'never' : `after ${m.settle.toFixed(2)} s`} · farthest ${m.max_r.toFixed(0)} mm`
      + ` · peak tilt ${m.peak_tilt.toFixed(1)}° · hop ${m.hop.toFixed(2)} mm${m.lost ? ' · LOST' : ''}`);
    plot.load({ t: run.t, truth: run.extra.truth, est: run.extra.est, frames, target: run.meta.target, settle_mm: run.meta.settle_mm });
    return `${frames.length} camera frames read`;
  },

  onFrame(s, run) {
    const { setpoint, setpoint_joints: setpointJoints, ball_pos: pos, ball_quat: quat, truth, est } = s.extra;
    if (run.meta.kind === 'script') {
      ghost.place(setpoint, setpointJoints);
      put(word, s.ended ? 'done' : 'running');
      put(now, `t ${num(s.t, 3, 6)} s · tilt ${num(Math.hypot(setpoint[3], setpoint[4]), 1, 4)}° · heave ${num(setpoint[2], 1, 5)} mm`);
      return;
    }
    const { metrics: m, target, ball: kind } = run.meta;
    ghost.place(setpoint, setpointJoints);
    ball.set({ pos, quat }, kind.kind, kind.radius);
    ball.estimate(est[0] === null ? null : { pos: est }, s.base.pose);
    plot.at(s.t);
    const r = Math.hypot(truth[0] - target[0], truth[1] - target[1]);
    const tilt = Math.hypot(setpoint[3], setpoint[4]);
    put(word, s.ended ? 'done' : run.meta.wall ? 'rallying' : m.settle !== null && s.t >= m.settle ? 'settled' : 'balancing');
    const off = est[0] === null ? null : Math.hypot(est[0] - truth[0], est[1] - truth[1]);
    put(now, `t ${num(s.t, 3, 6)} s · ball ${num(r, 1, 5)} mm from target · estimate off by ${num(off, 2, 5)} mm`
      + ` · tilt ${num(tilt, 1, 4)}°`);
  },
}).catch((e) => {
  const sys = document.getElementById('sys-status');
  document.getElementById('loading')?.remove();
  if (sys) { sys.textContent = `ERROR: ${e.message}`; sys.hidden = false; }
  console.error(e);
});

// The rally's wall (run.meta.wall: distance m from the plate's center, azimuth deg, aim height m): a translucent face
// 1.2 m wide, from the plate's level to 0.5 m over the aim, and the aim's mark. Replaces `old` (or removes it: none).
function showWall(v, rig, w, old) {
  const { THREE, scene } = v;
  if (old) { scene.remove(old); old.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); }
  if (!w) { v.render(); return null; }
  const c = rig.platform.center, a = (w.azimuth * Math.PI) / 180, d = w.distance * 1000, h = (w.height + 0.5) * 1000;
  const g = new THREE.Group();
  const face = new THREE.Mesh(new THREE.PlaneGeometry(1200, h),
    new THREE.MeshStandardMaterial({ color: '#9aa4ae', transparent: true, opacity: 0.35, side: THREE.DoubleSide }));
  face.position.set(0, 0, h / 2);
  face.rotation.set(Math.PI / 2, 0, 0); // the plane's normal along the group's y: toward the machine
  const mark = new THREE.Mesh(new THREE.RingGeometry(25, 32, 40), new THREE.MeshBasicMaterial({ color: '#e64a3a', side: THREE.DoubleSide }));
  mark.position.set(0, -1, w.height * 1000 + 100);
  mark.rotation.set(Math.PI / 2, 0, 0);
  g.add(face, mark);
  g.position.set(c[0] + d * Math.cos(a), c[1] + d * Math.sin(a), c[2]);
  g.rotation.set(0, 0, a - Math.PI / 2); // the group's y toward the wall's azimuth: its face across it
  scene.add(g);
  v.render();
  return g;
}
