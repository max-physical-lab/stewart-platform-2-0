// Pitcher card (every mode, folds to its title): the simulated world's hand
// on the ball — what a person does on the real machine: choose the ball (a
// new plant), drop one, flick it, push it, set it down, take it away. Sent
// to the live session as sim actions (host/live.py, link.js sim). It never
// drives the platform. The drop is aimed: point (within r of the center),
// height, sideways speed and direction, bounded by the host's envelope
// (hello.sim.drop: the drops the Monte Carlo verified, balance/montecarlo.py
// DROP); Random draws one uniformly over it. A host without an aimed drop
// gets a plain {action: 'drop'} (its own). Its face (control/main.js):
// configure, frame, failed.
import { button, buttons, el, foldable, note, select, slider, wide } from '../ui.js';

const RAD = Math.PI / 180;

// A drop drawn uniformly over the envelope {r_mm, height_mm: [lo, hi],
// v_max_mm_s} (rng() in [0, 1)).
export function randomDrop(env, rng = Math.random) {
  const { r_mm: R, height_mm: [lo, hi], v_max_mm_s: V } = env;
  const disc = (rmax) => {
    const a = 2 * Math.PI * rng(), r = rmax * Math.sqrt(rng());
    return [r * Math.cos(a), r * Math.sin(a)];
  };
  return { xy: disc(R), height: lo + (hi - lo) * rng(), v: disc(V) };
}

// Keep (x, y) within R: the axis being moved gives way.
export function clampDisc(xy, R, moved) {
  const other = 1 - moved;
  if (Math.hypot(...xy) <= R) return xy;
  const out = [...xy];
  out[moved] = Math.sign(xy[moved]) * Math.sqrt(Math.max(0, R * R - xy[other] ** 2));
  return out;
}

const round = (x, d = 1) => Math.round(x * 10 ** d) / 10 ** d;
const trunc = (x) => Math.trunc(x * 10) / 10; // to 0.1 toward 0: a value inside a disc stays inside
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const fit = (s, x) => { if (s.get() !== x) s.set(x); }; // a box typed past its range shows the value in effect

// sim(action, extra): a simulated-world action (link.js); onDrop(drop) when
// one is sent (the view follows it); onAim(drop {kind, xy, height, v} |
// null) as the aim changes (null: no aimed drop).
export function pitcherCard(sim, { onDrop = () => {}, onAim = () => {} } = {}) {
  const status = note();
  const kind = select('ball', [], '', (k) => { status.set(''); sim('kind', { kind: k }); aim(); });
  const rows = el('div', {}), random = el('span', {}), hint = el('p', { class: 'hint' });
  const act = (label, action, title) => Object.assign(button(label, () => { status.set(''); sim(action); }), { title });
  const root = foldable('card', 'Pitcher', 'stewart.pitcher', wide(), kind.root, rows,
    buttons(button('Drop', drop, true), random),
    buttons(act('Flick', 'flick', 'kick the ball sideways (400 mm/s)'),
      act('Push', 'push', 'a steady push on the ball for 0.5 s'),
      act('Place', 'place', 'set a ball down at the center'), act('Remove', 'remove', 'take the ball away')),
    hint, status.root);
  let shot = null; // the aim {xy, height, v}; null: the host drops where it likes

  function aim() { onAim(shot && { kind: kind.get(), ...shot }); }
  function drop() {
    status.set('');
    if (shot) sim('drop', { xy: shot.xy, height: shot.height, v: shot.v });
    else sim('drop');
    onDrop({ kind: kind.get(), ...shot });
  }

  // The aim's controls, on the envelope's ranges. Typed past its range, a
  // box's value in effect is the range's end at once (the sketch shows it)
  // and the box says so when the typing is done (change), not at every key.
  function aimControls(env) {
    const { r_mm: R, height_mm: [lo, hi], v_max_mm_s: V } = env;
    shot = { xy: [Math.min(30, R / 2), Math.min(20, R / 3)], height: (lo + hi) / 2, v: [0, 0] };
    let speed = 0, dir = 0; // dir exact (a random drop's), its slider rounded to the step
    const setV = () => { shot.v = [speed * Math.cos(dir * RAD), speed * Math.sin(dir * RAD)].map(trunc); aim(); };
    const xs = [0, 1].map((k) => {
      const s = slider({ label: 'xy'[k], unit: 'mm on the plate', min: -R, max: R, step: 1, value: shot.xy[k],
        onInput: (x) => { shot.xy[k] = x; shot.xy = clampDisc(shot.xy, R, k).map(trunc); aim(); },
        onChange: () => fit(s, shot.xy[k]) });
      return s;
    });
    const h = slider({ label: 'h', unit: 'mm above the plate', min: lo, max: hi, step: 1, value: shot.height,
      onInput: (x) => { shot.height = clamp(x, lo, hi); aim(); }, onChange: () => fit(h, shot.height) });
    const v = slider({ label: 'v', unit: 'mm/s sideways', min: 0, max: Math.floor(V), step: 10, value: 0,
      onInput: (x) => { speed = clamp(x, 0, Math.floor(V)); setV(); }, onChange: () => fit(v, round(speed)) });
    const d = slider({ label: 'dir', unit: 'deg from +x', min: 0, max: 355, step: 5, value: 0,
      onInput: (x) => { dir = ((x % 360) + 360) % 360; setV(); }, onChange: () => fit(d, round(dir)) });
    function set(t) {
      shot = { xy: t.xy.map(trunc), height: clamp(round(t.height), lo, hi), v: t.v.map(trunc) };
      speed = Math.hypot(...shot.v);
      dir = (Math.atan2(shot.v[1], shot.v[0]) / RAD + 360) % 360;
      xs.forEach((s, k) => s.set(shot.xy[k]));
      h.set(shot.height);
      v.set(round(speed));
      d.set(round(dir));
      aim();
    }
    rows.replaceChildren(...xs.map((s) => s.root), h.root, v.root, d.root);
    random.replaceChildren(button('Random', () => { set(randomDrop(env)); drop(); }));
  }

  return {
    root,
    // hello.sim: {balls, kind, drop?}; null on a real machine (the ball is put on by hand)
    configure(world) {
      shot = null;
      rows.replaceChildren();
      random.replaceChildren();
      status.set('');
      hint.textContent = '';
      if (world) {
        kind.options(world.balls.map((b) => [b, b === 'pingpong' ? 'ping-pong' : b]), world.kind);
        kind.set(world.kind);
        if (world.drop) aimControls(world.drop);
        const e = world.drop;
        hint.textContent = e
          ? `verified drops: within ${e.r_mm} mm, ${e.height_mm.join('–')} mm high, ≤ ${Math.floor(e.v_max_mm_s)} mm/s sideways`
          : 'this host drops the ball where it likes (no aimed drop)';
      } else status.set('a real machine: the ball is put on by hand', 'warn');
      for (const b of root.querySelectorAll('.fold button, .fold select, .fold input')) b.disabled = !world;
      aim();
    },
    frame(f) { if (f.sim && kind.get() !== f.sim.kind) kind.set(f.sim.kind); }, // chosen on another page
    failed: (msg) => status.set(msg, 'bad'),
  };
}
