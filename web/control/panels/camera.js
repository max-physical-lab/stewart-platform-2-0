// The Camera panel (dark, the desk's), titled with the camera's model. On a real machine it is what the camera really sees (the
// hub's stream, livecam.js); on the sim and the emulator, which have no camera, what the camera under the cover would see (the
// model's view, eyeview.js). The host Balance detection is not drawn: no frame carries it (#188), so the panel has no per-frame
// update.
import { eyeView } from '../eyeview.js';
import { liveCam } from './livecam.js';
import { el } from 'hwc/control/ui.js';

// kind: hello.kind (sim | emu | real); hello(kind): a line moved to another machine (hubswitch.js) shows that machine's picture. Each
// picture is made once, on the first machine of its kind (a model view adds a render pass; the stream a slot only while shown)
export function cameraPanel(desk, app, kind) {
  const made = new Map(); // real? -> {view, node}
  const pictureOf = (k) => {
    const real = k === 'real';
    if (!made.has(real)) {
      const view = real ? liveCam() : eyeView(app);
      made.set(real, { view, node: real ? view.node : view.canvas });
    }
    return made.get(real);
  };
  let cur = pictureOf(kind);
  // drawn (or the stream held) only while it can be seen: open, and on screen (a phone's sheet scrolled past it, another
  // tab of it, hidden: a second render of the scene saved on every frame the model moves; a stream slot freed)
  // `seen` starts false: desk.add() sizes the panel at once, before the observer has said it is on screen
  let open = true, seen = false;
  const draw = () => cur.view.show(open && seen && !document.hidden); // a hidden browser tab holds no stream slot
  desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'm', 'l'], widths: { s: 220, m: 300, l: 440 },
    end: [el('span', { class: 'muted', 'data-min': 'm' }, `${app.rig.camera.model} `)],
    body: [cur.node], sized: (s) => {
      open = s !== 'c';
      draw();
    } }).root.classList.add('cam');
  const watch = new IntersectionObserver(([e]) => {
    seen = e.isIntersecting;
    draw();
  });
  watch.observe(cur.node);
  document.addEventListener('visibilitychange', draw);
  return {
    hello(k) {
      const next = pictureOf(k);
      if (next === cur)
        return;
      cur.view.show(false); // the old picture's stream slot is freed now
      watch.unobserve(cur.node);
      cur.node.replaceWith(next.node);
      cur = next;
      seen = false; // until the observer says the new picture is on screen
      watch.observe(cur.node);
    },
    overlay(est) {
      cur.view.overlay?.(est);
    },
  };
}
