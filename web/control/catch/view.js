// The pitcher and Balance mode's catch: the pitcher card (every mode:
// throws), the host's predicted arc of the throw being aimed and of the one
// in flight (every mode), and in Balance the ball's last second of path,
// the Ball panel and the words of a throw followed from release to caught
// or lost (the host's detection over the camera is the Camera panel's:
// web/control/panels/camera.js).
// Fed by the page's link (no transport here): hello(m) on every connect,
// frame(f) on every frame, preview(t) (this page's) and thrown(t) (every
// page's) with the host's throw. The ball itself and the host's estimate
// ring are web/shared/ball.js's (the page draws them in every mode).
import { makeAim } from './aim.js';
import { makeBallDash } from './balldash.js';
import { pitcherCard } from './pitcher.js';
import { catchStatus } from './status.js';
import { dropHeight, judgeOf, makeTracker, onPlate } from './track.js';
import { makeTrail } from './trail.js';
import { plateToWorld } from '../../shared/kin/plate.js';

const FLYING = new Set(['falling', 'bouncing', 'catching', 'settling']);

function balanceConfig(m) {
  const b = m.balance ?? {};
  return {
    world: m.sim ?? null,
    tiltMax: b.tiltMax ?? null,
    plateTop: b.plateTop ?? m.sim?.plateTop ?? 0,
    radius: b.radius ?? 20,
    target: b.target ?? [0, 0],
  };
}

function estWorldPos(THREE, center, pose, plateTop, fallbackR, est) {
  if (!est || !pose)
    return null;
  const r = est.radius ?? fallbackR;
  const wp = plateToWorld(THREE, center, pose, [est.pos[0], est.pos[1], plateTop + r]);
  return [wp.x, wp.y, wp.z];
}

// sim(action, extra): the link's simulated-world action; desk: the page's
// windows (the Pitcher goes on it; Ball is embedded in Pose control -> Balance); feed: the charts'.
export function makeCatch(app, { sim, desk, feed }) {
  const center = app.rig.platform.center;
  const aim = makeAim(app), trail = makeTrail(app.v), panel = makeBallDash(feed, app.rig.platform.radius);
  let on = false, world = null, judge = null, tiltMax = null, tracker = null, seen = null; // judge: what counts as caught (hello), or none
  let preview = null, flight = null, dropH = null, radius = null, kind = null, simT = 0, pose = null, state = { phase: 'ready' };
  let realPlateTop = 0, realRadius = 20;
  const flightEnd = (t) => t.t + (t.landing?.onPlate ? t.landing.t + 1 : t.arc.at(-1)[0]); // sim s it is drawn until

  const sketch = () => {
    if (!radius || !world)
      aim.hide();
    else if (flight)
      aim.show(flight, radius, true);
    else if (preview)
      aim.show(preview, radius);
    else aim.hide();
  };
  function reset() {
    tracker?.reset();
    state = { phase: 'ready' };
    flight = null;
    trail.clear();
    panel.reset();
    sketch();
  }
  function realFrame(f, h) {
    seen = null;
    if (!on)
      return;
    const est = h?.est?.ok && h.est.pos ? h.est : null;
    trail.push(f.t, estWorldPos(app.v.THREE, center, pose, realPlateTop, realRadius, est));
    panel.update(null, h, tiltMax, { hasSim: false });
  }
  const card = pitcherCard(desk, sim, app.rig.platform.radius, { onPreview: (t) => {
    preview = t;
    sketch();
  } });

  return {
    card,
    panel, // embedded inside Pose control -> Balance (#1225)
    ball: () => seen, // the last frame's ball on the plate {pos, gap, speed, air} | null
    // hello: {sim: {balls, kind, plateTop, drop?, throw?} | absent, judge: {settle, landed_mm, dwell} (every machine), balance: {target, tiltMax?, plateTop?, radius?}}
    hello(m) {
      const cfg = balanceConfig(m);
      world = cfg.world;
      tiltMax = cfg.tiltMax;
      realPlateTop = cfg.plateTop;
      realRadius = cfg.radius;
      // what counts as caught, as evals/scenarios.py judges a run: the host's thresholds (hello.judge); any missing and no catch is judged
      // (the status says so; the tracker still reads the ball's speed)
      judge = judgeOf(m);
      tracker = makeTracker({ ...judge, plate_radius: app.rig.platform.radius, target: cfg.target });
      card.configure(world);
      reset();
      if (world?.throw && (simT === 0 || simT <= flightEnd(world.throw)))
        flight = world.throw; // one in flight as this page joins
      sketch();
    },
    // Balance mode shown or left
    show(o) {
      on = o;
      panel.show(o);
      trail.show(o);
      if (!o)
        trail.clear();
      sketch();
    },
    frame(f) {
      card.frame(f);
      const s = f.sim, h = f.host;
      pose = f.base.pose; // the plate as it stands: a throw's height is from it (thrown)
      if (!s || !world) {
        realFrame(f, h);
        return;
      }
      if (s.kind !== kind || f.t < simT) {
        kind = s.kind;
        radius = s.radius;
        reset();
      } // a new plant: no drop to follow
      simT = f.t;
      if (flight && f.t > flightEnd(flight)) {
        flight = null;
        sketch();
      } // landed and settled, or gone: the aim again
      const ball = s.ball && onPlate(s.ball.pos, f.base.pose, center, world.plateTop, s.radius);
      const was = state.phase;
      state = tracker.feed(f.t, ball);
      seen = ball && { ...ball, speed: state.speed, air: judge ? ball.gap > judge.landed_mm : null }; // air: null, not judged
      if (FLYING.has(was) !== FLYING.has(state.phase))
        sketch();
      if (!on)
        return;
      trail.push(f.t, s.ball?.pos ?? null);
      panel.update(seen, h, tiltMax, { hasSim: true });
    },
    // the panel's words while a drop is followed, else the page's own (base)
    status(base) {
      if (!on || base.tone === 'alarm')
        return base; // the host holding wins
      // on a real machine (no simulated world), defer to the host's live Balance status rather than saying "no ball source" (#1225)
      if (!world)
        return base;
      if (!judge)
        return { text: 'not judged', tone: 'cool', say: 'hello gives no catch thresholds', detail: base.detail };
      const c = catchStatus(state, { settle_mm: judge.settle_mm, height: dropH });
      return c ? { ...c, detail: base.detail } : base;
    },
    preview: (t) => card.preview(t), // the host's answer to this page's aim
    // a throw let go (any page's): drawn until it is down; followed (Balance's words) if it comes down on the plate
    thrown(t) {
      if (t.kind !== kind && kind !== null)
        return; // another plant's
      flight = t;
      dropH = radius == null ? null : dropHeight(t.p, pose, center, world?.plateTop ?? 0, radius); // not from the plate at pose 0: Balance runs about home (space.scene.home_pose)
      if (t.landing?.onPlate && judge) {
        tracker.thrown();
        state = { phase: 'falling' };
      }
      trail.clear();
      sketch();
    },
    // a refusal the registry routes here (web/control/window/registry.js: the sim actions no other window owns; never a pause or a rate)
    failed: (msg, action) => card.failed(msg, action),
  };
}
