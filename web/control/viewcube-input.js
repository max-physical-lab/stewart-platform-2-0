// The view cube's input (viewcube.js builds the cube): a press on a cell turns the view to that cell when released, a drag past
// DRAG px orbits from the view the press started at (no turn on its release), and the keyboard on the focused cube steps the
// 26 views by its arrow keys (a held key steps once per turn) and goes home on Home. The orbit is hwc/web/operator/camera.js's {controls, look,
// now, aim, turning, home, stop}; this module only reads the pointer and the keys and calls it (the geometry: viewcube-geom.js).
import { EL_MAX, FACES, KEY_STEP, cellDir, nextView, viewOf } from './viewcube-geom.js';

const DRAG = 5; // px: pointer travel that makes a press a drag
const ORBIT = 0.6; // deg per px dragged on the cube

// cube: the cell grid's node (the pointer targets); root: the focusable group (the keys); orbit: as above
export function wireCube(cube, root, orbit) {
  // a click turns to the cell's view; a drag orbits (from the view the press started at)
  let press = null;
  cube.addEventListener('pointerdown', (e) => {
    if (press || e.button !== 0)
      return;
    orbit.stop(); // a turn under way ends where it is: the drag starts from what is shown
    const n = orbit.now();
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, cell: /** @type {Element} */ (e.target).closest('.cell'), az: n.az, el: n.el, drag: false };
    cube.setPointerCapture(e.pointerId);
  });
  cube.addEventListener('pointermove', (e) => {
    if (press?.id !== e.pointerId)
      return;
    const dx = e.clientX - press.x, dy = e.clientY - press.y;
    if (!press.drag && Math.hypot(dx, dy) < DRAG)
      return;
    press.drag = true;
    root.classList.add('dragging');
    orbit.look(press.az - dx * ORBIT, Math.max(-EL_MAX, Math.min(EL_MAX, press.el + dy * ORBIT)), { now: true });
  });
  // pointerup on the cube is the click; a cancel or a lost capture (a context menu, a dialog) only ends the press
  const release = (e) => {
    if (press?.id !== e.pointerId)
      return;
    const { cell, drag } = press;
    press = null;
    root.classList.remove('dragging');
    if (drag || !cell || e.type !== 'pointerup')
      return;
    const face = FACES.find((f) => f[0] === cell.dataset.face);
    orbit.look(...viewOf(cellDir(face, +cell.dataset.i, +cell.dataset.j), orbit.now().az));
  };
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'])
    cube.addEventListener(type, release);

  root.addEventListener('keydown', (e) => {
    if (e.target !== root || e.altKey || e.ctrlKey || e.metaKey)
      return;
    if (e.key === 'Home')
      orbit.home();
    else if (KEY_STEP[e.key]) {
      // a step from where the turn under way ends (quick presses add up); a held key
      // steps once each turn has ended, not on every repeat
      if (!(e.repeat && orbit.turning())) {
        const n = orbit.aim();
        orbit.look(...nextView(n.az, n.el, ...KEY_STEP[e.key]));
      }
    } else
      return;
    e.preventDefault(); // the arrows would scroll
  });
}
