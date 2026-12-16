// The desk's drag (web/control/win/desk.js): a window moves by its grip or its head's blank room; Shift snaps it (geometry.js snap) to the
// view's edges and the other windows, pressed or let go mid-drag too. A drop saves the window as the user's (desk: save), then
// resolves what it now covers (desk: rearrange). The guides (gv, gh) are the desk's.
import { setVar } from '../style.js';
import { snap } from './geometry.js';

const box = (e) => {
  const r = e.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height };
};

export function dragging({ gv, gh, shown, obstacles, view, place, save, rearrange, can, hint }) {
  let drag = null;
  const guide = (g, at, side) => {
    g.classList.toggle('shown', at != null);
    if (at != null) {
    if (side === 'left')
    setVar(g, '--guide-x', `${at}px`); else
    setVar(g, '--guide-y', `${at}px`);
  }
  };
  function move() {
    const { w, dx, dy, cx, cy, shift } = drag;
    let x = cx - dx, y = cy - dy;
    if (shift) {
      const b = box(w.root), others = [...shown().filter((o) => o !== w).map((o) => o.root), ...obstacles()].map(box);
      const s = snap({ x, y, w: b.w, h: b.h }, others, view());
      [x, y] = [s.x, s.y];
      guide(gv, s.gx, 'left');
      guide(gh, s.gy, 'top');
    } else {
      guide(gv, null);
      guide(gh, null);
    }
    place(w, x, y);
  }
  function grab(w, grip, e) {
    if (e.button !== 0 || drag || !can(w))
      return;
    const b = box(w.root);
    drag = { w, id: e.pointerId, dx: e.clientX - b.x, dy: e.clientY - b.y, cx: e.clientX, cy: e.clientY, shift: e.shiftKey };
    try {
      grip.setPointerCapture(e.pointerId);
    } catch { /* not a live pointer (a synthetic event): moves still reach the grip */ }
    w.root.classList.add('dragging');
    hint();
  }
  function track(e) {
    if (drag?.id !== e.pointerId)
      return;
    Object.assign(drag, { cx: e.clientX, cy: e.clientY, shift: e.shiftKey });
    move();
  }
  function drop(e) {
    if (drag?.id !== e.pointerId)
      return;
    drag.w.root.classList.remove('dragging');
    guide(gv, null);
    guide(gh, null);
    const id = drag.w.id;
    drag = null;
    save(id); // the moved window is the user's before anything is placed
    rearrange();
  }
  const shift = (on) => (e) => {
    if (drag && e.key === 'Shift' && drag.shift !== on) {
    drag.shift = on;
    move();
  }
  };
  const down = shift(true), up = shift(false);
  window.addEventListener('keydown', down);
  window.addEventListener('keyup', up);
  return {
    grab, track, drop,
    busy: () => !!drag, // a layout asked while a window is dragged waits for the drop
    dispose() {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
    },
  };
}
