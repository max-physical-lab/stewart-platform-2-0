// Click a part of the model: a small card at the pointer names it (catalog
// name, id, volume) and offers Isolate — that part alone, through the Show
// card, so the two never disagree — or Show all. The picked part glows while
// its card is open. A drag (orbiting) is not a click; ghosted (see-through)
// and hidden parts are clicked through. Escape or a click on empty space closes.
import { button, el } from './ui.js';

const DRAG = 5; // px: pointer travel that makes a press a drag
const PICKABLE = 0.5; // opacity below which a part is clicked through
const GLOW = 0.35; // emissive intensity of the picked part
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// show(pattern, label): what the Show card displays (inspect.js); shown(): its pattern.
export function attachPick(app, { show, shown }) {
  const { v, parts } = app, { THREE } = v;
  const canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  let down = null, picked = null; // picked: {mesh, emissive, intensity}

  const name = el('div', { class: 'name' }), meta = el('div', { class: 'muted' });
  const isolate = button('Isolate', () => toggle(), true);
  const card = el('div', { class: 'card pick', hidden: '' }, name, meta,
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

  const visible = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };
  function hitAt(x, y) {
    const r = canvas.getBoundingClientRect();
    ndc.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.intersectObject(parts.root, true)
      .find((h) => h.object.isMesh && visible(h.object) && h.object.material.opacity >= PICKABLE)?.object;
  }

  function open(mesh, x, y) {
    const { name: full, id } = mesh.userData, entry = parts.parts.get(full).entry;
    name.textContent = full;
    meta.textContent = `id ${id} · ${(entry.volume / 1000).toFixed(2)} cm³`;
    isolate.textContent = shown() === full ? 'Show all' : 'Isolate';
    card.hidden = false;
    // beside the pointer, kept inside the window
    const w = card.offsetWidth, h = card.offsetHeight;
    card.style.left = `${Math.min(x + 12, window.innerWidth - w - 8)}px`;
    card.style.top = `${Math.min(y + 12, window.innerHeight - h - 8)}px`;
    glow(mesh);
  }

  function toggle() {
    const full = picked?.mesh.userData.name;
    if (!full) return;
    if (shown() === full) show('**');
    else show(full, full.slice(full.lastIndexOf('/') + 1));
    isolate.textContent = shown() === full ? 'Show all' : 'Isolate';
  }

  canvas.addEventListener('pointerdown', (e) => { down = e.button === 0 ? [e.clientX, e.clientY] : null; });
  canvas.addEventListener('pointerup', (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > DRAG) return;
    const mesh = hitAt(e.clientX, e.clientY);
    if (mesh) open(mesh, e.clientX, e.clientY);
    else close();
  });
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
  return { close };
}
