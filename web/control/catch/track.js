// What the page makes of the live session's frames in Balance mode (pure: no
// DOM, no three): the ball on the plate, and how a catch is going. The host
// does not judge a catch (the real one would not either); the page does, for
// its words only, with the host's thresholds (hello.judge: plant/drop.py judge_table,
// evals/scenarios.py). Without them the tracker judges nothing: the phase stays
// ready and the speed is still read.
//
// frame: {t, base: {pose: [x, y, z mm, roll, pitch, yaw deg] the plate's true
// pose}, sim: {ball: {pos world mm, quat} | null, radius mm}}.

import { rotationOf } from 'hwc/shared/kin/math.js';

// The ball in the plate frame: pos [x, y] mm on the plate, gap mm from the
// plate's top to the ball's bottom. world: ball center (mm); pose: the
// plate's [mm, deg] about `center` (rig.platform.center); plateTop: mm from
// the plate frame's origin to its top; r: the ball's radius.
export function onPlate(world, pose, center, plateTop, r) {
  const R = rotationOf(pose);
  const d = [0, 1, 2].map((k) => world[k] - center[k] - pose[k]);
  const l = [0, 1, 2].map((j) => R[j] * d[0] + R[3 + j] * d[1] + R[6 + j] * d[2]); // Rᵀ·d
  return { pos: [l[0], l[1]], gap: l[2] - plateTop - r };
}

// A throw's release height the way the host gives it (host/world/pitch.py verified: the
// ball's bottom above the plate's top, in the plate frame, as the plate stands now),
// from the pose of the last frame; null before any frame has shown the plate.
export function dropHeight(p, pose, center, plateTop, r) {
  return pose ? Math.max(0, onPlate(p, pose, center, plateTop, r).gap) : null;
}

const ARM = 5; // mm: a drop starts ≥ 10 mm up; the ball before it rests or hops lower
const WAIT = 1; // s of frames without the dropped ball: the drop never came (link down, refused)
const BOUNCE = 15; // mm: a fall turning to a rise below this is a bounce (≥ one frame of fall at impact)

// Fed every frame, feed(t, ball {pos, gap} (onPlate) | null) -> {phase:
// 'ready' | 'falling' | 'bouncing' | 'catching' | 'settling' | 'caught' |
// 'lost', speed (mm/s on the plate, from the last two frames with the ball),
// and while a drop is followed: t (s since its first frame), r mm from the
// target (where the balancer keeps the ball: plate frame mm), gap, landedAt,
// settledAt (s since the first frame, the start of the stay that counts)}.
// - thrown(): a drop sent; it is followed from the first frame showing the
//   ball up in the air (or back after none): frames before that still show
//   the ball before it. None within WAIT s: ready again;
// - landed: the gap within landed_mm, or a fall turning to a rise below
//   BOUNCE (the bounce fell between frames); a rise higher up is the plate
//   tilting away under a falling ball;
// - caught: on the plate and within settle_mm since settledAt, for dwell s;
//   the follow ends (ready) when the ball leaves that spot;
// - lost: the ball gone (the host parks a fallen ball) or off the plate's
//   edge once landed or below its top (beyond the edge in the air: a throw
//   from the side still coming in); a ball back after none is ready again.
// The judge from a hello (hello.judge, every machine): {settle_mm, landed_mm, dwell}, or null when any is missing.
export function judgeOf(m) {
  const { settle, landed_mm, dwell } = m?.judge ?? {};
  return [settle, landed_mm, dwell].every(Number.isFinite) ? { settle_mm: settle, landed_mm, dwell } : null;
}

export function makeTracker({ settle_mm, landed_mm, dwell, plate_radius, target = [0, 0] }) {
  const judging = [settle_mm, landed_mm, dwell].every(Number.isFinite); // none of them in hello: no catch is judged
  let phase = 'ready', t0 = null, sent = null, landedAt = null, settledAt = null;
  let last = null, g1 = null, g2 = null; // the last frame {t, ball}; its gap and the one before (null: no ball)
  const clear = (p) => { phase = p; t0 = sent = landedAt = settledAt = null; };

  function follow(t, ball) {
    const s = t - t0, r = Math.hypot(ball.pos[0] - target[0], ball.pos[1] - target[1]);
    const turned = g1 !== null && g2 !== null && g1 < g2 && ball.gap > g1 && g1 < BOUNCE;
    if (landedAt === null && (ball.gap <= landed_mm || turned)) landedAt = s;
    const on = ball.gap <= landed_mm, close = r <= settle_mm;
    settledAt = on && close ? settledAt ?? s : null;
    if (Math.hypot(...ball.pos) > plate_radius && (landedAt !== null || ball.gap < 0)) phase = 'lost'; // in the air beyond the edge: a throw coming in
    else if (phase === 'caught' && settledAt === null) clear('ready');
    else if (landedAt === null) phase = 'falling';
    else if (settledAt !== null && s - settledAt >= dwell) phase = 'caught';
    else if (!on) phase = 'bouncing';
    else phase = close ? 'settling' : 'catching';
    return phase === 'ready' || phase === 'lost' ? {} : { t: s, r, gap: ball.gap, landedAt, settledAt };
  }

  function step(t, ball) {
    if (phase === 'falling' && t0 === null) { // the drop not seen yet
      sent ??= t;
      if (ball && (ball.gap > ARM || (last && !last.ball))) { t0 = t; return follow(t, ball); }
      if (t - sent > WAIT) clear('ready');
      return /** @type {string} */ (phase) === 'ready' ? {} : { t: 0 }; // clear() may have set it
    }
    if (phase === 'lost' || phase === 'ready') {
      if (phase === 'lost' && ball && last && !last.ball) clear('ready');
      return {};
    }
    if (!ball) { if (phase === 'caught') clear('ready'); else phase = 'lost'; return {}; } // taken away once caught: over
    return follow(t, ball);
  }

  return {
    thrown() { clear('falling'); },
    reset() { clear('ready'); last = g1 = g2 = null; },
    feed(t, ball) {
      const speed = ball && last?.ball && t > last.t
        ? Math.hypot(ball.pos[0] - last.ball.pos[0], ball.pos[1] - last.ball.pos[1]) / (t - last.t) : 0;
      const out = judging ? step(t, ball) : {};
      g2 = g1;
      g1 = ball ? ball.gap : null;
      last = { t, ball };
      return { phase, speed, ...out };
    },
  };
}
