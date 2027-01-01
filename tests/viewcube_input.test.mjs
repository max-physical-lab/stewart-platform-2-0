// hwc/web/operator/viewcube.js on happy-dom: the cube's DOM (6 faces of 9 cells, the triad, ⌂), its sync with the camera, and the input
// that drives the orbit: a click on a cell turns to its view, a drag orbits from the press's view (past 5 px), the arrow keys step
// the 26 views and Home goes home. Pinned as the orbit's calls, so the split of the input from the geometry keeps them.
import assert from 'node:assert/strict';
import test from 'node:test';
import { install } from 'hwc/test-dom.mjs';

install();
const proto = document.createElement('div').constructor.prototype;
proto.setPointerCapture ??= () => {};
proto.releasePointerCapture ??= () => {};
globalThis.window.matchMedia ??= () => ({ matches: false, addEventListener() {} });
globalThis.MutationObserver ??= class { observe() {} };

const { viewCube, FACES, cellDir, nextView, viewOf, cubeMatrix } = await import('hwc/operator/viewcube.js');

const RAD = Math.PI / 180;
const norm = (v) => { const r = Math.hypot(...v); return v.map((x) => x / r); };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
// the world-to-camera matrix of a camera at (az, el) about the origin (Z-up), column-major, as viewer.view builds it
function viewMatrix(az, el) {
  const back = [Math.cos(el * RAD) * Math.cos(az * RAD), Math.cos(el * RAD) * Math.sin(az * RAD), Math.sin(el * RAD)];
  const right = norm(cross([0, 0, 1], back)), up = cross(back, right);
  const m = new Array(16).fill(0);
  [right, up, back].forEach((row, r) => row.forEach((x, c) => { m[c * 4 + r] = x; }));
  m[15] = 1;
  return m;
}

function rig(az = -90, el = 30) {
  const log = [];
  const listeners = []; // the camera controls: its change listeners (viewCube registers sync)
  const controls = { addEventListener: (t, fn) => listeners.push(fn), fire: () => listeners.forEach((fn) => fn()) };
  let cur = { az, el };
  const orbit = {
    controls,
    look: (a, e, opt) => log.push(['look', a, e, opt ?? null]),
    home: () => log.push(['home']),
    now: () => ({ ...cur }),
    aim: () => ({ ...cur }),
    stop: () => log.push(['stop']),
    turning: () => false,
  };
  const v = { camera: { matrixWorldInverse: { elements: viewMatrix(az, el) }, updateMatrixWorld() {} } };
  const parent = document.createElement('div');
  document.body.append(parent);
  const { root, sync } = viewCube(v, orbit, parent);
  const cube = root.querySelector('.cube');
  return { log, orbit, v, root, cube, sync, controls, setView(a, e) { cur = { az: a, el: e }; }, clear: () => { log.length = 0; } };
}

const ev = (type, init = {}) => (type === 'keydown' ? new window.KeyboardEvent(type, { bubbles: true, cancelable: true, ...init })
  : new window.Event(type, { bubbles: true, cancelable: true, ...init }));
const pev = (type, init = {}) => Object.assign(ev(type, init), { pointerId: 1, button: 0, clientX: 0, clientY: 0, ...init });
const cell = (cube, face, i, j) => cube.querySelector(`.cell[data-face="${face}"][data-i="${i}"][data-j="${j}"]`);

test('the DOM: six faces of nine cells, a triad of three axes, the Home button, the group is focusable', () => {
  const { root, cube } = rig();
  assert.equal(cube.querySelectorAll('.face').length, 6);
  assert.equal(cube.querySelectorAll('.cell').length, 54);
  assert.deepEqual([...cube.querySelectorAll('.face > span')].map((s) => s.textContent), ['TOP', 'FRONT', 'RIGHT', 'BACK', 'LEFT', 'BOTTOM']);
  assert.equal(root.getAttribute('tabindex'), '0');
  assert.equal(root.getAttribute('role'), 'group');
  assert.equal(root.querySelectorAll('.triad g').length, 3);
  assert.equal(root.querySelector('button').getAttribute('aria-label'), 'Home view');
  assert.equal(cell(cube, 'top', 1, 1).getAttribute('title'), 'top');
  assert.equal(cell(cube, 'front', 0, 2).getAttribute('title'), 'front · left · bottom');
});

test('the sync: the cube takes the camera’s matrix at once, and again on each orbit change; the triad follows the axes', () => {
  const r = rig(-90, 30);
  const m = cubeMatrix(viewMatrix(-90, 30));
  const css = `matrix3d(${m.map((x) => +x.toFixed(6)).join(',')})`;
  assert.equal(r.cube.style.getPropertyValue('--cube-t'), css);
  const x = r.root.querySelector('.triad .x line');
  assert.ok(Math.abs(Number(x.getAttribute('x2')) - m[0] * 9) < 0.01);
  r.v.camera.matrixWorldInverse.elements = viewMatrix(0, 0);
  r.controls.fire();
  assert.notEqual(r.cube.style.getPropertyValue('--cube-t'), css, 'a new camera, a new cube');
});

test('a click on a cell turns to the view its direction names (the press’s view is the start; the orbit stops first)', () => {
  const r = rig(-90, 30);
  const c = cell(r.cube, 'right', 2, 0);
  c.dispatchEvent(pev('pointerdown', { clientX: 10, clientY: 10 }));
  c.dispatchEvent(pev('pointerup', { clientX: 10, clientY: 10 }));
  const want = viewOf(cellDir(FACES.find((f) => f[0] === 'right'), 2, 0), -90);
  assert.deepEqual(r.log, [['stop'], ['look', ...want, null]]);
});

test('a drag orbits from the view the press started at, past 5 px; the release of a drag does not turn to a cell', () => {
  const r = rig(-90, 30);
  r.setView(-90, 30);
  const c = cell(r.cube, 'top', 1, 1);
  c.dispatchEvent(pev('pointerdown', { clientX: 100, clientY: 100 }));
  c.dispatchEvent(pev('pointermove', { clientX: 103, clientY: 100 })); // 3 px: not yet a drag
  assert.deepEqual(r.log, [['stop']]);
  r.cube.dispatchEvent(pev('pointermove', { clientX: 130, clientY: 120 })); // 30 px right, 20 down
  assert.deepEqual(r.log.at(-1), ['look', -90 - 30 * 0.6, 30 + 20 * 0.6, { now: true }]);
  assert.ok(r.root.classList.contains('dragging'));
  r.cube.dispatchEvent(pev('pointerup', { clientX: 130, clientY: 120 }));
  assert.equal(r.log.filter((x) => x[0] === 'look').length, 1, 'the release of a drag turns nowhere');
  assert.equal(r.root.classList.contains('dragging'), false);
});

test('the elevation of a drag is clamped to the pole (89.9°)', () => {
  const r = rig(-90, 80);
  r.cube.dispatchEvent(pev('pointerdown', { clientX: 0, clientY: 0 }));
  r.cube.dispatchEvent(pev('pointermove', { clientX: 0, clientY: 500 }));
  assert.equal(r.log.at(-1)[2], 89.9);
});

test('a cancel or a lost capture ends the press without a turn; a right button does not press at all', () => {
  const r = rig();
  const c = cell(r.cube, 'front', 1, 1);
  c.dispatchEvent(pev('pointerdown', { clientX: 1, clientY: 1 }));
  c.dispatchEvent(pev('pointercancel', { clientX: 1, clientY: 1 }));
  assert.deepEqual(r.log, [['stop']]);
  c.dispatchEvent(pev('pointerdown', { clientX: 1, clientY: 1, button: 2 }));
  c.dispatchEvent(pev('pointerup', { clientX: 1, clientY: 1, button: 2 }));
  assert.deepEqual(r.log, [['stop']], 'the right button neither presses nor turns');
});

test('the keyboard: arrows step the 26 views from where the turn ends (aim), Home goes home; a modifier or a child target is ignored', () => {
  const r = rig(-90, 30);
  r.setView(-90, 30);
  r.orbit.aim = () => ({ az: -45, el: 10 }); // a turn under way: the step is from where it ends, not from what is shown
  r.root.dispatchEvent(ev('keydown', { key: 'ArrowLeft' }));
  assert.deepEqual(r.log.at(-1), ['look', ...nextView(-45, 10, -1, 0), null]);
  r.root.dispatchEvent(ev('keydown', { key: 'ArrowUp' }));
  assert.deepEqual(r.log.at(-1), ['look', ...nextView(-45, 10, 0, 1), null]);
  r.root.dispatchEvent(ev('keydown', { key: 'Home' }));
  assert.deepEqual(r.log.at(-1), ['home']);
  const n = r.log.length;
  r.root.dispatchEvent(ev('keydown', { key: 'ArrowRight', altKey: true }));
  r.cube.dispatchEvent(ev('keydown', { key: 'ArrowRight', bubbles: true })); // not the root: the event is not its
  assert.equal(r.log.length, n, 'a modifier or a child target turns nothing');
  const e = ev('keydown', { key: 'ArrowDown' });
  r.root.dispatchEvent(e);
  assert.equal(e.defaultPrevented, true, 'the arrows do not scroll the page');
});

test('a held arrow key steps once per turn: a repeat while the turn is under way does nothing; a repeat after it ended steps', () => {
  const r = rig(-90, 30);
  r.orbit.turning = () => true;
  r.root.dispatchEvent(ev('keydown', { key: 'ArrowLeft', repeat: true }));
  assert.equal(r.log.filter((x) => x[0] === 'look').length, 0);
  r.orbit.turning = () => false;
  r.root.dispatchEvent(ev('keydown', { key: 'ArrowLeft', repeat: true }));
  assert.equal(r.log.filter((x) => x[0] === 'look').length, 1, 'the turn has ended: the held key steps');
});

test('a lost pointer capture ends the press without a turn: the release after it turns nowhere; a drag’s class goes', () => {
  const r = rig(-90, 30);
  const c = cell(r.cube, 'top', 1, 1);
  c.dispatchEvent(pev('pointerdown', { clientX: 10, clientY: 10 }));
  c.dispatchEvent(pev('lostpointercapture', { clientX: 10, clientY: 10 })); // a context menu or a dialog took the pointer
  c.dispatchEvent(pev('pointerup', { clientX: 10, clientY: 10 }));
  assert.equal(r.log.filter((x) => x[0] === 'look').length, 0, 'the press is gone: the later release is not its click');
  r.cube.dispatchEvent(pev('pointerdown', { clientX: 0, clientY: 0 }));
  r.cube.dispatchEvent(pev('pointermove', { clientX: 30, clientY: 0 }));
  assert.ok(r.root.classList.contains('dragging'));
  r.cube.dispatchEvent(pev('lostpointercapture', { clientX: 30, clientY: 0 }));
  assert.equal(r.root.classList.contains('dragging'), false, 'the drag is over: the class goes');
});
