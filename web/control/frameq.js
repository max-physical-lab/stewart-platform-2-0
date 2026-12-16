// A frame's joint vector as the page draws it. hwc/1 sends the joints flat (`q`, hello.joints order: leg-major, the host's
// qpos addresses in host/served/realframe.py); the kinematics (web/shared/kin/placement.js) take them per leg.
/** @param {number[]} q @param {number} legs @returns {number[][]} */
export function byLeg(q, legs) {
  const n = q.length / legs;
  if (!Number.isInteger(n))
    throw new Error(`frame.q has ${q.length} entries, not a whole number per leg of ${legs}`);
  return Array.from({ length: legs }, (_, i) => q.slice(i * n, (i + 1) * n));
}
