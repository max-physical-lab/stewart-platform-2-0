// The world's disturbances on the control page (host/disturb.py): the
// Disturb card (card.js), the loads drawn in the scene (draw.js), the hand
// gestures on the plate, its rim, the ball and the table (gesture.js; gpick.js,
// gtarget.js), the weight icon (gweight.js), the ✕ of a load that stays (pins.js),
// the slingshot (sling.js: Advanced). Fed by the page (no transport here):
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
import { mountA } from './guia.js';
import { mountB } from './guib.js';
import { mountC } from './guic.js';
import { attachSling } from './sling.js';

// send(msg): to the host; desk, feed: the page's; controls: the orbit's (paused while pulling);
// yields(): the plate is being moved by hand (Stream, Move: drag.js owns the press), the gestures stand aside
export function makeDisturb(app, { send, desk, feed, controls, yields = () => false }) {
  const loads = makeLoads(app.v, app.rig);
  let sling = null, gesture = null, caps = null, ball = null; // caps: hello.sim.disturb.gesture {stream, hit}; ball: the frame's {pos, radius}
  const card = disturbCard(desk, send, {
    onAim: (on) => { app.v.renderer.domElement.classList.toggle('aiming', on); if (!on) sling?.cancel(); },
    onHands: (on) => { if (!on) { gesture?.cancel(); gesture?.unhover() ; } },
  });
  sling = attachSling(app.v, loads, app.rig.platform.radius, card, controls);
  const radius = app.rig.platform.radius, here = () => ball;
  const picker = makePicker(app.v, loads, radius, app.parts, here);
  const hud = makeHud(app.v, loads, radius, { parts: app.parts, ball: here, center: app.rig.platform.center });
  const ctx = { send, caps: () => caps, enabled: () => card.hands() && !card.aiming() && !yields() };
  // ?ui=a|b|c: the three prototype UIs for the Disturb card (docs/process): a dock of animated icons, in-scene gauges, a grid of tiles
  const variant = new URLSearchParams(location.search).get('ui');
  const mount = { a: mountA, b: mountB, c: mountC }[variant ?? ''];
  const weight = (el) => attachWeight(el, picker, radius, hud, ctx);
  const proto = mount?.({ win: card.win, stage: app.v.renderer.domElement.parentElement, copy: card.copyLast, stop: card.stopAll, weight,
    hover: (k) => hud.hover(k) });
  if (proto) { ctx.ui = proto.state; ctx.tip = false; card.onSaid(proto.said); } else { weight(card.weightIcon); ctx.live = card.liveSay; }
  gesture = attachGesture(app.v, loads, hud, picker, controls, ctx);
  const pins = makePins(app.v, loads, send, controls);
  return {
    hello(m) {
      loads.hello(m.sim?.plateTop);
      card.configure(m.sim?.disturb ?? null, feed);
      picker.forget();
      caps = m.sim?.disturb?.gesture ?? null;
    },
    frame(f) {
      const d = f.sim?.disturb ?? null;
      ball = f.sim?.ball ? { pos: f.sim.ball.pos, radius: f.sim.radius } : null;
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
