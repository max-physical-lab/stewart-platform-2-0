// The world's disturbances on the control page (host/disturb.py): the
// Disturb card (card.js), the loads drawn in the scene (draw.js), the hand
// gestures on the plate (gesture.js: click to hit, drag to push) and the
// slingshot (sling.js: Advanced). Fed by the page (no transport here):
// hello(m) on every connect, frame(f) on every frame; sample(f): the fields
// it adds to the charts' feed (dF N, dM N·m: the load applied over the
// frame; dDev mm: the true pose's distance from the host's setpoint).
import { disturbCard } from './card.js';
import { makeLoads } from './draw.js';
import { attachGesture } from './gesture.js';
import { makeHud } from './ghud.js';
import { attachSling } from './sling.js';

// send(msg): to the host; desk, feed: the page's; controls: the orbit's (paused while pulling);
// yields(): the plate is being moved by hand (Stream, Move: drag.js owns the press), the gestures stand aside
export function makeDisturb(app, { send, desk, feed, controls, yields = () => false }) {
  const loads = makeLoads(app.v, app.rig);
  let sling = null, gesture = null, caps = null; // caps: hello.sim.disturb.gesture, as {push, hit}
  const card = disturbCard(desk, send, {
    onAim: (on) => { app.v.renderer.domElement.classList.toggle('aiming', on); if (!on) sling?.cancel(); },
    onHands: (on) => { if (!on) { gesture?.cancel(); gesture?.unhover(); } },
  });
  sling = attachSling(app.v, loads, app.rig.platform.radius, card, controls);
  const hud = makeHud(app.v, loads, app.rig.platform.radius);
  gesture = attachGesture(app.v, loads, hud, app.rig.platform.radius, controls, {
    send, caps: () => caps,
    enabled: () => card.hands() && !card.aiming() && !yields(),
  });
  return {
    hello(m) {
      loads.hello(m.sim?.plateTop);
      card.configure(m.sim?.disturb ?? null, feed);
      const g = m.sim?.disturb?.gesture;
      caps = g ? { push: g.stream.force, hit: g.hit.force } : null;
    },
    frame(f) {
      const d = f.sim?.disturb ?? null;
      loads.frame(f.sim?.world ?? null, d);
      card.frame(d);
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
