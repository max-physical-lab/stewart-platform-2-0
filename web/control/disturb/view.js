// The world's disturbances on the control page (host/disturb.py): the Disturb card (card.js), the dock (guia.js), the
// hands on the plate, its rim, the ball and the table (gesture.js; gpick.js, gtarget.js) with their HUD (ghud.js), the
// weight (gweight.js), the ✕ of a load that stays (pins.js), and the loads drawn in the scene (draw.js). The tool's state
// lives here: the kind (Hit | Hold | Sine | Wind), Lift, the cap (a percentage of the host's), the click's direction on the
// ball and the table, and the twist's sign on the rim; the card, the dock and the hands read it and set it through set().
// Fed by the page (no transport here): hello(m) on every connect, frame(f) on every frame; sample(f): the fields it adds
// to the charts' feed (dF N, dM N·m: the load applied over the frame; dDev mm: the true pose's distance from the setpoint).
import { disturbCard } from './card.js';
import { makeLoads } from './draw.js';
import { attachGesture } from './gesture.js';
import { makeHud } from './ghud.js';
import { attachWeight } from './gweight.js';
import { mountDock } from './guia.js';
import { handsOn } from './gmodel.js';
import { makePicker } from './gpick.js';
import { makePins } from './pins.js';
import { mark } from './model.js';

const TIP = { hit: 'Drag: a push while held · Shift on release: hold', hold: 'Drag: a level that stays on release (its ✕ ends it)',
  sine: 'Wiggle: looped at its own frequency', wind: 'Drag, then release: a gust' };
const PAUSED = 'Resume to disturb';

// send(msg): to the host; desk, feed: the page's; controls: the orbit's (the ✕ chips follow it);
// router: pointer.js, which gives each press to one owner by the tool picked
export function makeDisturb(app, { send, desk, feed, controls, router, onLoads = (..._a) => {} }) {
  const state = { kind: 'hit', lift: false, pct: 100, dir: 0, twist: 1 };
  const paused = () => document.body.classList.contains('sim-paused'); // pause.js: the badge is up while paused or resuming
  let caps = null, ball = null, lastUi = null, isPaused = paused(), shownDone = null, dock = null;
  const radius = app.rig.platform.radius, here = () => ball;
  const loads = makeLoads(app.v, app.rig);
  const card = disturbCard(desk, send, { onSet: (p) => set(p), onSay: (t, tone) => hud.result(t, tone) });
  const picker = makePicker(app.v, loads, radius, app.parts, here);
  const hud = makeHud(app.v, loads, radius, { parts: app.parts, ball: here, center: app.rig.platform.center });
  const ctx = {
    send, caps: () => caps, enabled: () => handsOn(router.tool(), isPaused) && !!caps,
    state: () => state, set,
    ui: (s) => { lastUi = s; dock?.sync(s, state); },
  };
  const gesture = attachGesture(app.v, loads, hud, picker, router, ctx);
  dock = mountDock({ win: card.win, copy: card.copyLast, stop: card.stopAll, router, busy: router.busy, copyable: card.hasLast(),
    hover: (k) => hud.hover(k), state: () => state, set,
    weight: (el) => attachWeight(el, picker, radius, hud, { send, enabled: ctx.enabled }) });
  const pins = makePins(app.v, loads, send, controls);

  // the state moved: the card shows the preset of the kind and the cap, the dock its marks, the line its tip
  function set(patch) {
    const before = state.kind;
    Object.assign(state, patch);
    if (state.kind !== before || patch.pct !== undefined) card.show(state.kind, state.pct);
    refresh();
  }
  // the line's tip, and while paused the red "Resume to disturb" (it stays until the pause ends)
  function refresh() {
    dock?.sync(lastUi, state);
    hud.idle(TIP[state.kind]);
    if (isPaused) hud.result(PAUSED, 'bad');
  }
  // paused: the hands and the kind row are off and the dock says so (pause.js puts the class on the body)
  const observer = new MutationObserver(() => {
    const now = paused();
    if (now === isPaused) return;
    isPaused = now;
    dock.paused(now);
    if (!now) hud.clearSay();
    refresh();
  });
  observer.observe(document.body, { attributes: true, attributeFilter: ['class'] });

  return {
    hello(m) {
      loads.hello(m.sim?.plateTop, m.sim?.disturb?.limits);
      card.configure(m.sim?.disturb ?? null, feed);
      picker.forget();
      caps = m.sim?.disturb?.gesture ?? null;
      card.show(state.kind, state.pct);
      refresh();
    },
    frame(f) {
      router.sync(); // the mode or the power moved: the default tool follows
      const d = f.sim?.disturb ?? null;
      onLoads(!!d && (!!d.weight || d.events.some((e) => e.live))); // a load acts: the bar's End loads shows
      ball = f.sim?.ball ? { pos: f.sim.ball.pos, radius: f.sim.radius } : null;
      if (d?.cap && caps && (caps.stream.ball !== d.cap.stream || caps.hit.ball !== d.cap.hit)) { // another ball: its own caps
        caps = { ...caps, stream: { ...caps.stream, ball: d.cap.stream }, hit: { ...caps.hit, ball: d.cap.hit } };
      }
      loads.frame(f.base?.pose ?? null, d, ball);
      card.frame(d);
      dock?.copyable(card.hasLast());
      pins.frame(d, ball);
      const done = (d?.events ?? []).filter((e) => e.metrics?.done).pop(); // the newest load that has its response
      if (done && done.id !== shownDone) { // the release's result, from the host: ✓ duration · peak · settled
        shownDone = done.id;
        const m = done.metrics;
        hud.result(`${mark(m)} ${done.T != null ? `${done.T.toFixed(1)} s` : done.label} · peak ${m.peakMm?.toFixed(2) ?? '–'} mm · ${m.settle != null ? `settled ${m.settle.toFixed(1)} s` : 'not settled'}`,
          m.survived === false ? 'bad' : 'ok');
      }
    },
    sample(f) {
      const d = f.sim?.disturb, s = f.base?.pose, h = f.host;
      if (!d || !s) return {};
      const a = d.applied, dev = Math.hypot(s[0] - h.setpoint[0], s[1] - h.setpoint[1], s[2] - h.setpoint[2]);
      return { dF: Math.max(Math.hypot(...a.force), Math.hypot(...a.now)), dM: Math.hypot(...(a.torque ?? [0, 0, 0])), dDev: dev };
    },
    stopAll: () => card.stopAll(),
    failed: (msg) => { card.failed(msg); hud.result(msg, 'bad'); gesture.cancel(); }, // a refused load: no hand still pushing it
  };
}
