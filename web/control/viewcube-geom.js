// The view cube's geometry (viewcube.js draws it, viewcube-input.js turns it): the six faces, a cell's direction, the view
// that looks from a direction, the keyboard's next view, the CSS matrices of the cube and of a face, and a cell's name. Pure:
// no DOM, no camera. The world is Z-up and the faces match the old presets: TOP +Z, FRONT −Y (az −90), RIGHT +X (az 0),
// BACK +Y, LEFT −X, BOTTOM −Z. tests/viewcube.test.mjs pins these functions.

import { DEG_PER_RAD } from '../shared/units.js';

export const EL_MAX = 89.9; // deg: OrbitControls' pole, as the old top view
const add = (a, b, k = 1) => a.map((x, i) => x + k * b[i]);
const unit = (d) => {
  const r = Math.hypot(...d);
  return d.map((x) => x / r);
};

// [name, outward normal n, right u, down w] in world axes, each as seen from outside
/** @type {[string, number[], number[], number[]][]} */
export const FACES = [
  ['top', [0, 0, 1], [1, 0, 0], [0, -1, 0]],
  ['front', [0, -1, 0], [1, 0, 0], [0, 0, -1]],
  ['right', [1, 0, 0], [0, 1, 0], [0, 0, -1]],
  ['back', [0, 1, 0], [-1, 0, 0], [0, 0, -1]],
  ['left', [-1, 0, 0], [0, -1, 0], [0, 0, -1]],
  ['bottom', [0, 0, -1], [1, 0, 0], [0, 1, 0]],
];

// Cell (i, j) of a face (0..2 across, 0..2 down): the direction the camera
// looks from, a unit vector: the face's normal, leaning to the edge or the
// corner the cell sits on.
export function cellDir([, n, u, w], i, j) {
  return unit(add(add(n, u, i - 1), w, j - 1));
}

// The view [az, el] (deg) that looks from direction d. Straight up or down
// has no azimuth of its own: it keeps the multiple of 90° nearest azNow, so
// the view turns the least (from the top, that side is at the bottom of the
// screen; from below, at the top).
export function viewOf(d, azNow = -90) {
  const el = Math.asin(Math.max(-1, Math.min(1, d[2]))) * DEG_PER_RAD;
  if (Math.hypot(d[0], d[1]) < 1e-9)
    return [90 * Math.round(azNow / 90), Math.sign(d[2]) * EL_MAX];
  return [Math.atan2(d[1], d[0]) * DEG_PER_RAD, el];
}

// The keyboard's next view from (az, el): dAz ±1 turns 45° about the
// vertical (+ toward +Y, as az), dUp ±1 goes a ring up or down. The rings
// are the cube's: straight below, the bottom edges and corners, the side
// faces and vertical edges, the top edges and corners, straight above —
// the 26 views a click gives. Above or below, a turn is 90°.
const RING = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]]; // az 0, 45, … 315
export function nextView(az, el, dAz, dUp) {
  const ring = Math.max(-2, Math.min(2, Math.round(el / 45) + dUp));
  if (Math.abs(ring) === 2)
    return viewOf([0, 0, Math.sign(ring)], 90 * Math.round(az / 90) + 90 * dAz);
  const k = Math.round(az / 45) + dAz;
  return viewOf(unit([...RING[((k % 8) + 8) % 8], ring]), az);
}

// The cube container's CSS matrix3d (16 numbers, column-major) for a camera
// whose world-to-camera matrix is m (three Matrix4 elements, column-major):
// world coordinates in, CSS coordinates out (y down: the camera's y flipped).
export function cubeMatrix(m) {
  const r = [0, 1, 2].map((c) => [m[c * 4], -m[c * 4 + 1], m[c * 4 + 2], 0]);
  return [...r[0], ...r[1], ...r[2], 0, 0, 0, 1];
}

// A face's own CSS matrix3d inside the container (world coordinates): its
// x along u, its y along w, out along n, h px from the center.
export function faceMatrix([, n, u, w], h) {
  return [...u, 0, ...w, 0, ...n, 0, ...n.map((x) => x * h), 1];
}

// a cell's view, named for its title: "front", "front · right", "front · right · top"
export function cellName(face, i, j) {
  const parts = [face[0]];
  for (const [k, axis] of [[i, face[2]], [j, face[3]]]) {
    if (k === 1)
      continue;
    const dir = axis.map((x) => x * (k - 1));
    parts.push(FACES.find((f) => f[1].every((x, c) => x === dir[c]))[0]);
  }
  return parts.join(' · ');
}

// the arrow keys' steps (dAz, dUp) on the view cube
export const KEY_STEP = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };
