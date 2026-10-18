// The Camera panel (dark, the desk's): what the camera under the cover sees
// (eyeview.js), the host's detection over it in Balance. Small and medium:
// the picture; large: and its FOV slider. The title says the camera's model
// and how old the host's last frame of it is (Balance); collapsed, whether
// the ball is seen. The FOV is remembered in this browser (a convenience).
import { eyeView } from '../eyeview.js';
import { num } from '../readout.js';
import { el } from '../ui.js';

const KEY = 'stewart.camera.fov';
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

export function cameraPanel(desk, app) {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(KEY)); } catch { /* private window */ }
  const eye = eyeView(app, { onFov: (d) => { try { localStorage.setItem(KEY, JSON.stringify(d)); } catch { /* forget */ } } });
  const age = el('span', {}, ''), mini = el('span', { class: 'mini', 'data-c': 'only' }, '–');
  const fov = el('div', { 'data-only': 'l' }, eye.fov);
  // drawn only while it can be seen: open, and on screen (a phone's sheet scrolled past it, another
  // tab of it, hidden: a second render of the scene saved on every frame the model moves)
  let open = true, seen = true;
  const draw = () => eye.show(open && seen);
  const w = desk.add({ id: 'camera', kind: 'panel', title: 'Camera', sizes: ['s', 'm', 'l'], widths: { s: 220, m: 300, l: 440 },
    end: [mini, el('span', { class: 'muted', 'data-min': 'm' }, `${eye.spec.model} `, age)],
    body: [eye.canvas, fov], sized: (s) => { open = s !== 'c'; draw(); } });
  w.root.classList.add('cam');
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; draw(); }).observe(eye.canvas);
  eye.setFov(Number.isFinite(saved) ? saved : eye.spec.fov_deg);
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
