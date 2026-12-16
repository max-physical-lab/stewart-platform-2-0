// The pitcher's throw as the card holds it, and the command it sends (pure:
// no DOM). The host solves and checks it (host/world/pitch.py: release, launch
// with drag, physical bounds); nothing here flies a ball.
//
// shot: {aim: [x, y] plate mm (where it should land), height mm (the ball's
// bottom above the plate top there), distance mm (horizontal, to the hand),
// azimuth deg (from the aim toward the hand), by: 'rest' | 'speed' |
// 'elevation' | 'time' | 'apex' (what sets the launch; rest: dropped from
// rest, straight down), value (m/s, deg, s, or mm above the plate top; or
// 'terminal' for by speed), arc 'low' | 'high', spin rev/s (backspin > 0,
// topspin < 0: about the horizontal axis across its way)}.

import { RAD_PER_DEG } from '../../shared/units.js';

export const BY = ['rest', 'speed', 'elevation', 'time', 'apex'];

// The sim action's fields for a shot (host/world/pitch.py's aimed form).
export function command(s) {
  const out = { aim: s.aim, height: s.height, azimuth: s.azimuth, distance: s.by === 'rest' ? 0 : s.distance };
  if (s.by === 'speed')
    out.speed = s.value === 'terminal' ? 'terminal' : s.value * 1000;
  else if (s.by === 'elevation')
    out.elevation = s.value;
  else if (s.by === 'time')
    out.time = s.value;
  else if (s.by === 'apex')
    out.apex = s.value;
  if (s.by === 'speed')
    out.arc = s.arc;
  if (s.spin) {
    const w = 2 * Math.PI * s.spin, a = s.azimuth * RAD_PER_DEG; // its way in: from the hand toward the aim, h = −(cos a, sin a)
    out.spin = [-Math.sin(a) * w, Math.cos(a) * w, 0]; // h × z: backspin lifts
  }
  return out;
}

const shot = (o) => ({ aim: [0, 0], height: 1000, distance: 0, azimuth: 0, by: 'rest', value: 0, arc: 'low', spin: 0, ...o });
// Presets: what a person or a launcher would do (azimuth: the current one's, kept by the card). drop20 is the height slider's top
// (hello.sim.launch.height); launch null (before hello) gives the labels only.
export function presets(launch) {
  return {
    drop01: ['drop 0.1 m', shot({ height: 100 })],
    drop1: ['drop 1 m', shot({ height: 1000 })],
    drop5: ['drop 5 m', shot({ height: 5000 })],
    drop20: ['drop 20 m', shot({ height: launch?.height.hi ?? null })],
    terminal: ['terminal speed', shot({ height: 2000, by: 'speed', value: 'terminal' })],
    lob: ['lob', shot({ height: 1000, distance: 3000, by: 'apex', value: 3000 })],
    flat: ['flat throw', shot({ height: 300, distance: 4000, by: 'speed', value: 9, arc: 'low' })],
    smash: ['smash', shot({ height: 2500, distance: 1500, by: 'elevation', value: -40 })],
  };
}

// A log slider's position (0…1) and back, over [lo, hi]; zero: position 0 is 0 (a distance).
export function toLog(x, lo, hi, zero = false) {
  if (zero && x <= 0)
    return 0;
  const p = Math.log(Math.min(hi, Math.max(lo, x)) / lo) / Math.log(hi / lo);
  return zero ? 0.02 + 0.98 * p : p;
}
export function fromLog(p, lo, hi, zero = false) {
  if (zero) {
    if (p < 0.02)
    return 0;
    p = (p - 0.02) / 0.98;
  }
  return lo * (hi / lo) ** Math.min(1, Math.max(0, p));
}

// Random throws over the host's launch table (hello.sim.launch: envelopes: kind → { height: [lo, hi] mm, and for a throw distance and
// apex: the offset above the height, log-uniform }; aimFraction: the share of the plate's radius the aim lands within); rng() in
// [0, 1); plate: the plate's radius mm. A kind with no distance is a drop.
const logU = (rng, lo, hi) => lo * (hi / lo) ** rng();
export function randomShot(kind, plate, launch, rng = Math.random) {
  const a = 2 * Math.PI * rng(), r = launch.aimFraction * plate * Math.sqrt(rng());
  const aim = [Math.round(r * Math.cos(a)), Math.round(r * Math.sin(a))];
  const az = Math.round(360 * rng()), e = launch.envelopes[kind];
  if (!e.distance)
    return shot({ aim, azimuth: az, height: Math.round(logU(rng, ...e.height)) });
  const height = Math.round(logU(rng, ...e.height)), distance = Math.round(logU(rng, ...e.distance));
  return shot({ aim, azimuth: az, height, distance, by: 'apex', value: Math.round(height + logU(rng, ...e.apex)) });
}
