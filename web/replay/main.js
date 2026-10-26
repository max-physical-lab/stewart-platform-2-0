// Replay page entry (replay.html): recorded runs of the simulated machine
// (host/record.py, served at /runs/) played back on the twin. The solid
// machine is the simulated platform (its true pose), the translucent ghost
// the host's setpoint, the ball the simulated ball, the blue ring the host's
// estimate of it; the camera window shows what the camera under the cover
// saw. The machine and the ghost are drawn from the joints the run recorded
// (host/record.py: no IK in the page).
// ?run=<name> opens that run. A failure stays on the page: the .sys status
// line, which is not the startup overlay (that goes at the first failure).
import { boot } from '../shared/boot.js';
import { makeBall } from '../shared/ball.js';
import { getTheme, initTheme, setTheme, setThemeKey } from 'hwc/shared/theme.js';
import { centerBetweenDocks, orbit } from '../control/camera.js';
import { eyeCam } from './eyecam.js';
import { makeGhost } from '../control/ghost.js';
import { num } from '../control/readout.js';
import { button, buttons, card, checkbox, el, note, select, slider } from '../control/ui.js';
import { viewCube } from '../control/viewcube.js';
import { makePlayer } from './player.js';
import { runPlot } from './plot.js';

const SPEEDS = [0.1, 0.25, 0.5, 1];
// the band a settled ball stays in: balance/scenarios.py's SETTLE_MM, the default for a run without its own settle_mm
const SETTLE_MM = 5;
const left = document.getElementById('left'), right = document.getElementById('right');
const loading = document.getElementById('loading'), sys = document.getElementById('sys-status');
const themeBtn = document.getElementById('theme');

// the look: the stored choice before the page is drawn; the Dark button shows the look in effect
// (.btn.primary, look/components.css: the accent fill that marks it pressed)
const paintTheme = () => {
  const dark = getTheme() === 'dark';
  themeBtn.classList.toggle('primary', dark);
  themeBtn.setAttribute('aria-pressed', String(dark));
};
themeBtn.addEventListener('click', () => { setTheme(getTheme() === 'dark' ? 'light' : 'dark'); paintTheme(); });
setThemeKey('stewart-control-theme'); // the key the control page (bar.js) and earlier visits wrote
initTheme(paintTheme); // paints now (the stored choice) and after each change

async function json(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

// a failure, where it stays (the .sys status, persistent)
function fail(text) {
  loading.remove();
  sys.textContent = text;
  sys.hidden = false;
}
const clearFail = () => { sys.textContent = ''; sys.hidden = true; };
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

// which runs carry joints: the index lists name and label only, so each run file is read once (a Map name -> boolean;
// a run that did not read is absent, and stays enabled)
async function jointsOf(list) {
  const has = new Map();
  await Promise.all(list.map(async (r) => {
    try { has.set(r.name, !!(await json(`./runs/${encodeURIComponent(r.name)}.json`)).joints); } catch { /* not read */ }
  }));
  return has;
}

async function main() {
  const app = await boot(document.body, null, { coalesce: true });
  let runs = [], listed = true;
  try { runs = await json('./runs/index.json'); } catch (e) { listed = false; fail(`run list: ${e.message}`); }
  loading.remove();
  const ghost = makeGhost(app);
  let ball = null, wall = null, run = /** @type {any} */ (null), latest = 0; // latest: the newest pick (an answer to an older one is dropped)

  // ---- readout (dark panel) ----
  const word = el('div', { class: 'big' }, '−'), say = el('div', { class: 'say' }, '');
  const now = el('div', { class: 'muted keep2' }, ''), facts = el('div', { class: 'muted' }, '');
  const plot = runPlot({ settleMm: SETTLE_MM, onSeek: (s) => { player.pause(); player.seek(s); } });
  right.append(el('section', { class: 'panel' }, el('h2', {}, 'What happened',
    el('small', {}, el('span', { class: 'cool' }, '— ball '), el('span', { class: 'hot' }, '— host’s estimate'))),
  word, say, now, plot.root, facts));

  // ---- transport ----
  // the play label follows the player: on play and pause, and on each frame it reports (its end too)
  function sync() { put(play, player.playing() ? 'Pause' : 'Play'); }
  const play = button('Play', () => { if (player.playing()) player.pause(); else player.play(); sync(); }, true);
  const restart = button('Restart', () => { player.seek(0); player.play(); sync(); });
  const time = slider({ label: 't', unit: 's', min: 0, max: 1, step: 0.005, value: 0,
    onInput: (s) => { player.pause(); player.seek(s); } });
  const player = makePlayer((s) => {
    app.kin.place(s.pose, s.joints); // the run's joints: no IK here
    ghost.place(s.setpoint, s.setpointJoints);
    ball.set(s.ball, run.ball.kind, run.ball.radius);
    ball.estimate(s.est, s.pose);
    plot.at(s.t);
    time.set(+s.t.toFixed(3));
    const r = Math.hypot(s.truth[0] - run.target[0], s.truth[1] - run.target[1]);
    const tilt = Math.hypot(s.setpoint[3], s.setpoint[4]);
    const settle = run.metrics.settle;
    put(word, s.ended ? 'done' : run.wall ? 'rallying' : settle !== null && s.t >= settle ? 'settled' : 'balancing');
    const off = s.est ? Math.hypot(s.est.pos[0] - s.truth[0], s.est.pos[1] - s.truth[1]) : null;
    put(now, `t ${num(s.t, 3, 6)} s · ball ${num(r, 1, 5)} mm from target · estimate off by ${num(off, 2, 5)} mm`
      + ` · tilt ${num(tilt, 1, 4)}°`);
    sync();
  });

  // ---- controls (light card) ----
  const status = note();
  const joints = await jointsOf(runs);
  // the run the page opens: the one asked for, else the first with joints; the runs without joints stay listed, disabled
  const want = new URLSearchParams(location.search).get('run');
  const firstJointed = runs.find((r) => joints.get(r.name)) ?? runs.find((r) => !joints.has(r.name));
  const start = runs.some((r) => r.name === want) ? want : (firstJointed?.name ?? '');
  const pick = select('run', runs.map((r) => [r.name, r.label]), start, (name) => open(name));
  for (const o of pick.root.querySelectorAll('option')) {
    if (joints.get(o.value) === false) { o.disabled = true; o.title = 'no joint data'; }
  }
  const speed = select('speed', SPEEDS.map((k) => [k, `${k}×`]), '0.25', (k) => player.speed(+k));
  const showGhost = checkbox('setpoint ghost', true, (on) => ghost.visible(on));
  const showEst = checkbox('host’s estimate', true, (on) => { ball?.showEstimate(on); app.v.render(); });
  left.querySelector('.stack').append(card('Recorded run', pick.root,
    buttons(play, restart), time.root, speed.root, showGhost.root, showEst.root, status.root));
  centerBetweenDocks(app.v, left, right, document.getElementById('bottom'));
  viewCube(app.v, orbit(app.v));
  eyeCam(app);

  async function open(name) {
    if (!name) return;
    const mine = ++latest;
    player.pause();
    sync();
    status.set('loading…');
    let next;
    try {
      next = await json(`./runs/${encodeURIComponent(name)}.json`);
    } catch (e) {
      if (mine !== latest) return; // a later pick has the say
      fail(`${name}: ${e.message}`);
      status.set(`${name} did not load`, 'bad');
      pick.set(run ? run.name : ''); // the run still shown, or none
      return;
    }
    if (mine !== latest) return;
    if (!next.joints) { // drawn from its joints only (no IK here)
      status.set('This run has no joint data and cannot be replayed.', 'bad');
      pick.set(run ? run.name : ''); // the run still shown, or none
      return;
    }
    clearFail();
    run = next;
    ball?.dispose();
    ball = makeBall(app.v, app.rig, run.plate_top);
    ball.showEstimate(showEst.get());
    const m = run.metrics;
    put(say, run.label);
    wall = showWall(app.v, app.rig, run.wall, wall); // a wall rally's face (rally/record.py), else none
    put(facts, m.hits !== undefined ? `${m.hits} hits · ended: ${m.end} · peak tilt ${m.peak_tilt.toFixed(1)}°`
      : `settled ${m.settle === null ? 'never' : `after ${m.settle.toFixed(2)} s`} · farthest ${m.max_r.toFixed(0)} mm`
      + ` · peak tilt ${m.peak_tilt.toFixed(1)}° · hop ${m.hop.toFixed(2)} mm${m.lost ? ' · LOST' : ''}`);
    time.span(0, run.t[run.t.length - 1]);
    plot.load(run);
    player.load(run);
    player.speed(+speed.get());
    status.set(`${run.t.length} samples · ${run.frames.length} camera frames read`);
    history.replaceState(null, '', `?run=${encodeURIComponent(name)}`);
  }

  if (!runs.length) {
    status.set(listed ? 'No recorded runs yet.' : 'The run list did not load (see above).', 'bad');
    return;
  }
  if (!start) { status.set('No recorded run has joint data.', 'bad'); return; }
  await open(start);
  pick.set(run ? run.name : ''); // none: refused (no joints), the status says why
}

// The rally's wall (run.wall: distance m from the plate's center, azimuth deg, aim height m): a translucent face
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

main().catch((e) => {
  fail(`ERROR: ${e.message}`);
  console.error(e);
});
