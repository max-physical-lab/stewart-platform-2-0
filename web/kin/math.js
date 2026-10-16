// Minimal dependency-free 3D math for kinematics (runs in browser and node).
// Vectors: [x,y,z]. Rotations: row-major 3x3 arrays of 9. Rigid transform:
// { R, t } meaning x -> R·x + t.

export const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const norm = (a) => Math.hypot(a[0], a[1], a[2]);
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

// Rotation vector (axis * angle) of R; robust near 0, valid below pi.
export function logR(R) {
  const c = Math.min(1, Math.max(-1, (R[0] + R[4] + R[8] - 1) / 2));
  const a = Math.acos(c);
  const v = [R[7] - R[5], R[2] - R[6], R[3] - R[1]];
  const k = a < 1e-9 ? 0.5 : a / (2 * Math.sin(a));
  return scale(v, k);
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

// Solve A·x = b (n×n, row arrays) by Gaussian elimination, partial pivot.
export function solve(A, b) {
  const n = b.length, M = A.map((row, i) => [...row, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = c + 1; r < n; r++) {
      const f = M[r][c] / M[c][c];
      for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
    }
  }
  const x = new Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) {
    let s = M[r][n];
    for (let k = r + 1; k < n; k++) s -= M[r][k] * x[k];
    x[r] = s / M[r][r];
  }
  return x;
}
