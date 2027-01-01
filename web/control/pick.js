// Click a part of the model: a small popover at the pointer names it
// (catalog name, id, volume) and offers Isolate — that part alone, through
// Show (the System panel's), so the two never disagree — or Show all. The
// picked part glows while it is open. A drag (orbiting) or a second finger
// is not a click; ghosted and hidden parts are clicked through; a clear body
// (the acrylic plate, the cover) at its own opacity is a part like any
// other. Escape or a click on empty space closes. sync(): Show changed (the
// button follows).
import { setVar } from 'hwc/control/style.js';
import { token } from 'hwc/shared/tokens.js';
import { ESC, onEscape } from 'hwc/control/pointer.js';
import { pointRay, visible } from './ray.js';
import { button, el, num } from 'hwc/control/ui.js';

const PICKABLE = 0.5; // opacity below which a part is clicked through, unless it is its own
const GLOW = 0.35; // emissive intensity of the picked part

// show(pattern, label): what Show displays (showparts.js); shown(): its pattern.
export function attachPick(app, router, { show, shown }) {
  const { v, parts } = app;
  const picker = pointRay(v); // batched parts are hit too (batch.js)
  let picked = null; // {mesh, emissive, intensity}

  const name = el('div', { class: 'name' }), meta = el('div', { class: 'muted' });
  const isolate = button('Isolate', () => toggle(), { variant: 'primary' });
  const card = el('div', { class: 'sys pick', hidden: '' }, name, meta, // about the view: a system popover
    el('div', { class: 'buttons' }, isolate, button('Close', () => close())));
  document.body.append(card);

  function glow(mesh) {
    if (picked)
      Object.assign(picked.mesh.material, { emissiveIntensity: picked.intensity }).emissive.copy(picked.emissive);
    picked = mesh && { mesh, emissive: mesh.material.emissive.clone(), intensity: mesh.material.emissiveIntensity };
    if (mesh) {
      mesh.material.emissive.set(token('--accent'));
      mesh.material.emissiveIntensity = GLOW;
    }
    v.render();
  }

  function close() {
    card.hidden = true;
    glow(null);
  }

  const pickable = (m) => m.material.opacity >= Math.min(PICKABLE, m.userData.opacity ?? 1);
  function hitAt(x, y) {
    return picker.aim(x, y).intersectObject(parts.root, true)
      .find((h) => h.object.isMesh && visible(h.object) && pickable(h.object))?.object;
  }

  function open(mesh, x, y) {
    const { name: full, id } = mesh.userData, entry = parts.parts.get(full).entry;
    name.textContent = full;
    meta.textContent = `id ${id} · ${num(entry.volume / 1000, 2)} cm³`;
    glow(mesh); // picked = this part: the button below is for it
    sync();
    card.hidden = false;
    // beside the pointer, kept inside the window
    const w = card.offsetWidth, h = card.offsetHeight;
    setVar(card, '--pick-x', `${Math.min(x + 12, window.innerWidth - w - 8)}px`);
    setVar(card, '--pick-y', `${Math.min(y + 12, window.innerHeight - h - 8)}px`);
  }

  function toggle() {
    const full = picked?.mesh.userData.name;
    if (!full)
      return;
    if (shown() === full)
      show('**');
    else show(full, full.slice(full.lastIndexOf('/') + 1));
  }

  function sync() {
    if (picked)
      isolate.textContent = shown() === picked.mesh.userData.name ? 'Show all' : 'Isolate';
  }

  router.tap((e) => { // a press nobody owned that did not travel (pointer.js)
    const mesh = hitAt(e.clientX, e.clientY);
    if (mesh)
      open(mesh, e.clientX, e.clientY);
    else close();
  });
  onEscape(() => {
    close();
    return false;
  }, ESC.dismiss);
  return { close, sync };
}
