// Pitcher card (Catch mode): what a hand does to the ball on the real
// machine, sent to the live session as sim actions (host/live.py):
// {type: 'sim', action: drop | flick | push | place | remove | kind, ...}.
// It never drives the platform (the host's balancer does): it sets the
// disturbance. The drop is aimed: point (within r of the center), height,
// sideways speed and direction, bounded by the host's envelope (hello.sim
// .drop: the drops the Monte Carlo verified, balance/montecarlo.py DROP);
// Random draws one uniformly over it. A host without an aimed drop gets a
// plain {action: 'drop'} (its own). No transport here: sim(action, extra)
// (control/link.js). The same face as the Balance card it replaces:
// configure(hello.sim | null), failed(msg), cancel().
import { button, buttons, el, foldable, note, select, slider } from '../ui.js';

const RAD = Math.PI / 180;

// A drop drawn uniformly over the envelope {r_mm, height_mm: [lo, hi],
// v_max_mm_s} (rng() in [0, 1)). The discs shrink by the 0.1 the card
// truncates to, so a shown drop stays inside.
export function randomDrop(env, rng = Math.random) {
  const { r_mm: R, height_mm: [lo, hi], v_max_mm_s: V } = env;
  const disc = (rmax) => {
    const a = 2 * Math.PI * rng(), r = (rmax - 0.1) * Math.sqrt(rng());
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

// sim(action, extra) to the live session; onDrop(drop) when one is sent
// (the view follows it); onAim(drop {kind, xy, height, v} | null) as the
// aim changes (null: no aimed drop).
export function pitcherCard(sim, { onDrop = () => {}, onAim = () => {} } = {}) {
  const body = el('div', {});
  const root = foldable('card', 'Pitcher', 'stewart.pitcher', true, body);
  const status = note();
  let kind = null, shot = null, aimed = null;
  const current = () => ({ kind: kind.get(), ...shot });
  const aim = () => onAim(aimed && current());
  const act = (action, title) => Object.assign(button(action[0].toUpperCase() + action.slice(1), () => sim(action)), { title });

  function drop() {
    const d = aimed ? current() : { kind: kind.get() };
    if (aimed) sim('drop', { xy: d.xy, height: d.height, v: d.v });
    else sim('drop');
    onDrop(d);
  }

  // The aim's controls, on the envelope's ranges. Typed past its range, a
  // box's value in effect is the range's end at once (the sketch shows it)
  // and the box says so when the typing is done (change), not at every key.
  function aimControls(env) {
    const { r_mm: R, height_mm: [lo, hi], v_max_mm_s: V } = env;
    shot = { xy: [Math.min(30, R / 2), Math.min(20, R / 3)], height: (lo + hi) / 2, v: [0, 0] };
    let speed = 0, dir = 0; // dir exact (a random drop's), its slider rounded to the step
    const setV = () => { shot.v = [speed * Math.cos(dir * RAD), speed * Math.sin(dir * RAD)].map(trunc); aim(); };
    const fit = (s, value) => () => { if (s.get() !== value()) s.set(value()); };
    const axis = (k) => {
      const s = slider({ label: 'xy'[k], unit: 'mm on the plate', min: -R, max: R, step: 1, value: shot.xy[k],
        onInput: (x) => { shot.xy[k] = x; shot.xy = clampDisc(shot.xy, R, k).map(trunc); aim(); },
        onChange: () => fit(s, () => shot.xy[k])() });
      return s;
    };
    const xs = [axis(0), axis(1)];
    const h = slider({ label: 'h', unit: 'mm above the plate', min: lo, max: hi, step: 1, value: shot.height,
      onInput: (x) => { shot.height = clamp(x, lo, hi); aim(); }, onChange: () => fit(h, () => shot.height)() });
    const v = slider({ label: 'v', unit: 'mm/s sideways', min: 0, max: Math.floor(V), step: 10, value: 0,
      onInput: (x) => { speed = clamp(x, 0, Math.floor(V)); setV(); }, onChange: () => fit(v, () => round(speed))() });
    const d = slider({ label: 'dir', unit: 'deg from +x', min: 0, max: 355, step: 5, value: 0,
      onInput: (x) => { dir = ((x % 360) + 360) % 360; setV(); }, onChange: () => fit(d, () => round(dir))() });
    function set(t) {
      shot = { xy: t.xy.map(trunc), height: round(t.height), v: t.v.map(trunc) };
      speed = Math.hypot(...shot.v);
      dir = (Math.atan2(shot.v[1], shot.v[0]) / RAD + 360) % 360;
      xs.forEach((s, k) => s.set(shot.xy[k]));
      h.set(shot.height);
      v.set(round(speed));
      d.set(round(dir));
      aim();
    }
    const random = button('Random', () => { set(randomDrop(env)); drop(); });
    return { rows: [...xs.map((s) => s.root), h.root, v.root, d.root], random };
  }

  const off = el('p', { class: 'note warn' }, 'a real machine: drop the ball by hand');
  body.append(off);
  return {
    root,
    // hello.sim from the live session: {balls, kind, drop?}; null on a real
    // machine (nothing to throw with)
    configure(world) {
      if (!world) { aimed = null; body.replaceChildren(off); onAim(null); return; }
      kind = select('ball', world.balls.map((b) => [b, b === 'pingpong' ? 'ping-pong' : b]), world.kind, (k) => {
        sim('kind', { kind: k }); // a new plant: the ball on it goes
        aim();
      });
      aimed = world.drop ? aimControls(world.drop) : null;
      const env = world.drop;
      const told = aimed
        ? `verified drops: within ${env.r_mm} mm, ${env.height_mm.join('–')} mm high, ≤ ${Math.floor(env.v_max_mm_s)} mm/s sideways`
        : 'this host drops the ball where it likes (no aimed drop)';
      const hint = el('p', { class: 'hint' }, told);
      body.replaceChildren(kind.root, ...(aimed?.rows ?? []),
        buttons(button('Drop', drop, true), ...(aimed ? [aimed.random] : [])),
        buttons(act('flick', 'kick the ball sideways'), act('push', 'a steady push on the ball for 0.5 s'),
          act('place', 'set a ball down at the center'), act('remove', 'take the ball away')),
        hint, status.root);
      status.set('');
      aim();
    },
    aim, // the current aim again (entering the mode)
    failed: (msg) => status.set(msg, 'bad'),
    cancel: () => status.set(''),
  };
}
