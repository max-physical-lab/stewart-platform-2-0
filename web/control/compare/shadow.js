// The shadow twin on the control page: the simulated platform the host runs beside the real one,
// drawn as a second ghost (--stage-simghost: translucent amber) and as the Compare window's numbers. A page builds it only when its
// hello has a shadow (hello.shadow: a sim page has none, and none is built). A frame's shadow block says where it is: hidden.pose
// and q (its six legs' joints, leg-major: 36 numbers). The ghost fades while the shadow runs behind the machine (lag_s past LAG_FADE)
// and goes when the shadow is off, paused or lost (the Both twin: below). shadowTwin(app, desk, { send, feed }) is the page's one object: hello, frame, sample.
// The Both view (?view=both, user 11-30) passes `twin` (web/control/compare/twin.js): the shadow is then a solid machine beside the real one, never
// faded, and a hello whose shadow is off turns it on (the `shadow` verb, free): the view is the two machines side by side.
import { policy } from '../policy.js';
import { JOINTS_PER_LEG, LEGS } from '../common.js';
import { makeGhost } from '../ghost.js';
import { compareWindow } from './window.js';
import { cmd } from '../proto/cmd.js';
import { openGate } from '../gate/gate.js';

export const LAG_FADE = policy.shadow.lagFadeS; // s the shadow may run behind the machine before its ghost fades
export const OPACITY = 0.22, FADED = 0.08; // the ghost's opacity at rest, and while it lags
const GONE = new Set(['off', 'paused', 'lost']); // states that draw no ghost

// 36 flat numbers, leg-major, as six legs of six joints (the ghost's joints)
export const byLeg = (q) => Array.from({ length: LEGS.length }, (_, i) => q.slice(JOINTS_PER_LEG * i, JOINTS_PER_LEG * (i + 1)));

/** @param {object} app the page's app (its v, rig, parts: makeGhost) @param {object} desk
 *  @param {{ send: Function, feed: object, build?: Function, win?: Function, twin?: {ghost: object} | null, gate?: object }} o
 *  build/win: injected for the tests (the page passes the real makeGhost and compareWindow); twin: the Both view's machine */
export function shadowTwin(app, desk, { send, feed, build = makeGhost, win = compareWindow, twin = null, gate = openGate() }) {
  let ghost = twin?.ghost ?? null, placed = false;
  const cmp = win(desk, { send, feed, gate });
  return {
    /** the hello: the ghost exists only where the host has a shadow; the window shows then */
    hello(h) {
      const on = h?.shadow != null;
      if (on && !ghost) ghost = build(app, { token: '--stage-simghost', opacity: OPACITY, name: 'simghost', order: 3 });
      if (ghost) ghost.visible(on && !twin); // the twin shows from the shadow's first block
      cmp.configure(on);
      if (twin && on && !h.shadow.on && !gate.why('shadow.on')) cmd.run(send, 'shadow', 'on', {}, (r) => cmp.refused(r.message)); // (a held one waits: the window's toggle says why)
    },
    /** a frame: the ghost where the shadow is, faded while it lags, gone when it is not running */
    frame(f) {
      const s = f?.shadow;
      if (ghost) {
        const has = !!s && !!s.hidden?.pose && s.q?.length === 36;
        if (twin) { // a machine, not a comparison: drawn wherever the shadow is (its state 'off' is the verdict's: the real one is off),
          // and where it last was while paused or lost (no q then)
          if (has) { ghost.place(s.hidden.pose, byLeg(s.q)); placed = true; }
          ghost.visible(placed && !!s);
        } else {
          const draw = has && !GONE.has(s.state);
          ghost.visible(draw);
          if (draw) { ghost.alpha(s.lag_s > LAG_FADE ? FADED : OPACITY); ghost.place(s.hidden.pose, byLeg(s.q)); }
        }
      }
      cmp.frame(f);
    },
    /** the feed's fields of a frame: the shadow's rms and the command lag's (degrees; null where unknown) */
    sample: (f) => cmp.sample(f),
    status: cmp.status, // the window's one status line (web/control/window/defineWindow.js): the Compare window's
    /** a refused shadow command: the Compare window says it (its own line) */
    refused: (msg) => cmp.refused(msg),
  };
}
