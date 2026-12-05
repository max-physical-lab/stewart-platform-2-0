// The Camera panel (dark, the desk's), titled with the camera's model. On a real machine it is what the camera really sees (the
// hub's stream, livecam.js); on the sim and the emulator, which have no camera, what the camera under the cover would see (the
// model's view, eyeview.js). The host Balance detection is not drawn: no frame carries it (#188), so the panel has no per-frame
// update.
import { eyeView } from '../eyeview.js';
import { liveCam } from './livecam.js';
import { el } from '../ui.js';

// kind: hello.kind (sim | emu | real), fixed for the page (another hub is another page)
export function cameraPanel(desk, app, kind) {
  const real = kind === 'real';
  const view = real ? liveCam() : eyeView(app), picture = real ? view.node : view.canvas;
  // drawn (or the stream held) only while it can be seen: open, and on screen (a phone's sheet scrolled past it, another
  // tab of it, hidden: a second render of the scene saved on every frame the model moves; a stream slot freed)
  // `seen` starts false: desk.add() sizes the panel at once, before the observer has said it is on screen
  let open = true, seen = false;
  const draw = () => view.show(open && seen && !document.hidden); // a hidden browser tab holds no stream slot
  desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'm', 'l'], widths: { s: 220, m: 300, l: 440 },
    end: [el('span', { class: 'muted', 'data-min': 'm' }, `${app.rig.camera.model} `)],
    body: [picture], sized: (s) => { open = s !== 'c'; draw(); } }).root.classList.add('cam');
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; draw(); }).observe(picture);
  document.addEventListener('visibilitychange', draw);
}
