// The plate's pose in three.js terms (the pages draw what the host reports; they solve nothing):
// pose [x, y, z mm, roll, pitch, yaw deg] relative to home, turning about the platform center
// (rig.platform.center). The same turn as math.js rotationOf / poseT, as a three.js Euler.
// `THREE` is passed in (this module imports nothing from the CDN, so node can test it).
import { DEG } from 'hwc/shared/kin/math.js';

// Rz(yaw)·Ry(pitch)·Rx(roll) is three's 'ZYX' order of (roll, pitch, yaw)
export const plateEuler = (THREE, pose) => new THREE.Euler(pose[3] * DEG, pose[4] * DEG, pose[5] * DEG, 'ZYX');

// A plate-frame point (mm, z from the plate frame's origin) in the world at `pose`.
export function plateToWorld(THREE, center, pose, p) {
  return new THREE.Vector3(...p).applyEuler(plateEuler(THREE, pose))
    .add(new THREE.Vector3(center[0] + pose[0], center[1] + pose[1], center[2] + pose[2]));
}
