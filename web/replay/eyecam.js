// The replay page's live camera window: the camera's picture (eyeview.js)
// in a floating dark panel (look/kinds.css .floating: a grip in its title, a
// higher lift than the docked ones): drag it by its title, collapse it to
// the title, widen it from its corner, try another lens with the FOV slider
// ("spec" goes back to the lens). Where it is, its width, FOV and whether it
// is open are remembered in this browser (a convenience: it works without).
// The control page puts the same picture in a window of its desk instead
// (panels/camera.js).
import { eyeView } from '../control/eyeview.js';
import { el, settled, shut } from '../control/ui.js';

const KEY = 'stewart.eyecam';
const MARGIN = 8; // px: the panel stays this far inside the window
const DEFAULT_W = 320; // px: the camera window's width when no --dock-w is defined (eyeview.js sizes as at it)

// The width the window opens at: --dock-w (a CSS length, px) when defined, else DEFAULT_W.
export function dockWidth(raw) {
  const w = parseFloat(raw);
  return Number.isFinite(w) ? w : DEFAULT_W;
}

// Where the window starts: where the user left it (remembered, all of it wins); on a first view (and on a phone), collapsed
// in the bottom left corner. The model is centred between the docks, so the top-left corner it used to open at covered it.
export function firstPlace(saved, innerHeight) {
  return Object.keys(saved).length ? {} : { x: 12, y: innerHeight, open: false };
}

function recall() {
  try { return JSON.parse(localStorage.getItem(KEY)) ?? {}; } catch { return {}; }
}
function remember(state) {
  try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* private window: forget */ }
}

export function eyeCam(app) {
  const cam = app.rig.camera;
  const [rw, rh] = cam.resolution;
  // its width: the dock's (--dock-w, look/tokens.css) or the default; the user's own (recalled) wins below
  const dock = getComputedStyle(document.documentElement).getPropertyValue('--dock-w');
  const saved = recall();
  const state = { x: 288, y: 56, w: dockWidth(dock), open: true, fov: cam.fov_deg,
    ...firstPlace(saved, window.innerHeight), ...saved };
  const eye = eyeView(app, { onFov: (d) => { state.fov = d; remember(state); } });
  const toggle = el('button', { class: 'btn', title: 'collapse / expand' }, '−');
  const title = el('h2', { title: 'drag to move' }, el('span', {}, 'Camera ', el('small', {}, cam.model)),
    el('span', { class: 'grip', 'aria-hidden': 'true' }), toggle);
  const view = el('div', { class: 'eyecam-view', title: 'drag the corner to resize' }, eye.canvas, eye.fov,
    el('p', {}, `${rw}×${rh} · lens ${cam.fov_deg}° ${cam.fov_axis} · pinhole, no refraction`));
  // folds both ways to its title (look/components.css .fold.x); the view keeps its size meanwhile
  const body = el('div', { class: 'fold x' }, el('div', {}, view));
  const root = el('section', { class: 'panel eyecam floating' }, title, body);
  document.body.append(root);
  if (state.w) view.style.width = `${state.w}px`;
  const place = () => { // inside the window, also after it shrank
    state.x = Math.max(MARGIN, Math.min(state.x, window.innerWidth - root.offsetWidth - MARGIN));
    state.y = Math.max(MARGIN, Math.min(state.y, window.innerHeight - root.offsetHeight - MARGIN));
    root.style.left = `${state.x}px`;
    root.style.top = `${state.y}px`;
  };

  function open(on) {
    state.open = on;
    shut(body, !on);
    toggle.textContent = on ? '−' : '+';
    remember(state);
    eye.show(on); // drawn before it unfolds
  }
  toggle.addEventListener('click', () => open(!state.open));
  const sizing = new ResizeObserver(place);
  sizing.observe(root); // kept inside the window as it unfolds
  window.addEventListener('resize', place);

  // drag by the title (not its button); pointer capture keeps the drag when the pointer outruns the panel
  let grab = null; // one pointer drags; a second finger is ignored
  title.addEventListener('pointerdown', (e) => {
    if (grab || e.button !== 0 || e.target.closest('button')) return;
    grab = { id: e.pointerId, dx: e.clientX - state.x, dy: e.clientY - state.y };
    title.setPointerCapture(e.pointerId);
    root.classList.add('dragging');
  });
  title.addEventListener('pointermove', (e) => {
    if (grab?.id !== e.pointerId) return;
    state.x = e.clientX - grab.dx;
    state.y = e.clientY - grab.dy;
    place();
  });
  const drop = (e) => {
    if (grab?.id !== e.pointerId) return;
    grab = null;
    root.classList.remove('dragging');
    remember(state);
  };
  title.addEventListener('pointerup', drop);
  title.addEventListener('pointercancel', drop);
  const corner = new ResizeObserver(() => {
    // the user's width (the corner handle writes it); a narrow window only clamps it (CSS max-width)
    const w = parseFloat(view.style.width);
    if (w && w !== state.w) { state.w = w; remember(state); }
    place();
  });
  corner.observe(view);

  eye.setFov(+state.fov);
  settled(() => open(state.open)); // the remembered state, without its animation
  return { root, open, setFov: eye.setFov, mark: eye.mark,
    dispose() { // its observers and the window's listener go, and the window with them
      sizing.disconnect();
      corner.disconnect();
      window.removeEventListener('resize', place);
      root.remove();
    } };
}
