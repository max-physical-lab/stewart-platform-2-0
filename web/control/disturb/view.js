// The world's disturbances on the control page (host/disturb.py): the
// Disturb card (card.js), the loads drawn in the scene (draw.js), the hand
// gestures on the plate, its rim, the ball and the table (gesture.js; gpick.js,
// gtarget.js), the weight icon (gweight.js), the ✕ of a load that stays (pins.js),
// the slingshot (sling.js: Advanced); all three are owners of the Disturb tool (pointer.js). Fed by the page (no transport here):
// hello(m) on every connect, frame(f) on every frame; sample(f): the fields
// it adds to the charts' feed (dF N, dM N·m: the load applied over the
// frame; dDev mm: the true pose's distance from the host's setpoint).
import { disturbCard } from './card.js';
import { makeLoads } from './draw.js';
import { attachGesture } from './gesture.js';
import { attachWeight } from './gweight.js';
import { makeHud } from './ghud.js';
import { makePicker } from './gpick.js';
import { makePins } from './pins.js';
import { mountDock } from './guia.js';
import { attachSling } from './sling.js';

// send(msg): to the host; desk, feed: the page's; controls: the orbit's (the ✕ chips follow it);
// router: pointer.js, which gives each press to one owner by the tool picked
export function makeDisturb(app, { send, desk, feed, controls, router }) {
  const loads = makeLoads(app.v, app.rig);
  let sling = null, gesture = null, dock = null, caps = null, ball = null; // caps: hello.sim.disturb.gesture {stream, hit}; ball: the frame's {pos, radius}
  const card = disturbCard(desk, send, {
    onAim: (on) => { app.v.renderer.domElement.classList.toggle('aiming', on); if (on) router.use('disturb'); else sling?.cancel(); },
    onLast: (has) => dock?.copyable(has),
  });
  sling = attachSling(app.v, loads, app.rig.platform.radius, card, router);
  const radius = app.rig.platform.radius, here = () => ball;
  const picker = makePicker(app.v, loads, radius, app.parts, here);
  const hud = makeHud(app.v, loads, radius, { parts: app.parts, ball: here, center: app.rig.platform.center });
  const ctx = { send, caps: () => caps, enabled: () => !card.aiming() };
  gesture = attachGesture(app.v, loads, hud, picker, router, ctx);
  dock = mountDock({ win: card.win, copy: card.copyLast, stop: card.stopAll, router, busy: router.busy, copyable: card.hasLast(), hover: (k) => hud.hover(k),
    weight: (el) => attachWeight(el, picker, radius, hud, ctx) });
  ctx.ui = dock.state;
  router.onTool((t) => { if (t === 'move' && card.aiming()) card.setAim(false); }); // the slingshot is Disturb's: not under Move
  const pins = makePins(app.v, loads, send, controls);
  return {
    hello(m) {
      loads.hello(m.sim?.plateTop);
      card.configure(m.sim?.disturb ?? null, feed);
      picker.forget();
      caps = m.sim?.disturb?.gesture ?? null;
    },
    frame(f) {
      router.sync(); // the mode or the power moved: the default tool follows
      const d = f.sim?.disturb ?? null;
      ball = f.sim?.ball ? { pos: f.sim.ball.pos, radius: f.sim.radius } : null;
      if (d?.cap && caps && (caps.stream.ball !== d.cap.stream || caps.hit.ball !== d.cap.hit)) { // another ball: its own caps
        caps = { ...caps, stream: { ...caps.stream, ball: d.cap.stream }, hit: { ...caps.hit, ball: d.cap.hit } };
      }
      loads.frame(f.sim?.world ?? null, d, ball);
      card.frame(d);
      pins.frame(d, ball);
    },
    sample(f) {
      const d = f.sim?.disturb, s = f.sim?.world, h = f.host;
      if (!d || !s) return {};
      const a = d.applied, dev = Math.hypot(s[0] - h.setpoint[0], s[1] - h.setpoint[1], s[2] - h.setpoint[2]);
      return { dF: Math.max(Math.hypot(...a.force), Math.hypot(...a.now)), dM: Math.hypot(...(a.torque ?? [0, 0, 0])), dDev: dev };
    },
    failed: (msg) => { card.failed(msg); gesture?.cancel(); }, // a refused load: no hand still pushing it
  };
}
