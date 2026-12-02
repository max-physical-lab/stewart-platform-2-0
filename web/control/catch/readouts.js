// Size: 16 lines, under the 150 target: the Pitcher's preview read-outs as words (release speed, flight time, impact, where, the badge),
// pure: the card puts each word in its node and sets the badge's tone. The host's answer is host/world/pitch.py describe.
import { num } from 'hwc/ui/format.js';

// t: the host's predicted throw ({ speed in mm/s, landing: { t s, v mm/s, onPlate } | null, verified }).
export function readoutWords(t) {
  const l = t.landing;
  return {
    speed: `${num(t.speed / 1000, 1)} m/s`,
    time: l ? `${num(l.t, 2)} s` : '–',
    impact: l ? `${num(Math.hypot(...l.v) / 1000, 1)} m/s` : '–',
    where: l ? (l.onPlate ? 'on the plate' : 'misses the plate') : 'never comes down',
    badge: t.verified ? 'verified for Balance' : 'beyond Balance\'s verified drops',
    tone: t.verified ? 'good' : 'warn',
  };
}
