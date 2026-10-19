// Click a part of the model: a small popover at the pointer names it
// (catalog name, id, volume) and offers Isolate — that part alone, through
// Show (the System panel's), so the two never disagree — or Show all. The
// picked part glows while it is open. A drag (orbiting) or a second finger
// is not a click; ghosted and hidden parts are clicked through; a clear body
// (the acrylic plate, the cover) at its own opacity is a part like any
// other. Escape or a click on empty space closes. sync(): Show changed (the
// button follows).
import { BATCHED } from '../shared/batch.js';
import { button, el } from './ui.js';

const DRAG = 5; // px: pointer travel that makes a press a drag
const PICKABLE = 0.5; // opacity below which a part is clicked through, unless it is its own
const GLOW = 0.35; // emissive intensity of the picked part
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// show(pattern, label): what Show displays (inspect.js); shown(): its pattern.
export function attachPick(app, { show, shown }) {
  const { v, parts } = app, { THREE } = v;
  const canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  ray.layers.enable(BATCHED); // parts their batch draws are still parts (batch.js)
  let down = null, picked = null; // down: {x, y, id} of the press; picked: {mesh, emissive, intensity}

  const name = el('div', { class: 'name' }), meta = el('div', { class: 'muted' });
  const isolate = button('Isolate', () => toggle(), true);
  const card = el('div', { class: 'sys pick', hidden: '' }, name, meta, // about the view: a system popover
    el('div', { class: 'buttons' }, isolate, button('Close', () => close())));
  document.body.append(card);

  function glow(mesh) {
    if (picked) Object.assign(picked.mesh.material, { emissiveIntensity: picked.intensity }).emissive.copy(picked.emissive);
    picked = mesh && { mesh, emissive: mesh.material.emissive.clone(), intensity: mesh.material.emissiveIntensity };
    if (mesh) { mesh.material.emissive.set(token('--accent') || '#c80'); mesh.material.emissiveIntensity = GLOW; }
    v.render();
  }

  function close() {
    card.hidden = true;
    glow(null);
  }

  const pickable = (m) => m.material.opacity >= Math.min(PICKABLE, m.userData.opacity ?? 1);
  const visible = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };
  function hitAt(x, y) {
    const r = canvas.getBoundingClientRect();
    ndc.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.intersectObject(parts.root, true)
      .find((h) => h.object.isMesh && visible(h.object) && pickable(h.object))?.object;
  }

  function open(mesh, x, y) {
    const { name: full, id } = mesh.userData, entry = parts.parts.get(full).entry;
    name.textContent = full;
    meta.textContent = `id ${id} · ${(entry.volume / 1000).toFixed(2)} cm³`;
    glow(mesh); // picked = this part: the button below is for it
    sync();
    card.hidden = false;
    // beside the pointer, kept inside the window
    const w = card.offsetWidth, h = card.offsetHeight;
    card.style.left = `${Math.min(x + 12, window.innerWidth - w - 8)}px`;
    card.style.top = `${Math.min(y + 12, window.innerHeight - h - 8)}px`;
  }

  function toggle() {
    const full = picked?.mesh.userData.name;
    if (!full) return;
    if (shown() === full) show('**');
    else show(full, full.slice(full.lastIndexOf('/') + 1));
  }

  function sync() {
    if (picked) isolate.textContent = shown() === picked.mesh.userData.name ? 'Show all' : 'Isolate';
  }

  // a second pointer (pinch) cancels the press of the first
  canvas.addEventListener('pointerdown', (e) => {
    down = e.isPrimary && e.button === 0 ? { x: e.clientX, y: e.clientY, id: e.pointerId } : null;
  });
  canvas.addEventListener('pointercancel', () => { down = null; });
  canvas.addEventListener('pointermove', (e) => { // travelled once: a drag, even if it comes back
    if (down && e.pointerId === down.id && Math.hypot(e.clientX - down.x, e.clientY - down.y) > DRAG) down = null;
  });
  canvas.addEventListener('pointerup', (e) => {
    const d = down;
    down = null; // a press ends here: a release after a press elsewhere is no click
    if (!d || e.pointerId !== d.id || Math.hypot(e.clientX - d.x, e.clientY - d.y) > DRAG) return;
    const mesh = hitAt(e.clientX, e.clientY);
    if (mesh) open(mesh, e.clientX, e.clientY);
    else close();
  });
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
  return { close, sync };
}
