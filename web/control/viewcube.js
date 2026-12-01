// The view cube of the user's pages (bottom right; look/viewcube.css): a
// cube that turns with the view, as in CAD. Click a face, an edge or a
// corner to turn there (26 views; the target and the distance stay), drag
// it to orbit, ⌂ for home (the starting view, re-centered). Focused (Tab),
// the arrow keys step through the same 26 views and Home goes home. A small
// x/y/z triad beside it says which way the axes run. Pure DOM and CSS 3D (no
// second WebGL context); it is redrawn when the camera moves (OrbitControls
// 'change'), not in a loop.
//
// The world is Z-up and the faces match the old presets: TOP +Z, FRONT −Y
// (az −90), RIGHT +X (az 0), BACK +Y, LEFT −X, BOTTOM −Z. The pure part —
// the cube's CSS matrix from the camera's, a cell's direction, a direction's
// view, the keyboard's next view — is exported and tested
// (tests/viewcube.test.mjs); nothing touches the DOM until viewCube() is
// called.
import { DEG_PER_RAD } from './common.js';
import { el } from './ui.js';

const EL_MAX = 89.9; // deg: OrbitControls' pole, as the old top view
const DRAG = 5; // px: pointer travel that makes a press a drag
const ORBIT = 0.6; // deg per px dragged on the cube
const AXIS = 9; // px: the triad's axes, seen face on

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

const add = (a, b, k = 1) => a.map((x, i) => x + k * b[i]);
const unit = (d) => { const r = Math.hypot(...d); return d.map((x) => x / r); };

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
  if (Math.hypot(d[0], d[1]) < 1e-9) return [90 * Math.round(azNow / 90), Math.sign(d[2]) * EL_MAX];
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
  if (Math.abs(ring) === 2) return viewOf([0, 0, Math.sign(ring)], 90 * Math.round(az / 90) + 90 * dAz);
  const k = Math.round(az / 45) + dAz;
  return viewOf(unit([...RING[((k % 8) + 8) % 8], ring]), az);
}

// The cube container's CSS matrix3d (16 numbers, column-major) for a camera
// whose world-to-camera matrix is m (three.js Matrix4 elements, column-major):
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

const css = (m) => `matrix3d(${m.map((x) => +x.toFixed(6)).join(',')})`;
const LABEL = { top: 'TOP', front: 'FRONT', right: 'RIGHT', back: 'BACK', left: 'LEFT', bottom: 'BOTTOM' };
// a cell's view, named for its title: "front", "front · right", "front · right · top"
function cellName(face, i, j) {
  const parts = [face[0]];
  for (const [k, axis] of [[i, face[2]], [j, face[3]]]) {
    if (k === 1) continue;
    const dir = axis.map((x) => x * (k - 1));
    parts.push(FACES.find((f) => f[1].every((x, c) => x === dir[c]))[0]);
  }
  return parts.join(' · ');
}
const KEYS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

// orbit: camera.js's {controls, look, now, aim, turning, home, stop}; parent: where it goes.
export function viewCube(v, orbit, parent = document.body) {
  // each face turned, then set out along its normal by half the edge (look/viewcube.css
  // --cube: smaller on a phone)
  const out = 'translateZ(calc(var(--cube) / 2))';
  const cube = el('div', { class: 'cube' }, ...FACES.map((f) => el('div',
    { class: 'face', style: `transform: ${css(faceMatrix(f, 0))} ${out}` }, el('span', {}, LABEL[f[0]]),
    ...[0, 1, 2].flatMap((j) => [0, 1, 2].map((i) => el('div', { class: 'cell', title: cellName(f, i, j),
      'data-face': f[0], 'data-i': i, 'data-j': j }))))));
  const svg = (tag, attrs = {}) => {
    const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, x] of Object.entries(attrs)) e.setAttribute(k, x);
    return e;
  };
  const triad = svg('svg', { class: 'triad', viewBox: '-14 -14 28 28', 'aria-hidden': 'true' });
  const axes = ['x', 'y', 'z'].map((a) => {
    const line = svg('line', { x1: 0, y1: 0 }), text = svg('text'), g = svg('g', { class: a });
    text.textContent = a;
    g.append(line, text);
    triad.append(g);
    return [line, text];
  });
  const home = el('button', { class: 'btn', title: 'home: the starting view, re-centered', onclick: () => orbit.home() }, '⌂');
  const root = el('div', { class: 'viewcube', tabindex: 0, role: 'group',
    'aria-label': 'view cube: the arrow keys turn the view by 45°, Home for the starting view' },
  el('div', { class: 'stage' }, cube), triad, home);
  parent.append(root);

  let last = '';
  function sync() {
    v.camera.updateMatrixWorld();
    const m = cubeMatrix(v.camera.matrixWorldInverse.elements);
    const t = css(m);
    if (t === last) return;
    last = t;
    cube.style.transform = t;
    // the triad: each world axis as the camera sees it (CSS coordinates)
    axes.forEach(([line, text], k) => {
      const x = m[k * 4] * AXIS, y = m[k * 4 + 1] * AXIS;
      line.setAttribute('x2', x.toFixed(2)); line.setAttribute('y2', y.toFixed(2));
      text.setAttribute('x', (x * 1.35).toFixed(2)); text.setAttribute('y', (y * 1.35).toFixed(2));
    });
  }
  orbit.controls.addEventListener('change', sync);
  sync();

  // a click turns to the cell's view; a drag orbits (from the view the press started at)
  let press = null;
  cube.addEventListener('pointerdown', (e) => {
    if (press || e.button !== 0) return;
    orbit.stop(); // a turn under way ends where it is: the drag starts from what is shown
    const n = orbit.now();
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, cell: e.target.closest('.cell'), az: n.az, el: n.el, drag: false };
    cube.setPointerCapture(e.pointerId);
  });
  cube.addEventListener('pointermove', (e) => {
    if (press?.id !== e.pointerId) return;
    const dx = e.clientX - press.x, dy = e.clientY - press.y;
    if (!press.drag && Math.hypot(dx, dy) < DRAG) return;
    press.drag = true;
    root.classList.add('dragging');
    orbit.look(press.az - dx * ORBIT, Math.max(-EL_MAX, Math.min(EL_MAX, press.el + dy * ORBIT)), { now: true });
  });
  // pointerup on the cube is the click; a cancel or a lost capture (a context menu, a dialog) only ends the press
  const release = (e) => {
    if (press?.id !== e.pointerId) return;
    const { cell, drag } = press;
    press = null;
    root.classList.remove('dragging');
    if (drag || !cell || e.type !== 'pointerup') return;
    const face = FACES.find((f) => f[0] === cell.dataset.face);
    orbit.look(...viewOf(cellDir(face, +cell.dataset.i, +cell.dataset.j), orbit.now().az));
  };
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) cube.addEventListener(type, release);

  root.addEventListener('keydown', (e) => {
    if (e.target !== root || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === 'Home') orbit.home();
    else if (KEYS[e.key]) {
      // a step from where the turn under way ends (quick presses add up); a held key
      // steps once each turn has ended, not on every repeat
      if (!(e.repeat && orbit.turning())) {
        const n = orbit.aim();
        orbit.look(...nextView(n.az, n.el, ...KEYS[e.key]));
      }
    } else return;
    e.preventDefault(); // the arrows would scroll
  });
  return { root, sync };
}
