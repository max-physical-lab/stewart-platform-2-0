// Collision and visibility cards of the user's control page.
// Collision: the target pose (the ghost) checked on its own IK
// (collide/view.js report: parts, joint limits, near misses), on demand or
// after every settled move, and shown as a heat map at the target (heat.js);
// the real model is never moved or recolored, so a running simulation is
// undisturbed. Each finding in the list turns the camera to it. A pending or
// shown result is dropped when the target moves. Show: one subsystem alone
// (the others hidden or ghosted), or a part picked on the model (pick.js).
import { makeHeat } from './heat.js';
import { button, buttons, card, checkbox, el, note, select } from './ui.js';

const GHOST = 0.12;
// 'legs/leg_1/rod/end_plate_a' -> ['L1', 'rod/end_plate_a']
const split = (name) => { const m = /^legs\/leg_(\d+)\/(.*)$/.exec(name); return m ? [`L${m[1]}`, m[2]] : ['', name]; };
function pairText(a, b) {
  const [la, pa] = split(a), [lb, pb] = split(b);
  return la === lb ? `${la} ${pa} ↔ ${pb}` : `${la} ${pa} ↔ ${lb} ${pb}`.trim();
}
const hitText = (c) => (c.kind === 'joint'
  ? `L${c.leg} ${c.joint} ${c.qDeg.toFixed(1)}° past ${c.limitDeg.toFixed(1)}° · ${pairText(c.a, c.b)}`
  : pairText(c.a, c.b));
const nearText = (n) => `${n.d.toFixed(2)} mm · ${pairText(n.a, n.b)}`;

// getPose() -> the target; onResult(verdict) with 'clear' | 'collides' | 'unreachable' | null (stale);
// focus(point) turns the camera to a finding.
export function inspectPanel(app, getPose, { onResult = () => {}, focus = () => {} } = {}) {
  const { collision, parts, rig } = app;
  const heat = makeHeat(app);
  const item = (text, at) => el('li', { title: 'look at it', onclick: () => focus(at) }, text);
  let pattern = '**', ghost = false, gen = 0; // gen: a deferred check from before clear() is dropped

  const result = note(), list = el('ul', { class: 'list hits' });
  const legend = el('div', { class: 'heat-legend', hidden: '' },
    el('div', { class: 'ramp' }), el('div', { class: 'ticks' },
      ...[['inside', 7], ['0', 14], ['2', 43], ['4', 71], ['6 mm', 100]].map(([t, x]) => el('span', { style: `left:${x}%` }, t))));
  function check() {
    const my = ++gen;
    result.set('checking…');
    list.replaceChildren();
    heat.clear();
    legend.hidden = true;
    // let the line paint first: the first check also builds the collision meshes
    setTimeout(() => {
      if (my !== gen) return;
      const rep = collision.report(getPose());
      if (!rep.ok) {
        result.set(`unreachable (leg ${rep.unreachable})`, 'bad');
        onResult('unreachable');
        return;
      }
      const n = rep.collisions.length;
      const clear = rep.minClearance === Infinity ? '> 1.5 mm everywhere' : `${rep.minClearance.toFixed(2)} mm`;
      result.set(n ? `target: ${n} collision${n > 1 ? 's' : ''}` : `target: no collisions · min clearance ${clear}`,
        n ? 'bad' : rep.near.length ? 'warn' : 'ok');
      list.replaceChildren(...rep.collisions.map((c) => item(hitText(c), c.at)),
        ...(n ? [] : rep.near.slice(0, 5).map((x) => item(nearText(x), x.at))));
      legend.hidden = !(n || rep.near.length);
      // the heat map takes a moment (up to seconds on a pose full of collisions): text first
      setTimeout(() => {
        if (my !== gen) return;
        const h = heat.show(rep);
        legend.title = `${h.facets} heat facets on ${h.parts} parts, ${h.ms} ms`;
      }, 30);
      onResult(n ? 'collides' : 'clear');
    }, 30);
  }

  function clear() {
    gen++;
    result.set('');
    list.replaceChildren();
    heat.clear();
    legend.hidden = true;
    onResult(null);
  }

  function applyView() {
    if (pattern === '**') parts.reset();
    else parts.isolate(pattern, ghost ? GHOST : 0);
  }

  const auto = checkbox('check after every move', true);
  const legs = rig.legs.map((_, i) => [`legs/leg_${i}`, `leg ${i}`]);
  const show = select('show', [['**', 'everything'], ...legs, ['platform', 'moving plate'],
    ['frame', 'frame'], ['legs/*/drive', 'drives (motor + gearbox)']], pattern,
  (p) => { pattern = p; applyView(); });
  const ghosted = checkbox('ghost the rest instead of hiding', false, (g) => { ghost = g; applyView(); });
  const menu = show.root.querySelector('select');
  // Show any pattern (a picked part): listed under `label` while it is shown.
  function showPattern(p, label = p) {
    menu.querySelector('option[data-picked]')?.remove();
    if (![...menu.options].some((o) => o.value === p)) {
      const o = el('option', { value: p, 'data-picked': '' }, label);
      menu.append(o);
    }
    menu.value = pattern = p;
    applyView();
  }

  const collide = card('Collision (target)', auto.root,
    buttons(button('Check now', check, true), button('Clear', clear)), result.root, legend, list);
  return {
    root: [collide, card('Show', show.root, ghosted.root)],
    collide,
    onPose: clear, // a result must not outlive the target it was for
    onSettle: () => { if (auto.get()) check(); },
    check,
    clear,
    show: showPattern,
    shown: () => pattern,
  };
}
