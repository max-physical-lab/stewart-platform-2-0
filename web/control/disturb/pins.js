// A load that stays (held with Hold or Shift, looped with Sine, a weight set down) keeps its arrow in the scene (draw.js)
// and gets a small ✕ chip at the spot it acts, named in the shared words: pressing it ends that load (`undisturb` with
// its id). Chips are DOM over the canvas, moved when a frame or the camera does; nothing runs while there are none.

import { setVar } from '../style.js';
import { button, el } from '../ui.js';
import { cmd } from '../proto/cmd.js';

// v: viewer; loads: draw.js (anchor, onTop); send(msg): to the host; controls: the orbit's (the chips follow the camera);
// onRefused(r): the host's refusal of a chip's undisturb, where the Disturb card shows it (refusals are never thrown here)
export function makePins(v, loads, send, controls, onRefused) {
  const { THREE } = v, canvas = v.renderer.domElement, chips = new Map(); // id@t0 -> {el, e, at}
  const layer = el('div', { class: 'gest-pins' });
  canvas.parentElement.append(layer);
  const here = new THREE.Vector3();
  const onResize = () => place();
  const onChange = () => place();

  function place() {
    const r = canvas.getBoundingClientRect(), host = layer.getBoundingClientRect();
    for (const c of chips.values()) {
      here.copy(c.at).project(v.camera);
      const out = here.z > 1 || Math.abs(here.x) > 1.1 || Math.abs(here.y) > 1.1;
      c.el.hidden = out;
      setVar(c.el, '--pin-x', `${r.left - host.left + (here.x + 1) / 2 * r.width}px`);
      setVar(c.el, '--pin-y', `${r.top - host.top + (1 - here.y) / 2 * r.height - 18}px`);
    }
  }
  controls?.addEventListener('change', onChange);
  window.addEventListener('resize', onResize);

  let stayShapes = []; // the shapes a hand leaves acting: hello.sim.disturb.dock.stays (host/world/recipes.py STAYS)
  const stays = (e) => e.kind === 'weight' || stayShapes.includes(e.shape); // a weight stays too (its id ends it)

  return {
    place,
    // hello.sim.disturb.dock (the host's shapes that stay)
    hello(dock) { stayShapes = dock?.stays ?? []; },
    // the frame's sim.disturb events and ball: chips for the loads that stay
    frame(d, ball) {
      const mine = (d?.events ?? []).filter((e) => e.live && stays(e));
      const keys = new Set(mine.map((e) => `${e.id}@${e.t0}`));
      for (const [k, c] of chips) if (!keys.has(k)) { c.el.remove(); chips.delete(k); }
      for (const e of mine) {
        const k = `${e.id}@${e.t0}`;
        let c = chips.get(k);
        if (!c) {
          const chip = button('✕', () => cmd.run(send, 'sim', 'undisturb', { id: e.id }, onRefused), { shape: 'pill',
            attrs: { class: 'gest-pin', 'aria-label': `End ${e.say ?? e.label}` } });
          layer.append(chip);
          chips.set(k, c = { el: chip, e, at: null });
        }
        c.at = e.kind === 'weight' ? loads.onTop(e.at) : loads.anchor(e, ball);
        const text = `✕ ${(e.say ?? e.label).split(' @')[0]}`;
        if (c.el.textContent !== text) c.el.textContent = text;
      }
      if (chips.size) place();
    },
    // the chips and their listeners go (the view was rebuilt)
    dispose() {
      controls?.removeEventListener('change', onChange);
      window.removeEventListener('resize', onResize);
      layer.remove();
      chips.clear();
    },
  };
}
