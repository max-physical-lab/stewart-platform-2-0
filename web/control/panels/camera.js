// The Camera panel (dark, the desk's): what the camera under the cover sees
// (eyeview.js), the host's detection over it in Balance. The title says the camera's model
// and how old the host's last frame of it is (Balance); collapsed, whether
// the ball is seen.
import { eyeView } from '../eyeview.js';
import { num } from 'hwc/ui/format.js';
import { el, put } from '../ui.js';

export function cameraPanel(desk, app) {
  const eye = eyeView(app);
  const age = el('span', {}, ''), mini = el('span', { class: 'mini', 'data-c': 'only' }, '–');
  // drawn only while it can be seen: open, and on screen (a phone's sheet scrolled past it, another
  // tab of it, hidden: a second render of the scene saved on every frame the model moves)
  let open = true, seen = true;
  const draw = () => eye.show(open && seen);
  const w = desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'm', 'l'], widths: { s: 220, m: 300, l: 440 },
    end: [mini, el('span', { class: 'muted', 'data-min': 'm' }, `${eye.spec.model} `, age)],
    body: [eye.canvas], sized: (s) => { open = s !== 'c'; draw(); } });
  w.root.classList.add('cam');
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; draw(); }).observe(eye.canvas);
  return {
    // frame host: its cam {t, px | null} (Balance) | undefined, and its clock t
    update(host) {
      const c = host.cam;
      eye.mark(c ? c.px ?? null : undefined); // no mark: a host that does not say, or no frame yet
      put(age, c ? `· ${num(1e3 * (host.t - c.t), 0)} ms` : '');
      put(mini, c === undefined ? 'live' : !c ? 'no frame' : c.px ? `ball · ${num(1e3 * (host.t - c.t), 0)} ms` : 'not seen');
    },
  };
}
