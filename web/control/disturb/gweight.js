// The weight icon: drag it from the Disturb dock onto the plate and let go — a weight stands there. Its mass is set by
// the wheel while dragging or by the ± buttons (touch too), and the last one set is kept for the session. A command
// (`kind: mass`: host/world/primitive.py); the page only turns a drop into a place. The weight stays until its ✕ (pins.js).
import { ESC, onEscape } from '../pointer.js';
import { weightMsg } from './gtarget.js';

const KG = { min: 0.01, max: 1 }; // the mass's range (kg)
export const wheeled = (kg, dy) => +Math.min(KG.max, Math.max(KG.min, kg * (dy < 0 ? 1.15 : 1 / 1.15))).toPrecision(2);

let kept = 0.2; // the session's: the mass last set (kg)

// icon: the dock's cell; picker: gpick.js (plateXY); radius: the plate's (mm); hud: ghud.js; ctx: {send, enabled()}.
// -> {cancel, dispose}: dispose removes every listener and the element it added (AbortController)
export function attachWeight(icon, picker, radius, hud, ctx) {
  const ac = new AbortController(), opt = { signal: ac.signal };
  let drag = null; // {id, kg}
  const ghost = document.createElement('div');
  ghost.className = 'gest-tip';
  ghost.hidden = true;
  ghost.append(Object.assign(document.createElement('span'), { className: 'ic' }), document.createElement('span'));
  document.body.append(ghost);
  const step = document.createElement('span'); // the ± row: its own pointer, not the drag's
  step.className = 'g-step';
  const kgText = document.createElement('span');
  kgText.className = 'g-kg';
  const button = (label, name, dy) => Object.assign(document.createElement('button'), { className: 'g-pm', textContent: label,
    title: `${name} the weight`, onclick: () => { kept = wheeled(kept, dy); kgText.textContent = `${kept} kg`; } });
  const minus = button('−', 'Lighter', 1), plus = button('+', 'Heavier', -1);
  step.append(minus, kgText, plus);
  kgText.textContent = `${kept} kg`;
  step.addEventListener('pointerdown', (e) => e.stopPropagation());
  icon.after(step); // a sibling: the cell itself is a button

  const spot = (e) => { const p = picker.plateXY(e); return p && Math.hypot(...p.xy) <= radius ? p : null; };
  function show(e) {
    const on = spot(e);
    ghost.children[0].textContent = '⚖';
    ghost.children[1].textContent = `${drag.kg} kg`;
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
    if (e.target.closest?.('.g-step') || !e.isPrimary || e.button !== 0 || !ctx.enabled()) return;
    drag = { id: e.pointerId, kg: kept };
    try { icon.setPointerCapture(e.pointerId); } catch { /* a pointer the browser does not hold (synthetic) */ }
    e.preventDefault();
    show(e);
  }, opt);
  icon.addEventListener('pointermove', (e) => { if (drag && e.pointerId === drag.id) show(e); }, opt);
  icon.addEventListener('wheel', (e) => {
    if (!drag) return;
    e.preventDefault();
    drag.kg = wheeled(drag.kg, e.deltaY);
    show(e);
  }, { passive: false, signal: ac.signal });
  icon.addEventListener('pointerup', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const on = spot(e);
    kept = drag.kg;
    kgText.textContent = `${kept} kg`;
    end();
    if (on) ctx.send(weightMsg(on.xy, kept));
  }, opt);
  icon.addEventListener('pointercancel', end, opt);
  const offEscape = onEscape(() => { if (drag) end(); return false; }, ESC.dismiss);
  return { cancel: end, dispose() { offEscape(); ac.abort(); ghost.remove(); step.remove(); } };
}
