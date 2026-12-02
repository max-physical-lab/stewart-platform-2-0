// The Camera panel (dark, the desk's): what the camera under the cover sees (eyeview.js), titled with the camera's model.
// The host Balance detection is not drawn: no frame carries it (#188), so the panel has no per-frame
// update; the picture is the scene as the camera sees it.
import { eyeView } from '../eyeview.js';
import { el } from '../ui.js';

export function cameraPanel(desk, app) {
  const eye = eyeView(app);
  // drawn only while it can be seen: open, and on screen (a phone's sheet scrolled past it, another
  // tab of it, hidden: a second render of the scene saved on every frame the model moves)
  let open = true, seen = true;
  const draw = () => eye.show(open && seen);
  desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'm', 'l'], widths: { s: 220, m: 300, l: 440 },
    end: [el('span', { class: 'muted', 'data-min': 'm' }, `${eye.spec.model} `)],
    body: [eye.canvas], sized: (s) => { open = s !== 'c'; draw(); } }).root.classList.add('cam');
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; draw(); }).observe(eye.canvas);
}
