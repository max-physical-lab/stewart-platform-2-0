// The shadow twin on the control page (docs/unify-plan/05 P2.5, U11 = A): the simulated platform the host runs beside the real one,
// drawn as a second ghost (--stage-simghost: translucent amber) and as the Compare window's numbers. A page builds it only when its
// hello has a shadow (hello.shadow: a sim page has none, and none is built). A frame's shadow block says where it is: hidden.pose
// and q (its six legs' joints, leg-major: 36 numbers). The ghost fades while the shadow runs behind the machine (lag_s past LAG_FADE)
// and goes when the shadow is off, paused or lost. shadowTwin(app, desk, { send, feed }) is the page's one object: hello, frame, sample.
import { makeGhost } from '../ghost.js';
import { compareWindow } from './window.js';

export const LAG_FADE = 0.1; // s the shadow may run behind the machine before its ghost fades
export const OPACITY = 0.22, FADED = 0.08; // the ghost's opacity at rest, and while it lags
const GONE = new Set(['off', 'paused', 'lost']); // states that draw no ghost

// 36 flat numbers, leg-major, as six legs of six joints (the ghost's joints)
export const byLeg = (q) => Array.from({ length: 6 }, (_, i) => q.slice(6 * i, 6 * i + 6));

/** @param {object} app the page's app (its v, rig, parts: makeGhost) @param {object} desk
 *  @param {{ send: Function, feed: object, build?: Function, win?: Function }} o
 *  build/win: injected for the tests (the page passes the real makeGhost and compareWindow) */
export function shadowTwin(app, desk, { send, feed, build = makeGhost, win = compareWindow }) {
  let ghost = null;
  const cmp = win(desk, { send, feed });
  return {
    /** the hello: the ghost exists only where the host has a shadow; the window shows then */
    hello(h) {
      const on = h?.shadow != null;
      if (on && !ghost) ghost = build(app, { token: '--stage-simghost', opacity: OPACITY, name: 'simghost', order: 3 });
      if (ghost) ghost.visible(on);
      cmp.configure(on);
    },
    /** a frame: the ghost where the shadow is, faded while it lags, gone when it is not running */
    frame(f) {
      const s = f?.shadow;
      if (ghost) {
        const draw = !!s && !GONE.has(s.state) && s.hidden?.pose && s.q?.length === 36;
        ghost.visible(!!draw);
        if (draw) { ghost.alpha(s.lag_s > LAG_FADE ? FADED : OPACITY); ghost.place(s.hidden.pose, byLeg(s.q)); }
      }
      cmp.frame(f);
    },
    /** the feed's fields of a frame: the shadow's rms and the command lag's (degrees; null where unknown) */
    sample: (f) => cmp.sample(f),
  };
}
