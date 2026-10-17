// What the page makes of the live session's frames in Catch mode (pure: no
// DOM, no three): the ball on the plate, and how a catch is going. The host
// does not judge a catch (the real one would not either); the page does, for
// its words only, with the host's thresholds (hello.sim: balance/scenarios.py
// SETTLE_MM, LANDED_MM, DWELL).
//
// frame.sim: {t, world: [x, y, z mm, roll, pitch, yaw deg] the plate's true
// pose, ball: {pos world mm, quat} | null, radius mm}.

const DEG = Math.PI / 180;

// The plate's rotation R = Rz(yaw)·Ry(pitch)·Rx(roll) (row-major 3×3).
export function plateRotation([, , , roll, pitch, yaw]) {
  const [cr, sr, cp, sp, cy, sy] = [roll, roll, pitch, pitch, yaw, yaw].map((a, i) => (i % 2 ? Math.sin : Math.cos)(a * DEG));
  return [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr,
    sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr,
    -sp, cp * sr, cp * cr];
}

// The ball in the plate frame: pos [x, y] mm on the plate, gap mm from the
// plate's top to the ball's bottom. world: ball center (mm); pose: the
// plate's [mm, deg] about `center` (rig.platform.center); plateTop: mm from
// the plate frame's origin to its top; r: the ball's radius.
export function onPlate(world, pose, center, plateTop, r) {
  const R = plateRotation(pose);
  const d = [0, 1, 2].map((k) => world[k] - center[k] - pose[k]);
  const l = [0, 1, 2].map((j) => R[j] * d[0] + R[3 + j] * d[1] + R[6 + j] * d[2]); // Rᵀ·d
  return { pos: [l[0], l[1]], gap: l[2] - plateTop - r };
}

// A throw followed frame by frame. feed(t, ball | null) with ball {pos, gap}
// (onPlate) -> its state: {phase: 'ready' | 'falling' | 'bouncing' |
// 'catching' | 'settling' | 'caught' | 'lost', t (s since the throw), r mm
// from the target (where the balancer keeps the ball: plate frame mm),
// landedAt, settledAt (s since the throw, the start of the stay that counts),
// speed (mm/s on the plate, from the last two frames)}.
// - landed: the gap within landed_mm, or its first rise near the plate (a
//   bounce can fall between frames); a rise higher up is the plate tilting
//   away under a falling ball;
// - caught: on the plate and within settle_mm since settledAt, for dwell s;
// - lost: the ball gone (the host parks a fallen ball) or off the plate's edge.
// The frames between thrown() and the drop reaching the host still show the
// ball before it (or none): a throw starts at the first frame with the ball
// up in the air (a drop starts ≥ 10 mm high).
export function makeTracker({ settle_mm, landed_mm, dwell, plate_radius, target = [0, 0] }) {
  const NEAR = 5; // mm: a rise of the gap below this is a bounce
  let t0 = null, landedAt = null, settledAt = null, last = null, phase = 'ready', placed = false;
  const clear = (p) => { t0 = landedAt = settledAt = last = null; phase = p; placed = false; };
  return {
    // a new throw from the next frame on
    thrown() { clear('falling'); },
    reset() { clear('ready'); },
    feed(t, ball) {
      if (phase === 'ready') return { phase };
      if (!ball) {
        if (placed && phase !== 'lost') phase = 'lost'; // it was on, now it is gone
        return { phase, t: t0 === null ? 0 : t - t0 };
      }
      if (!placed && ball.gap <= NEAR) return { phase, t: 0 }; // the ball before the drop
      placed = true;
      t0 ??= t;
      const s = t - t0, r = Math.hypot(ball.pos[0] - target[0], ball.pos[1] - target[1]);
      const speed = last && t > last.t ? Math.hypot(ball.pos[0] - last.pos[0], ball.pos[1] - last.pos[1]) / (t - last.t) : 0;
      if (phase === 'lost' || Math.hypot(...ball.pos) > plate_radius) phase = 'lost';
      else {
        if (landedAt === null && (ball.gap <= landed_mm || (last && last.gap < NEAR && ball.gap > last.gap))) landedAt = s;
        const on = ball.gap <= landed_mm, close = r <= settle_mm;
        settledAt = on && close ? settledAt ?? s : null;
        if (landedAt === null) phase = 'falling';
        else if (settledAt !== null && s - settledAt >= dwell) phase = 'caught';
        else if (!on) phase = 'bouncing';
        else phase = close ? 'settling' : 'catching';
      }
      last = { t, pos: ball.pos, gap: ball.gap };
      return { phase, t: s, r, landedAt, settledAt, speed, gap: ball.gap };
    },
  };
}
