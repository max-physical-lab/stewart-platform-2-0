// The pitcher and Balance mode's catch: the pitcher card (every mode: aimed
// drops), and in Balance its aim sketched in the scene, the ball's last
// second of path, the Ball panel, the host's detection over the camera
// window, and the words of a drop followed from release to caught or lost.
// Fed by the page's link (no transport here): hello(m) on every connect,
// frame(f) on every frame. The ball itself and the host's estimate ring are
// web/ball.js's (the page draws them in every mode).
import { makeAim } from './aim.js';
import { makeBallDash } from './balldash.js';
import { pitcherCard } from './pitcher.js';
import { catchStatus } from './status.js';
import { makeTracker, onPlate } from './track.js';
import { makeTrail } from './trail.js';

// What counts as caught, as balance/scenarios.py judges a run (SETTLE_MM,
// LANDED_MM, DWELL); a host that says (hello.sim) is taken at its word.
const JUDGE = { settle_mm: 5, landed_mm: 0.5, dwell: 0.5 };
const FLYING = new Set(['falling', 'bouncing', 'catching', 'settling']);

// sim(action, extra): the link's simulated-world action; right: the right
// dock (the Ball panel goes on top, above Machine). The camera window (eyecam.js,
// placed after the docks) comes later: useEye.
export function makeCatch(app, { sim, right }) {
  const center = app.rig.platform.center;
  const aim = makeAim(app), trail = makeTrail(app.v), panel = makeBallDash(right);
  let on = false, eye = null, world = null, judge = JUDGE, tiltMax = null, tracker = null;
  let shot = null, dropH = null, radius = null, kind = null, simT = 0, state = { phase: 'ready' };

  const sketch = () => {
    if (on && shot && radius && world && !FLYING.has(state.phase)) aim.show(shot, radius, center[2] + world.plateTop);
    else aim.hide();
  };
  function reset() { tracker?.reset(); state = { phase: 'ready' }; trail.clear(); panel.reset(); sketch(); }
  const card = pitcherCard(sim, {
    onAim: (d) => { shot = d; sketch(); },
    onDrop: (d) => { dropH = d.height ?? null; tracker?.thrown(); state = { phase: 'falling' }; trail.clear(); sketch(); },
  });

  return {
    card,
    useEye: (e) => { eye = e; },
    // hello: {sim: {balls, kind, plateTop, drop?, landed_mm?, dwell?} | absent, balance: {target, settle?, tiltMax?}}
    hello(m) {
      world = m.sim ?? null;
      tiltMax = m.balance?.tiltMax ?? null;
      judge = Object.fromEntries(Object.entries(JUDGE).map(([k, x]) => [k, world?.[k] ?? x]));
      judge.settle_mm = m.balance?.settle ?? judge.settle_mm;
      tracker = makeTracker({ ...judge, plate_radius: app.rig.platform.radius, target: m.balance?.target ?? [0, 0] });
      card.configure(world);
      reset();
    },
    // Balance mode shown or left
    show(o) {
      on = o;
      panel.show(o);
      trail.show(o);
      if (!o) { eye?.mark(undefined); trail.clear(); }
      sketch();
    },
    frame(f) {
      card.frame(f);
      const s = f.sim, h = f.host;
      if (!s || !world) return;
      if (s.kind !== kind || s.t < simT) { kind = s.kind; radius = s.radius; reset(); } // a new plant: no drop to follow
      simT = s.t;
      const ball = s.ball && onPlate(s.ball.pos, s.world, center, world.plateTop, s.radius);
      const was = state.phase;
      state = tracker.feed(s.t, ball);
      if (FLYING.has(was) !== FLYING.has(state.phase)) sketch();
      if (!on) return;
      trail.push(s.t, s.ball?.pos ?? null);
      panel.update(s.t, ball && { ...ball, speed: state.speed }, h, h.tiltMax ?? tiltMax); // the ball's now (a kind change)
      eye?.mark(h.cam ? h.cam.px ?? null : undefined); // no mark: a host that does not say, or no frame yet
    },
    // the panel's words while a drop is followed, else the page's own (base)
    status(base) {
      if (!on || base.tone === 'alarm') return base; // the host holding wins
      const c = catchStatus(state, { settle_mm: judge.settle_mm, height: dropH });
      return c ? { ...c, detail: base.detail } : base;
    },
    failed: card.failed,
  };
}
