// The pitcher's throw as the card holds it, and the command it sends (pure:
// no DOM). The host solves and checks it (host/pitch.py: release, launch
// with drag, physical bounds); nothing here flies a ball.
//
// shot: {aim: [x, y] plate mm (where it should land), height mm (the ball's
// bottom above the plate top there), distance mm (horizontal, to the hand),
// azimuth deg (from the aim toward the hand), by: 'rest' | 'speed' |
// 'elevation' | 'time' | 'apex' (what sets the launch; rest: dropped from
// rest, straight down), value (m/s, deg, s, or mm above the plate top; or
// 'terminal' for by speed), arc 'low' | 'high', spin rev/s (backspin > 0,
// topspin < 0: about the horizontal axis across its way)}.

export const BY = ['rest', 'speed', 'elevation', 'time', 'apex'];
const DEG = Math.PI / 180;

// The sim action's fields for a shot (host/pitch.py's aimed form).
export function command(s) {
  const out = { aim: s.aim, height: s.height, azimuth: s.azimuth, distance: s.by === 'rest' ? 0 : s.distance };
  if (s.by === 'speed') out.speed = s.value === 'terminal' ? 'terminal' : s.value * 1000;
  else if (s.by === 'elevation') out.elevation = s.value;
  else if (s.by === 'time') out.time = s.value;
  else if (s.by === 'apex') out.apex = s.value;
  if (s.by === 'speed') out.arc = s.arc;
  if (s.spin) {
    const w = 2 * Math.PI * s.spin, a = s.azimuth * DEG; // its way in: from the hand toward the aim, h = −(cos a, sin a)
    out.spin = [-Math.sin(a) * w, Math.cos(a) * w, 0]; // h × z: backspin lifts
  }
  return out;
}

const shot = (o) => ({ aim: [0, 0], height: 1000, distance: 0, azimuth: 0, by: 'rest', value: 0, arc: 'low', spin: 0, ...o });
// Presets: what a person or a launcher would do (azimuth: the current one's, kept by the card).
export const PRESETS = {
  drop01: ['drop 0.1 m', shot({ height: 100 })],
  drop1: ['drop 1 m', shot({ height: 1000 })],
  drop5: ['drop 5 m', shot({ height: 5000 })],
  drop20: ['drop 20 m', shot({ height: 20000 })],
  terminal: ['terminal speed', shot({ height: 2000, by: 'speed', value: 'terminal' })],
  lob: ['lob', shot({ height: 1000, distance: 3000, by: 'apex', value: 3000 })],
  flat: ['flat throw', shot({ height: 300, distance: 4000, by: 'speed', value: 9, arc: 'low' })],
  smash: ['smash', shot({ height: 2500, distance: 1500, by: 'elevation', value: -40 })],
};

// A log slider's position (0…1) and back, over [lo, hi]; zero: position 0 is 0 (a distance).
export function toLog(x, lo, hi, zero = false) {
  if (zero && x <= 0) return 0;
  const p = Math.log(Math.min(hi, Math.max(lo, x)) / lo) / Math.log(hi / lo);
  return zero ? 0.02 + 0.98 * p : p;
}
export function fromLog(p, lo, hi, zero = false) {
  if (zero) { if (p < 0.02) return 0; p = (p - 0.02) / 0.98; }
  return lo * (hi / lo) ** Math.min(1, Math.max(0, p));
}

// Each `by`'s value range and unit (the card's slider: log but elevation's).
export const RANGE = {
  speed: { lo: 0.5, hi: 60, unit: 'm/s', log: true, fix: 1 },
  elevation: { lo: -89, hi: 89, unit: '°', log: false, fix: 0 },
  time: { lo: 0.05, hi: 5, unit: 's', log: true, fix: 2 },
  apex: { lo: 10, hi: 30000, unit: 'mm', log: true, fix: 0 },
};

// Random throws over an envelope (rng() in [0, 1)); plate: the plate's radius mm.
// verified: one of Balance's drops (hello.sim.drop): rolled and dropped by the host (pitcher.js roll).
export const ENVELOPES = { drops1: 'drops ≤ 1 m', drops20: 'drops ≤ 20 m', throws: 'throws', verified: 'Balance\'s drops' };
const logU = (rng, lo, hi) => lo * (hi / lo) ** rng();
export function randomShot(kind, plate, rng = Math.random) {
  const a = 2 * Math.PI * rng(), r = 0.6 * plate * Math.sqrt(rng());
  const aim = [Math.round(r * Math.cos(a)), Math.round(r * Math.sin(a))];
  const az = Math.round(360 * rng());
  if (kind === 'drops1' || kind === 'drops20') return shot({ aim, azimuth: az, height: Math.round(logU(rng, 10, kind === 'drops1' ? 1000 : 20000)) });
  const height = Math.round(logU(rng, 200, 3000)), distance = Math.round(logU(rng, 1000, 6000));
  return shot({ aim, azimuth: az, height, distance, by: 'apex', value: Math.round(height + logU(rng, 200, 2500)) });
}
