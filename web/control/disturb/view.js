// The world's disturbances on the control page (host/world/disturb.py): the Disturb card (card.js), the dock (guia.js), the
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
import { loadsActing, resultLine } from './model.js';


// send(msg): to the host; desk, feed: the page's; controls: the orbit's (the ✕ chips follow it);
// router: pointer.js, which gives each press to one owner by the tool picked
export function makeDisturb(app, { send, desk, feed, controls, router, gate, onLoads = (..._a) => {} }) {
  const state = { kind: 'hit', lift: false, pct: 100, dir: 0, twist: 1 };
  const paused = () => gate.facts().paused; // the page's gate: paused, or asked to pause or resume (pause.js)
  let caps = null, hostDock = null, ball = null, lastUi = null, isPaused = false, shownDone = null, dock = null; // hostDock: hello.sim.disturb.dock (isPaused: the gate's, from its first change)
  const radius = app.rig.platform.radius, here = () => ball;
  const loads = makeLoads(app.v, app.rig);
  const card = disturbCard(desk, send, { onSet: (p) => set(p), onSay: (t, tone) => hud.result(t, tone), gate });
  const picker = makePicker(app.v, loads, radius, app.parts, here);
  const hud = makeHud(app.v, loads, radius, { parts: app.parts, ball: here, center: app.rig.platform.center });
  const ctx = {
    send, caps: () => caps, windS: () => hostDock?.windS, enabled: () => handsOn(router.tool(), isPaused) && !!caps && hostDock?.windS != null,
    state: () => state, set, failed: (msg) => failed(msg),
    ui: (s) => { lastUi = s; dock?.sync(s, state); },
  };
  const gesture = attachGesture(app.v, loads, hud, picker, router, ctx);
  dock = mountDock({ win: card.win, copy: card.copyLast, router, busy: router.busy, copyable: card.hasLast(),
    hover: (k) => hud.hover(k), state: () => state, set,
    weight: (el, host) => attachWeight(el, picker, radius, hud, { send, enabled: ctx.enabled, host, failed: (msg) => failed(msg) }) });
  // a refused load (a pin's ✕ too): the card and the HUD say it, and no hand is still pushing it
  const failed = (msg) => { card.failed(msg); hud.result(msg, 'bad'); gesture.cancel(); };
  const pins = makePins(app.v, loads, send, controls, (r) => failed(r.message));

  // the state moved: the card shows the preset of the kind and the cap, the dock its marks
  function set(patch) {
    const before = state.kind;
    Object.assign(state, patch);
    if (state.kind !== before || patch.pct !== undefined) card.show(state.kind, state.pct);
    refresh();
  }
  // the pause is a standing state: the dock's note and the card say "Resume to disturb" while it lasts. The line under the view
  // is for a result or a refusal only (a red line here sat over the NOW footer at 1440x900, #241)
  function refresh() { dock?.sync(lastUi, state); }
  // paused: the hands and the kind row are off and the dock says so (the gate's subscription: web/control/main.js lock() after each change)
  gate.on(() => {
    const now = paused();
    if (now === isPaused) return;
    isPaused = now;
    dock.paused(now);
    if (!now) hud.clearSay();
    refresh();
  });

  return {
    status: card.status, // the window's one status line (web/control/window/defineWindow.js): the card's
    hello(m) {
      hud.clearSay(); // a result or refusal from before a reconnect or host restart is stale: the new hello clears it (#241)
      loads.hello(m.sim?.plateTop, m.sim?.disturb?.limits);
      card.configure(m.sim?.disturb ?? null, feed);
      picker.forget();
      caps = m.sim?.disturb?.gesture ?? null;
      hostDock = m.sim?.disturb?.dock ?? null;
      pins.hello(hostDock);
      card.show(state.kind, state.pct);
      refresh();
    },
    frame(f) {
      router.sync(); // the mode or the power moved: the default tool follows
      const d = f.sim?.disturb ?? null;
      onLoads(loadsActing(d)); // a load acts (the host says so, over every event): the bar's End loads is open
      ball = f.sim?.ball ? { pos: f.sim.ball.pos, radius: f.sim.radius } : null;
      if (d?.cap && caps && (caps.stream.ball !== d.cap.stream || caps.hit.ball !== d.cap.hit)) { // another ball: its own caps
        caps = { ...caps, stream: { ...caps.stream, ball: d.cap.stream }, hit: { ...caps.hit, ball: d.cap.hit } };
      }
      loads.frame(f.base.pose, d, ball);
      card.frame(d);
      dock?.copyable(card.hasLast());
      pins.frame(d, ball);
      const done = (d?.events ?? []).filter((e) => e.metrics?.done).pop(); // the newest load that has its response
      if (done && done.id !== shownDone) { // the release's result, from the host: ✓ duration · peak · settled
        shownDone = done.id;
        const { text, tone } = resultLine(done);
        hud.result(text, tone);
      }
    },
    sample(f) {
      const d = f.sim?.disturb, s = f.base.pose, h = f.host;
      if (!d || !s) return {};
      const a = d.applied, dev = Math.hypot(s[0] - h.setpoint[0], s[1] - h.setpoint[1], s[2] - h.setpoint[2]);
      return { dF: Math.max(Math.hypot(...a.force), Math.hypot(...a.now)), dM: Math.hypot(...(a.torque ?? [0, 0, 0])), dDev: dev };
    },
    stopAll: () => card.stopAll(),
    failed,
  };
}
