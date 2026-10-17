// Deciding part pairs (the funnel's proxy level): a mesh stop's pair of
// parts, by name without the leg (legs/leg_i/…, …@leg_i frame sectors) and
// without a copy number (wall_0…2, screw_0…3), so one pair stands for the
// same feature on every leg and every copy.
export const strip = (n) => n.replace(/^legs\/leg_\d+\//, '').replace(/@leg\d+$/, '').replace(/_\d+$/, '');

// [a, b, kind] (a <= b) of a collision or clearance stop, else null (IK-side).
export function pairOf(stop) {
  if (!stop || (stop.type !== 'collision' && stop.type !== 'clearance') || !stop.a || !stop.b) return null;
  const [a, b] = [strip(stop.a), strip(stop.b)].sort();
  return [a, b, stop.kind];
}
