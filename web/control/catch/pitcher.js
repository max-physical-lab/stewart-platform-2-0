// The Pitcher window (a card on the desk, every mode): the simulated
// world's hand on the ball — what a person does on the real machine: choose
// the ball (a new plant), drop one, flick it, push it, set it down, take it
// away. Sent to the live session as sim actions (host/live.py, link.js sim).
// It never drives the platform. The drop is aimed on a pad, the plate seen
// from above (rig.json platform.radius): drag the ball for where it is let go
// (within the verified drops' circle), drag the handle off it for its
// sideways speed and direction (the arrow), the slider beside for its
// height; the die draws an aim uniformly over the envelope (hello.sim.drop:
// the drops the Monte Carlo verified, balance/montecarlo.py DROP). A host
// without an aimed drop gets a plain {action: 'drop'} (its own). Small: the
// ball and the buttons; medium: the pad; large: and its numbers.
import { button, el, note, select } from '../ui.js';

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

const trunc = (x) => Math.trunc(x * 10) / 10; // to 0.1 toward 0: a value inside a disc stays inside
const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}) => {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};
const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };

// sim(action, extra): a simulated-world action (link.js); plate: the plate's
// radius (mm); onDrop(drop) when one is sent (the view follows it);
// onAim(drop {kind, xy, height, v} | null) as the aim changes.
export function pitcherCard(desk, sim, plate, { onDrop = () => {}, onAim = () => {} } = {}) {
  const status = note();
  const kind = select('', [], '', (k) => { status.set(''); sim('kind', { kind: k }); aim(); });
  const mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  const remove = el('button', { class: 'x', title: 'take the ball away', onclick: () => { status.set(''); sim('remove'); } }, '×');
  const act = (label, action, title) => Object.assign(button(label, () => { status.set(''); sim(action); }), { title });

  // ---- the pad: the plate from above, x right, y up (SVG y down) ----
  const P = plate * 1.04, bR = plate * 0.09;
  const pad = svg('svg', { viewBox: `${-P} ${-P} ${2 * P} ${2 * P}`, class: 'pad', role: 'img', 'aria-label': 'aim the drop' });
  const env = svg('circle', { class: 'env', r: 0 }), envText = svg('text', { class: 'env-t', 'text-anchor': 'middle' }, );
  envText.textContent = 'verified drops';
  const arrow = svg('line', { class: 'arrow', 'marker-end': 'url(#pitch-head)' });
  const handle = svg('circle', { class: 'handle', r: bR * 0.7 });
  const ball = svg('circle', { class: 'ball', r: bR });
  const die = svg('g', { class: 'die' });
  die.append(svg('rect', { x: P * 0.66, y: P * 0.66, width: P * 0.26, height: P * 0.26, rx: P * 0.05 }),
    ...[0, 1, 2].map((i) => svg('circle', { cx: P * (0.72 + 0.07 * i), cy: P * (0.72 + 0.07 * i), r: P * 0.022 })));
  die.append(Object.assign(svg('title'), { textContent: 'a random aim within the verified drops' }));
  const defs = svg('defs'), head = svg('marker', { id: 'pitch-head', viewBox: '0 0 10 10', refX: 8, refY: 5,
    markerWidth: 5, markerHeight: 5, orient: 'auto' });
  head.append(svg('path', { d: 'M0 0L10 5L0 10z', class: 'arrowhead' }));
  defs.append(head);
  pad.append(defs, svg('circle', { class: 'plate', r: plate }), svg('line', { class: 'cross', x1: -plate, x2: plate }),
    svg('line', { class: 'cross', y1: -plate, y2: plate }), env, envText, arrow, handle, ball, die);
  const h = el('input', { type: 'range', class: 'vertical', min: 0, max: 1, step: 1, title: 'drop height, mm above the plate' });
  const hOut = el('span', {}, '');
  const xyOut = el('b', {}, '–'), vOut = el('b', {}, '–');
  const readout = el('div', { class: 'readout', 'data-only': 'l' }, el('span', {}, 'x,y ', xyOut), el('span', {}, 'h ', el('b', {}, hOut)),
    el('span', {}, 'v ', vOut, ' mm/s'));
  const padRow = el('div', { class: 'padrow', 'data-min': 'm' }, pad, el('div', { class: 'vslider' }, el('span', {}, 'h'), h, el('span', {}, 'mm')));

  const w = desk.add({ id: 'pitcher', kind: 'card', title: 'Pitcher', sizes: ['s', 'm', 'l'], widths: { s: 240, m: 268, l: 330 },
    end: [mini, kind.root, remove],
    body: [padRow, readout, el('div', { class: 'cells four' }, button('Drop', drop, true),
      act('Flick', 'flick', 'kick the ball sideways (400 mm/s)'), act('Push', 'push', 'a steady push on the ball for 0.5 s'),
      act('Place', 'place', 'set a ball down at the center')), status.root] });

  let shot = null, envelope = null; // the aim {xy, height, v}; null: the host drops where it likes
  const S = () => (0.45 * plate) / envelope.v_max_mm_s; // pad mm per mm/s of the arrow
  function draw() {
    if (!shot) return;
    const [x, y] = shot.xy, moving = shot.v[0] || shot.v[1];
    ball.setAttribute('cx', x); ball.setAttribute('cy', -y);
    const hx = x + shot.v[0] * S(), hy = -(y + shot.v[1] * S());
    handle.setAttribute('cx', moving ? hx : x + 2.2 * bR); handle.setAttribute('cy', moving ? hy : -y);
    for (const [k, v] of [['x1', x], ['y1', -y], ['x2', hx], ['y2', hy]]) arrow.setAttribute(k, v);
    arrow.style.display = moving ? '' : 'none';
    put(xyOut, `${shot.xy.map((c) => c.toFixed(0)).join(',')}`);
    put(hOut, shot.height.toFixed(0));
    put(vOut, Math.hypot(...shot.v).toFixed(0));
  }
  function aim() { draw(); onAim(shot && { kind: kind.get(), ...shot }); }
  function drop() {
    status.set('');
    if (shot) sim('drop', { xy: shot.xy, height: shot.height, v: shot.v });
    else sim('drop');
    onDrop({ kind: kind.get(), ...shot });
  }
  function set(t) {
    const { r_mm: R, height_mm: [lo, hi], v_max_mm_s: V } = envelope;
    const xy = Math.hypot(...t.xy) > R ? t.xy.map((c) => (c * R) / Math.hypot(...t.xy)) : t.xy;
    const vv = Math.hypot(...t.v) > V ? t.v.map((c) => (c * V) / Math.hypot(...t.v)) : t.v;
    shot = { xy: xy.map(trunc), height: Math.min(hi, Math.max(lo, Math.round(t.height))), v: vv.map(trunc) };
    h.value = shot.height;
    aim();
  }

  // drag the ball (where) or the handle (how fast, which way); a pointer outrunning the pad keeps it
  let grab = null;
  const at = (e) => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(pad.getScreenCTM().inverse()); return [p.x, -p.y]; };
  ball.addEventListener('pointerdown', (e) => { grab = 'ball'; pad.setPointerCapture(e.pointerId); });
  handle.addEventListener('pointerdown', (e) => { grab = 'v'; pad.setPointerCapture(e.pointerId); });
  pad.addEventListener('pointermove', (e) => {
    if (!grab || !shot) return;
    const p = at(e);
    if (grab === 'ball') set({ ...shot, xy: p });
    else {
      const v = [(p[0] - shot.xy[0]) / S(), (p[1] - shot.xy[1]) / S()];
      set({ ...shot, v: Math.hypot(...v) < 0.06 * envelope.v_max_mm_s ? [0, 0] : v }); // near the ball: no speed
    }
  });
  const release = () => { grab = null; };
  pad.addEventListener('pointerup', release);
  pad.addEventListener('pointercancel', release);
  die.addEventListener('click', () => set(randomDrop(envelope)));
  h.addEventListener('input', () => set({ ...shot, height: +h.value }));

  return {
    win: w,
    // hello.sim: {balls, kind, drop?}; null on a real machine (the ball is put on by hand)
    configure(world) {
      shot = null;
      envelope = world?.drop ?? null;
      status.set('');
      padRow.hidden = readout.hidden = !envelope;
      if (world) {
        kind.options(world.balls.map((b) => [b, b === 'pingpong' ? 'ping-pong' : b]), world.kind);
        kind.set(world.kind);
        put(mini, world.kind);
      } else status.set('a real machine: the ball is put on by hand', 'warn');
      if (envelope) {
        const { r_mm: R, height_mm: [lo, hi] } = envelope;
        env.setAttribute('r', R);
        envText.setAttribute('y', -R - P * 0.05);
        h.min = lo; h.max = hi;
        set({ xy: [Math.min(30, R / 2), Math.min(20, R / 3)], height: (lo + hi) / 2, v: [0, 0] });
      } else if (world) status.set('this host drops the ball where it likes (no aimed drop)');
      for (const b of w.root.querySelectorAll('button:not(.min):not(.max), select, input')) b.disabled = !world;
      aim();
    },
    frame(f) { // chosen on another page
      if (f.sim && kind.get() !== f.sim.kind) { kind.set(f.sim.kind); put(mini, f.sim.kind); }
    },
    failed: (msg) => status.set(msg, 'bad'),
  };
}
