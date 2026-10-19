// The world's disturbances on the control page (host/disturb.py): the
// Disturb card (card.js), the loads drawn in the scene (draw.js) and the
// slingshot on the plate (sling.js). Fed by the page (no transport here):
// hello(m) on every connect, frame(f) on every frame; sample(f): the fields
// it adds to the charts' feed (dF N, dM N·m: the load applied over the
// frame; dDev mm: the true pose's distance from the host's setpoint).
import { disturbCard } from './card.js';
import { makeLoads } from './draw.js';
import { attachSling } from './sling.js';

// send(msg): to the host; desk, feed: the page's; controls: the orbit's (paused while pulling)
export function makeDisturb(app, { send, desk, feed, controls }) {
  const loads = makeLoads(app.v, app.rig);
  let sling = null;
  const card = disturbCard(desk, send, { onAim: (on) => { app.v.renderer.domElement.classList.toggle('aiming', on); if (!on) sling?.cancel(); } });
  sling = attachSling(app.v, loads, app.rig.platform.radius, card, controls);
  return {
    hello(m) {
      loads.hello(m.sim?.plateTop);
      card.configure(m.sim?.disturb ?? null, feed);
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
    failed: card.failed,
  };
}
