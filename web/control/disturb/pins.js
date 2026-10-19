// A load that stays (held with Shift, looped with L) keeps its arrow in the scene (draw.js) and gets a small ✕ chip
// at the spot it acts, named in the shared words: pressing it ends that load (`undisturb` with its id). Chips are DOM
// over the canvas, moved when a frame or the camera does; nothing runs while there are none.
const STAYS = ['hold', 'sine', 'chirp']; // the shapes a hand leaves acting (host/kinds.py)

// v: viewer; loads: draw.js (anchor); send(msg): to the host; controls: the orbit's (the chips follow the camera)
export function makePins(v, loads, send, controls) {
  const { THREE } = v, canvas = v.renderer.domElement, chips = new Map(); // id@t0 -> {el, e, at}
  const layer = document.createElement('div');
  layer.className = 'gest-pins';
  canvas.parentElement.append(layer);
  const here = new THREE.Vector3();

  function place() {
    const r = canvas.getBoundingClientRect(), host = layer.getBoundingClientRect();
    for (const c of chips.values()) {
      here.copy(c.at).project(v.camera);
      const out = here.z > 1 || Math.abs(here.x) > 1.1 || Math.abs(here.y) > 1.1;
      c.el.hidden = out;
      c.el.style.left = `${r.left - host.left + (here.x + 1) / 2 * r.width}px`;
      c.el.style.top = `${r.top - host.top + (1 - here.y) / 2 * r.height - 18}px`;
    }
  }
  controls?.addEventListener('change', place);
  window.addEventListener('resize', place);

  return {
    place,
    // the frame's sim.disturb events and ball: chips for the loads that stay
    frame(d, ball) {
      const mine = (d?.events ?? []).filter((e) => e.live && STAYS.includes(e.shape));
      const keys = new Set(mine.map((e) => `${e.id}@${e.t0}`));
      for (const [k, c] of chips) if (!keys.has(k)) { c.el.remove(); chips.delete(k); }
      for (const e of mine) {
        const k = `${e.id}@${e.t0}`;
        let c = chips.get(k);
        if (!c) {
          const el = document.createElement('button');
          el.className = 'gest-pin';
          el.addEventListener('click', () => send({ type: 'sim', action: 'undisturb', id: e.id }));
          layer.append(el);
          chips.set(k, c = { el, e, at: null });
        }
        c.at = loads.anchor(e, ball);
        const text = `✕ ${e.say ?? e.label}`;
        if (c.el.textContent !== text) c.el.textContent = text;
        c.el.title = 'end this load';
      }
      if (chips.size) place();
    },
  };
}
