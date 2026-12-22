// The world's hands on the control page (host/world/disturb.py): the Disturb card (card.js), the dock (guia.js), the hands on the plate
// and the ball (gesture.js; gpick.js, gtarget.js) with their HUD (ghud.js), and the loads drawn in the scene (draw.js). The tool's state
// lives here: the action (Drag | Rotate | Hit) and the cap (a percentage of the host's); the card, the dock and the hands read it and set
// it through set(). Fed by the page (no transport here): hello(m) on every connect, frame(f) on every frame; sample(f): the fields it
// adds to the charts' feed (dF N, dM N·m: the load applied over the frame; dDev mm: the true pose's distance from the setpoint).
import { disturbCard } from './card.js';
import { makeLoads } from './draw.js';
import { attachGesture } from './gesture.js';
import { makeHud } from './ghud.js';
import { mountDock } from './guia.js';
import { handsOn } from './gmodel.js';
import { makePicker } from './gpick.js';
import { resultLine } from './model.js';

// send(msg): to the host; desk, feed: the page's; router: pointer.js, which gives each press to one owner by the tool picked
export function makeDisturb(app, { send, desk, feed, router, gate }) {
  const state = { action: 'drag', pct: 100 };
  const paused = () => gate.facts().paused; // the page's gate: paused, or asked to pause or resume (pause.js)
  let caps = null, ball = null, lastUi = null, isPaused = false, shownDone = null, dock = null; // caps: hello.sim.disturb.gesture (isPaused: the gate's, from its first change)
  const radius = app.rig.platform.radius, here = () => ball;
  const loads = makeLoads(app.v, app.rig);
  const card = disturbCard(desk, { onSet: (p) => set(p) });
  const picker = makePicker(app.v, loads, radius, here);
  const hud = makeHud(app.v, loads, radius, { ball: here });
  const ctx = {
    send, caps: () => caps, enabled: () => handsOn(router.tool(), isPaused) && !!caps,
    state: () => state, set, failed: (msg) => failed(msg),
    ui: (s) => {
      lastUi = s;
      dock?.sync(s, state);
    },
  };
  const gesture = attachGesture(loads, hud, picker, router, ctx);
  dock = mountDock({ win: card.win, router, state: () => state, set });
  // a refused load: the card and the HUD say it, and no hand is still pushing it
  const failed = (msg) => {
    card.failed(msg);
    hud.result(msg, 'bad');
    gesture.cancel();
  };

  // the state moved: the card follows the cap, the dock its marks
  function set(patch) {
    Object.assign(state, patch);
    if (patch.pct !== undefined)
      card.cap(state.pct);
    refresh();
  }
  // the pause is a standing state: the dock's note says "Resume to disturb" while it lasts. The line under the view is for a result
  // or a refusal only (a red line here sat over the window below at 1440x900, #241)
  function refresh() {
    dock?.sync(lastUi, state);
  }
  // paused: the hands and the action row are off and the dock says so (the gate's subscription: web/control/main.js lock() after each change)
  gate.on(() => {
    const now = paused();
    if (now === isPaused)
      return;
    isPaused = now;
    dock.paused(now);
    if (!now)
      hud.clearSay();
    refresh();
  });

  return {
    status: card.status, // the window's one status line (web/control/window/defineWindow.js): the card's
    hello(m) {
      hud.clearSay(); // a result or refusal from before a reconnect or host restart is stale: the new hello clears it (#241)
      loads.hello(m.sim?.plateTop);
      card.configure(m.sim?.disturb ?? null, feed);
      caps = m.sim?.disturb?.gesture ?? null;
      refresh();
    },
    frame(f) {
      router.sync(); // the mode or the power moved: the default tool follows
      const d = f.sim?.disturb ?? null;
      ball = f.sim?.ball ? { pos: f.sim.ball.pos, radius: f.sim.radius } : null;
      if (d?.cap && caps && (caps.stream.ball !== d.cap.stream || caps.hit.ball !== d.cap.hit)) { // another ball: its own caps
        caps = { ...caps, stream: { ...caps.stream, ball: d.cap.stream }, hit: { ...caps.hit, ball: d.cap.hit } };
      }
      if (caps)
        loads.frame(f.base.pose, d, ball, caps);
      card.frame(d);
      const done = (d?.events ?? []).filter((e) => e.metrics?.done).pop(); // the newest load that has its response
      if (done && done.id !== shownDone) { // the release's result, from the host: ✓ what it was · peak · settled
        shownDone = done.id;
        const { text, tone } = resultLine(done);
        hud.result(text, tone);
      }
    },
    sample(f) {
      const d = f.sim?.disturb, s = f.base.pose, h = f.host;
      if (!d || !s)
        return {};
      const a = d.applied, dev = Math.hypot(s[0] - h.setpoint[0], s[1] - h.setpoint[1], s[2] - h.setpoint[2]);
      return { dF: Math.max(Math.hypot(...a.force), Math.hypot(...a.now)), dM: Math.hypot(...(a.torque ?? [0, 0, 0])), dDev: dev };
    },
    failed,
  };
}
