// The weight icon: drag it from the Disturb dock onto the plate and let go — a weight stands there. Its mass is set by
// the wheel while dragging or by the ± buttons (touch too), and the last one set is kept for the session. A command
// (`kind: mass`: host/world/primitive.py); the page only turns a drop into a place. The weight stays until its ✕ (pins.js).
import { setVar } from '../style.js';
import { ESC, onEscape } from '../pointer.js';
import { button, el, lockNode, put } from '../ui.js';
import { weightMsg } from './gtarget.js';
import { sendBuilt } from './gmodel.js';
import { sigValue } from '../units.js';

const KG = { min: 0.01, max: 1 }; // the mass's range (kg)
export const wheeled = (kg, dy) => sigValue(Math.min(KG.max, Math.max(KG.min, kg * (dy < 0 ? 1.15 : 1 / 1.15))), 2);

const session = { kept: 0.2 }; // the session's: the mass last set (kg)

// icon: the dock's cell; picker: gpick.js (plateXY); radius: the plate's (mm); hud: ghud.js; ctx: {send, enabled(), host} (host: the
// element the ± row goes in: the dock's tile wrapper, outside the tiles' group).
// -> {cancel, dispose}: dispose removes every listener and the element it added (AbortController)
export function attachWeight(icon, picker, radius, hud, ctx) {
  const ac = new AbortController(), opt = { signal: ac.signal };
  let drag = null; // {id, kg}
  const ghost = el('div', { class: 'gest-tip', hidden: true }, el('span', { class: 'ic' }), el('span'));
  document.body.append(ghost);
  const step = el('span', { class: 'g-step' }); // the ± row: its own pointer, not the drag's
  const kgText = el('span', { class: 'g-kg' }, `${session.kept} kg`);
  const pm = (label, name, dy) => button(label, () => { session.kept = wheeled(session.kept, dy); put(kgText, `${session.kept} kg`); },
    { variant: 'quiet', title: `${name} the weight`, attrs: { class: 'g-pm', 'aria-label': `${name} weight` } });
  const minus = pm('−', 'Lighter', 1), plus = pm('+', 'Heavier', -1);
  step.append(minus, kgText, plus);
  step.addEventListener('pointerdown', (e) => e.stopPropagation());
  ctx.host.append(step); // the spare cell of the tiles (the .g-tiles wrapper), not in the group

  const spot = (e) => { const p = picker.plateXY(e); return p && Math.hypot(...p.xy) <= radius ? p : null; };
  function show(e) {
    const on = spot(e);
    ghost.children[0].textContent = '⚖';
    ghost.children[1].textContent = `${drag.kg} kg`;
    setVar(ghost, '--tip-x', `${e.clientX + 16}px`);
    setVar(ghost, '--tip-y', `${e.clientY + 16}px`);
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
    drag = { id: e.pointerId, kg: session.kept };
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
    session.kept = drag.kg;
    put(kgText, `${session.kept} kg`);
    end();
    if (on) sendBuilt(() => weightMsg(on.xy, session.kept), ctx.send, ctx.failed);
  }, opt);
  icon.addEventListener('pointercancel', end, opt);
  const offEscape = onEscape(() => { if (drag) end(); return false; }, ESC.dismiss);
  // the ± keys wait with the dock's reason (guia.js gate): a lock is the kit's, its reason the title (Drag, paused). They relock only on a pause and a
  // tool change (guia.js gate() runs there): they edit a local value and send nothing, so a link drop does not lock them by design
  return { cancel: end, lock: (why) => { lockNode(minus, why); lockNode(plus, why); }, dispose() { offEscape(); ac.abort(); ghost.remove(); step.remove(); } };
}
