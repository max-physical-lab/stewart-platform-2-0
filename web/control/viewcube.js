// The view cube of the user's pages (bottom right; hwc/web/look/viewcube.css): a cube that turns with the view, as in CAD. Click a face,
// an edge or a corner to turn there (26 views; the target and the distance stay), drag it to orbit, ⌂ for home (the starting view,
// re-centered). Focused (Tab), the arrow keys step through the same 26 views and Home goes home. A small x/y/z triad beside it says
// which way the axes run. Pure DOM and CSS 3D (no second WebGL context); redrawn when the camera moves (OrbitControls 'change'),
// not in a loop. This module builds the DOM and syncs it with the camera; the geometry is viewcube-geom.js (pure, tested by
// tests/viewcube.test.mjs, re-exported here), the pointer and the keys are viewcube-input.js (wireCube).
import { setVar } from './style.js';
import { svg } from 'hwc/ui/dom.js';
import { button, el, num, round } from './ui.js';
import { FACES, cellName, cubeMatrix, faceMatrix } from './viewcube-geom.js';
import { wireCube } from './viewcube-input.js';

export { FACES, cellDir, cubeMatrix, faceMatrix, nextView, viewOf } from './viewcube-geom.js';

const AXIS = 9; // px: the triad's axes, seen face on
const css = (m) => `matrix3d(${m.map((x) => round(x, 6)).join(',')})`;
const LABEL = { top: 'TOP', front: 'FRONT', right: 'RIGHT', back: 'BACK', left: 'LEFT', bottom: 'BOTTOM' };

// orbit: hwc/web/operator/camera.js's {controls, look, now, aim, turning, home, stop}; parent: where it goes.
export function viewCube(v, orbit, parent = document.body) {
  // each face turned, then set out along its normal by half the edge (hwc/web/look/viewcube.css
  // --cube: smaller on a phone)
  const out = 'translateZ(calc(var(--cube) / 2))';
  const cube = el('div', { class: 'cube' }, ...FACES.map((f) => setVar(el('div',
    { class: 'face' }, el('span', {}, LABEL[f[0]]),
    ...[0, 1, 2].flatMap((j) => [0, 1, 2].map((i) => el('div', { class: 'cell', title: cellName(f, i, j),
      'data-face': f[0], 'data-i': i, 'data-j': j })))), '--face-t', `${css(faceMatrix(f, 0))} ${out}`)));
  const triad = svg('svg', { class: 'triad', viewBox: '-14 -14 28 28', 'aria-hidden': 'true' });
  const axes = ['x', 'y', 'z'].map((a) => {
    const line = svg('line', { x1: 0, y1: 0 }), text = svg('text'), g = svg('g', { class: a });
    text.textContent = a;
    g.append(line, text);
    triad.append(g);
    return [line, text];
  });
  const home = button('⌂', () => orbit.home(), { title: 'home: the starting view, re-centered', attrs: { 'aria-label': 'Home view' } });
  const root = el('div', { class: 'viewcube', tabindex: 0, role: 'group',
    'aria-label': 'view cube: the arrow keys turn the view by 45°, Home for the starting view' },
  el('div', { class: 'stage' }, cube), triad, home);
  parent.append(root);

  let last = '';
  function sync() {
    v.camera.updateMatrixWorld();
    const m = cubeMatrix(v.camera.matrixWorldInverse.elements);
    const t = css(m);
    if (t === last)
      return;
    last = t;
    setVar(cube, '--cube-t', t);
    // the triad: each world axis as the camera sees it (CSS coordinates)
    axes.forEach(([line, text], k) => {
      const x = m[k * 4] * AXIS, y = m[k * 4 + 1] * AXIS;
      line.setAttribute('x2', num(x, 2));
      line.setAttribute('y2', num(y, 2));
      text.setAttribute('x', num(x * 1.35, 2));
      text.setAttribute('y', num(y * 1.35, 2));
    });
  }
  orbit.controls.addEventListener('change', sync);
  sync();
  wireCube(cube, root, orbit);
  // dispose: the camera listener and the mounted group go; the cube is the group’s, so nothing else outlives it
  return { root, sync, dispose() {
    orbit.controls.removeEventListener('change', sync);
    root.remove();
  } };
}
