// The weight icon: drag it from the Disturb card onto the plate and let go — a weight stands there; the wheel while
// dragging sets its mass. A command (`kind: mass`: host/primitive.py); the page only turns a drop into a place.
import { weightMsg } from './gtarget.js';

export const KG = { min: 0.01, max: 1 }; // the wheel's range (kg)
export const wheeled = (kg, dy) => +Math.min(KG.max, Math.max(KG.min, kg * (dy < 0 ? 1.15 : 1 / 1.15))).toPrecision(2);

// icon: the card's element; picker: gpick.js (plateXY); radius: the plate's (mm); hud: ghud.js; ctx: {send, enabled()}
export function attachWeight(icon, picker, radius, hud, ctx) {
  let drag = null; // {id, kg, ghost}
  const ghost = document.createElement('div');
  ghost.className = 'gest-tip';
  ghost.hidden = true;
  ghost.append(Object.assign(document.createElement('span'), { className: 'ic' }), document.createElement('span'));
  document.body.append(ghost);
  const spot = (e) => { const p = picker.plateXY(e); return p && Math.hypot(...p.xy) <= radius ? p : null; };
  function show(e) {
    const on = spot(e), kg = drag.kg;
    ghost.children[0].textContent = '⚖';
    ghost.children[1].textContent = `${kg} kg`;
    ghost.style.left = `${e.clientX + 16}px`;
    ghost.style.top = `${e.clientY + 16}px`;
    ghost.hidden = false;
    hud.hover(on ? 'plate' : null);
  }
  function end() {
    drag = null;
    ghost.hidden = true;
    hud.hover(null);
  }
  icon.addEventListener('pointerdown', (e) => {
    if (!e.isPrimary || e.button !== 0 || !ctx.enabled()) return;
    drag = { id: e.pointerId, kg: 0.2 };
    try { icon.setPointerCapture(e.pointerId); } catch { /* a pointer the browser does not hold (synthetic) */ }
    e.preventDefault();
    show(e);
  });
  icon.addEventListener('pointermove', (e) => { if (drag && e.pointerId === drag.id) show(e); });
  icon.addEventListener('wheel', (e) => {
    if (!drag) return;
    e.preventDefault();
    drag.kg = wheeled(drag.kg, e.deltaY);
    show(e);
  }, { passive: false });
  icon.addEventListener('pointerup', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const on = spot(e), kg = drag.kg;
    end();
    if (on) ctx.send(weightMsg(on.xy, kg));
  });
  icon.addEventListener('pointercancel', end);
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && drag) end(); });
  return { cancel: end };
}
