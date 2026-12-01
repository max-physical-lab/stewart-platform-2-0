// Replay page entry (replay.html): recorded runs (host/tapes/tape_export.py, host/served/realrecord.py, evals/record.py; hwc.run/1, served at /runs/)
// played back: hwc's replay page (hwc/replay/page.js: the run list, the transport, the orbit camera, the player, drawing q and base
// with the tree FK: no IK in the page) plus what each run's kind (web/replay/kinds.js: meta.kind) draws. ?run=<name> opens that run;
// ?vs=<name> compares it with another (web/replay/compare.js). A failure stays on the page: the .sys status line.
import { startReplay } from 'hwc/replay/page.js';
import { runProblem } from 'hwc/replay/run.js';
import { boot } from '../shared/boot.js';
import { makeBall } from '../shared/ball.js';
import { eyeCam } from './eyecam.js';
import { makeGhost } from '../control/ghost.js';
import * as ui from '../control/ui.js';
import { viewCube } from '../control/viewcube.js';
import { runPlot } from './plot.js';
import { loadRun, frameRun } from './kinds.js';
import { vsName, sampleAt, compareWords, loadVs } from './compare.js';

// How to record a refused file again (hwc's runProblem takes one sentence per page, not per run): a served recording is re-exported from its
// tape (host/tapes/tape_export.py); evals/record.py makes only the simulated trials.
const RERECORD = 'uv run python -m host.tapes.tape_export <tape> (a served recording), or uv run python -m evals.record <ball>/<scenario> (a simulated trial)';

// the band a settled ball stays in: evals/scenarios.py's SETTLE_MM, the default for a run without its own settle_mm
const SETTLE_MM = 5;
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const fetchJson = (url) => fetch(url).then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); });

// the page's parts, the kinds' ones and the compare's: built here, filled in as the page is set up
const P = {
  word: ui.el('div', { class: 'big' }, '−'), say: ui.el('div', { class: 'say' }, ''),
  now: ui.el('div', { class: 'muted keep2' }, ''), facts: ui.el('div', { class: 'muted' }, ''),
  state: {}, ghost: null, plot: null, showEst: null, right: null, makeBall,
};
const vs = vsName(globalThis.location?.search ?? '');
const vsCache = new Map(); // name -> {run} | {problem}, read once per page

function compareLoad(ctx, run) {
  if (!vs) return;
  const note = (text) => put(P.facts, `${P.facts.textContent} · ${text}`);
  const use = (res) => {
    P.state.vs = res.problem ? null : res.run;
    if (res.problem) note(`vs ${res.problem}`);
    else { P.vsGhost.visible(true); note(compareWords(vs, run, res.run)); }
  };
  if (vsCache.has(vs)) use(vsCache.get(vs));
  else loadVs(vs, { fetchJson, robot: ctx.robot, runProblem, rerecord: RERECORD }).then((res) => { vsCache.set(vs, res); use(res); });
}

startReplay({
  boot, ui, themeKey: 'stewart-control-theme', // the key the control page (viewmenu.js) and earlier visits wrote
  rerecord: RERECORD, interp: { ball_quat: 'quat' },

  setup(ctx) {
    P.ghost = makeGhost(ctx);
    if (vs) { P.vsGhost = makeGhost(ctx, { token: '--stage-compare', name: 'compare-ghost', order: 3 }); P.vsGhost.visible(false); }
    P.plot = runPlot({ settleMm: SETTLE_MM, onSeek: (s) => { ctx.player.pause(); ctx.player.seek(s); } });
    P.right = document.getElementById('right');
    P.right.append(ui.el('section', { class: 'panel' }, ui.el('h2', {}, 'What happened',
      ui.el('small', {}, ui.el('span', { class: 'cool' }, '— ball '), ui.el('span', { class: 'hot' }, '— host’s estimate'))),
    P.word, P.say, P.now, P.plot.root, P.facts));
  },

  controls(ctx) {
    const showGhost = ui.checkbox('setpoint ghost', true, (on) => P.ghost.visible(on));
    P.showEst = ui.checkbox('host’s estimate', true, (on) => { P.state.ball?.showEstimate(on); ctx.v.render(); });
    return [showGhost.root, P.showEst.root];
  },

  ready(ctx) {
    viewCube(ctx.v, ctx.orbit);
    eyeCam(ctx);
  },

  onLoad(run, ctx) {
    const out = loadRun(run, ctx, P);
    compareLoad(ctx, run);
    return out;
  },

  onFrame(s, run) {
    frameRun(s, run, P);
    const b = P.state.vs; // the comparison's B, at its own time
    if (b && P.vsGhost) {
      P.vsGhost.visible(true);
      P.vsGhost.place(sampleAt(s.t, b.t, b.extra.setpoint), sampleAt(s.t, b.t, b.extra.setpoint_joints));
    }
  },
}).catch((e) => {
  const sys = document.getElementById('sys-status');
  document.getElementById('loading')?.remove();
  if (sys) { sys.textContent = `ERROR: ${e.message}`; sys.hidden = false; }
  console.error(e);
});
