// The level a hand makes now, from the press and the cursor (gesture.js's drag reads it): a rotate's sweep, or a drag's length over the
// plate's radius on the screen, along its direction. Pure: the press's sweep and theta are the only state it advances; the cap and the
// picker come in as arguments.
import { levelOf, twistOf } from './gtarget.js';

const TAU = 2 * Math.PI;

export function handLevel(p, e, { picker, cap }) {
  if (p.T.kind === 'torque') {
    const q = picker.plateXY(e);
    if (!q)
      return null;
    const th = Math.atan2(q.xy[1], q.xy[0]);
    p.sweep += (th - p.theta) - TAU * Math.round((th - p.theta) / TAU);
    p.theta = th;
    return twistOf(p.sweep, cap);
  }
  const Q = picker.flat(e, p.hit.P.z), dx = Q ? Q.x - p.hit.P.x : 0, dy = Q ? Q.y - p.hit.P.y : 0, h = Math.hypot(dx, dy);
  return levelOf(h > 1e-9 ? [dx / h, dy / h] : null, Math.hypot(e.clientX - p.x, e.clientY - p.y), p.R, cap);
}
