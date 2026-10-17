// Minimal dependency-free 3D math for kinematics (runs in browser and node).
// Vectors: [x,y,z]. Rotations: row-major 3x3 arrays of 9. Rigid transform:
// { R, t } meaning x -> R·x + t.

export const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const norm = (a) => Math.hypot(a[0], a[1], a[2]);
export const unit = (a) => scale(a, 1 / norm(a));
export const cross = (a, b) => [
  a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const DEG = Math.PI / 180;

export const I3 = [1, 0, 0, 0, 1, 0, 0, 0, 1];

export function mul3(A, B) {
  const C = new Array(9);
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) {
    C[3 * i + j] = A[3 * i] * B[j] + A[3 * i + 1] * B[3 + j] + A[3 * i + 2] * B[6 + j];
  }
  return C;
}
export const mv3 = (R, v) => [
  R[0] * v[0] + R[1] * v[1] + R[2] * v[2],
  R[3] * v[0] + R[4] * v[1] + R[5] * v[2],
  R[6] * v[0] + R[7] * v[1] + R[8] * v[2]];
export const tr3 = (R) => [R[0], R[3], R[6], R[1], R[4], R[7], R[2], R[5], R[8]];

// Rotation by angle q (rad) about unit axis w (Rodrigues).
export function rot(w, q) {
  const [x, y, z] = w, c = Math.cos(q), s = Math.sin(q), v = 1 - c;
  return [
    c + x * x * v, x * y * v - z * s, x * z * v + y * s,
    y * x * v + z * s, c + y * y * v, y * z * v - x * s,
    z * x * v - y * s, z * y * v + x * s, c + z * z * v];
}

// Angle (rad) between rotations A and B, from the trace of A·Bᵀ.
// atan2 form keeps full precision near 0 (acos of the trace does not).
export function rotDist(A, B) {
  const M = mul3(A, tr3(B));
  const s = Math.hypot(M[7] - M[5], M[2] - M[6], M[3] - M[1]) / 2;
  return Math.atan2(s, (M[0] + M[4] + M[8] - 1) / 2);
}

export const T_ID = { R: I3, t: [0, 0, 0] };
export const apply = (T, x) => add(mv3(T.R, x), T.t);
export const compose = (A, B) => ({ R: mul3(A.R, B.R), t: add(mv3(A.R, B.t), A.t) });

// Screw motion: rotate by q about the line through p with unit dir w.
export function screw(p, w, q) {
  const R = rot(w, q);
  return { R, t: sub(p, mv3(R, p)) };
}

// Platform pose [x,y,z (mm), roll,pitch,yaw (deg)] relative to home,
// rotating about `center`: R = Rz(yaw)·Ry(pitch)·Rx(roll).
export function poseT(pose, center) {
  const [x, y, z, r, p, yw] = pose;
  const R = mul3(rot([0, 0, 1], yw * DEG), mul3(rot([0, 1, 0], p * DEG), rot([1, 0, 0], r * DEG)));
  return { R, t: add(sub(center, mv3(R, center)), [x, y, z]) };
}

// Inverse of poseT's rotation: [roll, pitch, yaw] (deg) of R = Rz·Ry·Rx.
export function eulerOf(R) {
  const p = -Math.asin(Math.max(-1, Math.min(1, R[6])));
  return [Math.atan2(R[7], R[8]), p, Math.atan2(R[3], R[0])].map((a) => a / DEG);
}
