// The Pitcher window (a card on the desk, every mode): the simulated world's
// hand on the ball — what a person or a launcher does on the real machine:
// choose the ball (a new plant), throw it from any height, distance and
// direction, flick it, push it, set it down, take it away. Sent to the live
// session as sim actions (host/emu/camwire.py, link.js sim); it never drives the
// platform, and nothing here flies a ball: the host solves the launch with
// drag and answers a preview with its predicted arc (host/world/pitch.py), drawn
// in the scene (aim.js) with the release speed, flight time and landing.
// The pad is the plate from above: drag the ball for where it should land,
// the hand on the rim for the side it comes from. A preset, or the die over
// the chosen envelope, sets the whole throw (Balance's drops: the host rolls
// one as its Monte Carlo draws them and drops it at once). A throw beyond the drops
// Balance is verified for is labelled so (hello.sim.drop), never refused.
// Small: the presets and the buttons; medium: the pad and the throw's
// sliders; large: spin and the numbers.
import { setVar } from '../style.js';
import { policy } from '../policy.js';
import { num, round, show } from 'hwc/ui/format.js';
import { svg } from 'hwc/ui/dom.js';
import { slider as kitSlider } from 'hwc/ui/controls.js';
import { DEG_PER_RAD, RAD_PER_DEG } from '../../shared/units.js';
import { button, el, lockNode, put, retitle, select, tag } from '../ui.js';
import { inlineNote, reasonLine, stateWord } from '../notice/index.js';
import { BY, command, fromLog, presets, randomShot, toLog } from './throwspec.js';
import { makeCard } from '../window/card.js';

// v when the select lists it, else none (null): the kit's select throws on a value it does not list
const listed = (list, v) => (v != null && list.includes(v) ? v : null);

// Keep (x, y) within R: the axis being moved gives way.
export function clampDisc(xy, R, moved) {
  const other = 1 - moved;
  if (Math.hypot(...xy) <= R) return xy;
  const out = [...xy];
  out[moved] = Math.sign(xy[moved]) * Math.sqrt(Math.max(0, R * R - xy[other] ** 2));
  return out;
}

// a distance in mm as words: the dash when it is not finite (checked first: the metres branch would print "– m"); whole mm below 1000
// (Math.round: an exact tie goes toward +infinity, so −2.5 is −2 mm, kept as it is), metres above with 2 decimals (1 from 10 m)
export const fmt = (mm) => {
  if (!Number.isFinite(mm)) return num(mm);
  return mm >= 1000 ? `${num(mm / 1000, mm >= 10000 ? 1 : 2)} m` : `${Math.round(mm)} mm`;
};
 // a preview asked at most this often while a slider moves (the host solves it: ~10–300 ms)

// A slider over a physical value, log or linear: {root, range(r), set(x), get(), lock(why)}; onInput(x) as it moves. Its range is
// the host's (hello.sim.launch: {lo, hi, log, zero, fix, unit}, from range(r) in configure); none (null) hides it. The kit's
// slider reads the range's scale and text at each span() and set(): the scale is the range's (log or linear), the text is
// the value in the range's unit with its decimals, and the value is rounded to those decimals here (the kit's precision is
// fixed at construction, and a range's decimals come with the host's launch table).
export function row(label, onInput) {
  let r = null, cur = 0;
  const scale = () => (r == null
    ? { to: (x) => x / 1000, from: (p) => p * 1000 }
    : r.log
      ? { to: (x) => toLog(x, r.lo, r.hi, r.zero), from: (p) => fromLog(p, r.lo, r.hi, r.zero) }
      : { to: (x) => (x - r.lo) / (r.hi - r.lo), from: (p) => r.lo + (r.hi - r.lo) * p });
  const text = (x) => (r == null ? num(x) : r.unit === 'mm' ? fmt(x) : `${num(x, r.fix ?? 0)} ${r.unit}`);
  const k = kitSlider({ label, min: 0, max: 1000, value: 0, scale, readout: 'output', format: text, overflow: true,
    onInput: (x) => { if (!r) return; cur = round(x, r.fix ?? 0); onInput(cur); } });
  const api = {
    root: k.root,
    range(x) { r = x ?? null; k.root.hidden = !r; if (r) { k.span(r.lo, r.hi); k.set(cur); } return api; },
    set(x) { cur = x; k.set(x); },
    get: () => cur,
    lock: k.lock,
  };
  return api;
}

// sim(action, extra): a simulated-world action (link.js); plate: the plate's radius (mm);
// onPreview(throw | null): the host's predicted throw to draw (aim.js); onThrow() when one is sent.
export function pitcherCard(desk, sim, plate, { onPreview = (..._a) => {}, onThrow = (..._a) => {} } = {}) {
  const status = inlineNote(), reason = reasonLine(), mini = el('span', { class: 'mini', 'data-c': 'only' }, '');
  let shownKind = null; // the ball kind the select and the mini view show (a frame's kind is written only when it differs from this)
  const kind = select('', [], null, (k) => { status.set(''); shownKind = k; sim('kind', { kind: k }); ask(); });
  const remove = tag(button('×', () => { status.set(''); sim('remove'); }, { title: 'take the ball away', attrs: { class: 'x', 'aria-label': 'Take the ball away' } }), 'sim.remove', 'pitcher.remove');
  const act = (label, action, title) => button(label, () => { status.set(''); sim(action); }, { title });
  const flickBtn = tag(act('Flick', 'flick', ''), 'sim.flick', 'pitcher.flick'); // titles from the host's hand (configure)
  const pushBtn = tag(act('Push', 'push', ''), 'sim.push', 'pitcher.push');
  const placeBtn = tag(act('Place', 'place', 'set a ball down at the center'), 'sim.place', 'pitcher.place');
  const throwBtn = tag(button('Throw', go, { variant: 'primary', title: 'throw the ball along the aim' }), 'sim.throw', 'pitcher.throw');
  tag(kind.root, 'sim.kind', 'pitcher.kind');
  let shot = { ...presets(null).drop1[1] }, envelope = null, world = null, timer = 0;

  // ---- the pad: the plate from above, x right, y up (SVG y down); the hand on the rim ----
  const P = plate * 1.3, bR = plate * 0.08;
  const pad = tag(svg('svg', { viewBox: `${-P} ${-P} ${2 * P} ${2 * P}`, class: 'pad', role: 'img', 'aria-label': 'aim the throw' }), 'sim.preview', 'pitcher.preview');
  const env = svg('circle', { class: 'env', r: 0 }), envText = svg('text', { class: 'env-t', 'text-anchor': 'middle' });
  stateWord(envText, 'Balance verified');
  const way = svg('line', { class: 'way' }), hand = svg('circle', { class: 'handle', r: bR * 0.8 });
  const ball = svg('circle', { class: 'ball', r: bR });
  pad.append(svg('circle', { class: 'rim', r: plate * 1.2 }), svg('circle', { class: 'plate', r: plate }),
    svg('line', { class: 'cross', x1: -plate, x2: plate }), svg('line', { class: 'cross', y1: -plate, y2: plate }),
    env, envText, way, hand, ball);

  const preset = select('', [['', 'preset…'], ...Object.entries(presets(null)).map(([k, [t]]) => /** @type {[string, string]} */ ([k, t]))], '', (k) => {
    if (!k || !world?.launch) return; // (the presets' heights are the host's, from its launch table)
    set({ ...presets(world.launch)[k][1], azimuth: shot.azimuth, aim: shot.aim });
    preset.set('');
  });
  const pool = select('', [], null, (..._a) => {}); // its options: the host's envelopes (configure)
  const die = tag(button('🎲', () => roll(), { title: 'a random throw within the envelope', attrs: { 'aria-label': 'Roll a random throw' } }), 'sim.drop', 'pitcher.drop');
  const height = row('height', (x) => set({ ...shot, height: x })); // ranges from hello (configure)
  const distance = row('distance', (x) =>
    set({ ...shot, distance: x, by: x && shot.by === 'rest' ? 'apex' : shot.by, value: x && shot.by === 'rest' ? shot.height + 1000 : shot.value }));
  const by = select('', BY.map((b) => [b, b === 'rest' ? 'from rest' : b]), 'rest', (b) => set({ ...shot, by: b, value: start(b) }));
  let rows = {}; // the launch sliders by mode, from the host's table: built by buildLaunch (configure)
  function buildLaunch(range) {
    rows = Object.fromEntries(Object.entries(range).map(([b, r]) => [b, row({ text: `launch ${b}`, hidden: true }, (x) => set({ ...shot, value: x })).range(r)]));
    launch.replaceChildren(by.root, ...Object.values(rows).map((r) => r.root), arc.root);
  }
  const arc = select('', [['low', 'flat arc'], ['high', 'lob arc']], 'low', (a) => set({ ...shot, arc: a }));
  const spin = row('spin', (x) => set({ ...shot, spin: x }));
  const launch = el('div', { class: 'launch' }, by.root, arc.root);
  const outs = Object.fromEntries(['speed', 'time', 'impact', 'where'].map((k) => [k, el('b', {}, '–')]));
  const badge = el('span', { class: 'badge' }, '');
  const readout = el('div', { class: 'readout four' }, el('span', {}, 'release ', outs.speed), el('span', {}, 'flight ', outs.time),
    el('span', {}, 'impact ', outs.impact), el('span', {}, outs.where));
  let gate = null; // why the commands wait (paused, no link), null: they do not
  // without a world (a real machine) nothing here is on; a command (throw, flick, push, place, the die, take away, the kind)
  // also waits while gate says so, and says why in its title and on the status line; the aim and presets stay under gate
  const noWorld = () => (world ? null : true); // true: locked for the lack of a world, the control's own title kept
  function paint() {
    for (const c of [preset, pool, by, arc, height, distance, spin, ...Object.values(rows)]) c.lock(noWorld());
    for (const b of [throwBtn, flickBtn, pushBtn, placeBtn, die, remove]) lockNode(b, gate ?? noWorld());
    kind.lock(gate ?? noWorld());
    reason.set(gate); // the card's one reason line (the gate's); its refusals and results are status's
  }
  const { win: w, failed: failMsg } = makeCard(desk, { status, id: 'pitcher', title: 'Pitcher', sizes: ['s', 'm', 'l'], widths: { s: 250, m: 286, l: 340 },
    end: [mini, kind.root, remove],
    body: [el('div', { class: 'cells pick' }, preset.root, pool.root, die),
      el('div', { 'data-min': 'm', class: 'pitch-rows' }, pad, height.root, distance.root, launch),
      el('div', { 'data-only': 'l', class: 'pitch-rows' }, spin.root), el('div', { class: 'line' }, badge), readout,
      el('div', { class: 'cells four' }, throwBtn,
        flickBtn, pushBtn, placeBtn), reason.root, status.root] });

  function start(b) { // a by's first value for this shot
    if (b === 'apex') return Math.round(shot.height + 1000);
    if (b === 'speed') return 8;
    if (b === 'elevation') return shot.height > 1000 ? -20 : 15;
    return b === 'time' ? 0.8 : 0;
  }
  function draw() {
    const [x, y] = shot.aim, a = shot.azimuth * RAD_PER_DEG, side = shot.by !== 'rest' && shot.distance > 0;
    ball.setAttribute('cx', x); ball.setAttribute('cy', String(-y));
    const hx = plate * 1.2 * Math.cos(a), hy = -plate * 1.2 * Math.sin(a);
    hand.setAttribute('cx', String(hx)); hand.setAttribute('cy', String(hy));
    way.setAttribute('x1', String(x)); way.setAttribute('y1', String(-y)); way.setAttribute('x2', String(hx)); way.setAttribute('y2', String(hy));
    hand.toggleAttribute('hidden', !side); way.toggleAttribute('hidden', !side);
    height.set(shot.height); distance.set(shot.by === 'rest' ? 0 : shot.distance); spin.set(shot.spin);
    by.set(shot.by); arc.set(shot.arc);
    for (const [b, r] of Object.entries(rows)) { r.root.hidden = b !== shot.by || shot.value === 'terminal'; if (b === shot.by && shot.value !== 'terminal') r.set(shot.value); }
    arc.root.hidden = shot.by !== 'speed';
  }
  function set(s) { shot = s; draw(); ask(); }
  // the kind shown, written only when it changes: a frame that repeats an unlisted kind (null) finds the select and the mini view as they are
  function showKind(k) {
    if (k === shownKind) return;
    shownKind = k;
    kind.set(k);
    put(mini, k ?? '');
  }
  function ask() { // the host's preview of this shot, at most every policy.pitcher.preview
    if (!world || timer) return;
    timer = policy.after(() => { timer = 0; sim('preview', command(shot)); }, policy.pitcher.preview);
  }
  function roll() {
    status.set('');
    if (pool.get() === 'verified' && envelope) { // the host rolls it, as Balance's Monte Carlo draws them (host/world/world.py)
      sim('drop', { roll: 'verified' }); onThrow(); // and drops it: its sideways speed is no field of the card's throw
    } else if (world?.launch) set(randomShot(pool.get() === 'verified' ? 'drops1' : pool.get(), plate, world.launch));
  }
  function go() { status.set(''); sim('throw', command(shot)); onThrow(); }

  // drag the ball (where it lands) or the hand (the side it comes from); a pointer outrunning the pad keeps it
  let grab = null;
  const at = (e) => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(pad.getScreenCTM().inverse()); return [p.x, -p.y]; };
  ball.addEventListener('pointerdown', (e) => { grab = 'ball'; pad.setPointerCapture(e.pointerId); });
  hand.addEventListener('pointerdown', (e) => { grab = 'hand'; pad.setPointerCapture(e.pointerId); });
  pad.addEventListener('pointermove', (e) => {
    if (!grab) return;
    const p = at(e);
    if (grab === 'ball') set({ ...shot, aim: clampDisc(p, plate * 1.2, 0).map(Math.round) });
    else set({ ...shot, azimuth: Math.round(Math.atan2(p[1], p[0]) * DEG_PER_RAD + 360) % 360 });
  });
  const release = () => { grab = null; };
  pad.addEventListener('pointerup', release);
  pad.addEventListener('pointercancel', release);

  return {
    win: w,
    // hello.sim: {balls, kind, drop (Balance's verified drops), throw?}; null on a hub with no simulated world
    configure(sim_) {
      world = sim_ ?? null;
      const L = world?.launch ?? null; // the host's launch table: the sliders' ranges and the envelopes (host/world/pitch.py launch_table)
      buildLaunch(L?.range ?? {});
      height.range(L?.height ?? null); distance.range(L?.distance ?? null); spin.range(L?.spin ?? null);
      if (L) pool.options(Object.entries(L.envelopes).map(([k, e]) => [k, e.label]), listed(Object.keys(L.envelopes), 'drops20'));
      retitle(flickBtn, `kick the ball sideways (${show(world?.hand?.flick)} mm/s)`);
      retitle(pushBtn, `a steady push on the ball for ${show(world?.hand?.pushS)} s`);
      envelope = world?.drop ?? null;
      status.set('');
      if (world) {
        const chosen = listed(world.balls, world.kind);
        kind.options(world.balls.map((b) => [b, b === 'pingpong' ? 'ping-pong' : b]), chosen);
        kind.set(chosen);
        put(mini, chosen ?? '');
        shownKind = chosen;
      } // none: a hub with no simulated world (the window is hidden: main.js, hello.verbs)
      env.setAttribute('r', envelope?.r_mm ?? 0);
      envText.setAttribute('y', String(-(envelope?.r_mm ?? 0) - P * 0.04));
      paint();
      draw();
      if (world) ask(); else onPreview(null);
    },
    frame(f) { // chosen on another page
      if (f.sim && kind.get() !== f.sim.kind) showKind(listed(world?.balls ?? [], f.sim.kind));
    },
    // why the commands wait (a pause, no link; null: they do not): the host refuses a new ball, and no frame would
    // put the old one back in the select. Preview stays (a paused world takes it: host/session/policy.py TAKEN)
    lock: (why) => { gate = why; paint(); },
    // the host's answer to this page's preview (host/world/pitch.py describe)
    preview(t) {
      status.set('');
      put(outs.speed, `${num(t.speed / 1000, 1)} m/s`);
      const l = t.landing;
      put(outs.time, l ? `${num(l.t, 2)} s` : '–');
      put(outs.impact, l ? `${num(Math.hypot(...l.v) / 1000, 1)} m/s` : '–');
      put(outs.where, l ? (l.onPlate ? 'on the plate' : 'misses the plate') : 'never comes down');
      stateWord(badge, t.verified ? 'verified for Balance' : 'beyond Balance\'s verified drops');
      badge.className = `badge ${t.verified ? 'good' : 'warn'}`;
      onPreview(t);
    },
    status, // the window's one status line (window/defineWindow.js)
    failed: (msg, action) => { failMsg(msg); if (action === 'preview') onPreview(null); }, // a refused preview: no arc
  };
}
