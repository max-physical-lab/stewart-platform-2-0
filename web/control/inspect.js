// Collision and visibility sections of the user's control panel.
// Collision: the agent page's check (collide/view.js: colliding parts red,
// near misses amber, the rest ghosted, contacts drawn) on the slider pose, on
// demand or after every settled move; any pose change clears the stale result.
// Show: one subsystem alone (the others hidden or ghosted).
import { button, buttons, checkbox, el, heading, note, select } from './ui.js';

const GHOST = 0.12;
const nearText = (n) => `${n.d.toFixed(2)} mm  ${n.a} ↔ ${n.b}`;
const hitText = (c) => (c.kind === 'joint'
  ? `leg ${c.leg} ${c.joint} at ${c.qDeg.toFixed(1)}° (limit ${c.limitDeg.toFixed(1)}°): ${c.a} ↔ ${c.b}`
  : `${c.kind}: ${c.a} ↔ ${c.b}`);

export function inspectPanel(app, getPose, { beforeCheck = () => {} } = {}) {
  const { collision, parts, rig } = app;
  let shown = false, pattern = '**', ghost = false;
  let gen = 0; // bumped by clear(): a deferred check from before it is dropped

  function applyView() {
    if (pattern === '**') parts.reset();
    else parts.isolate(pattern, ghost ? GHOST : 0);
  }

  // The highlight ghosts every part it does not flag: keep the Show filter on top.
  function refilter() {
    if (pattern === '**') return;
    const keep = new Set(parts.find(pattern));
    parts.style([...parts.parts.keys()].filter((n) => !keep.has(n)),
      ghost ? { opacity: GHOST } : { visible: false });
  }

  const result = note(), list = el('ul', { class: 'hits' });
  // keep: leave the highlight up even when nothing collides (manual checks
  // show the near misses; automatic ones restore the normal look)
  function check(keep = true) {
    beforeCheck(); // a running simulation would move the highlighted model
    const my = ++gen;
    result.set('checking…');
    list.replaceChildren();
    // let the line paint first: the first check also builds the collision meshes
    setTimeout(() => {
      if (my !== gen) return;
      const rep = collision.inspect(getPose());
      if (!rep.ok) { result.set(`unreachable (leg ${rep.unreachable})`, 'bad'); return; }
      shown = true;
      const n = rep.collisions.length;
      const clear = rep.minClearance === Infinity ? '> 1.5 mm everywhere' : `${rep.minClearance.toFixed(2)} mm`;
      result.set(n ? `${n} collision${n > 1 ? 's' : ''}` : `no collisions · min clearance ${clear}`,
        n ? 'bad' : rep.near.length ? 'warn' : 'ok');
      list.replaceChildren(...rep.collisions.map((c) => el('li', {}, hitText(c))),
        ...(n ? [] : rep.near.slice(0, 5).map((x) => el('li', {}, nearText(x)))));
      if (!n && !keep) { shown = false; collision.clear(); applyView(); } else refilter();
    }, 30);
  }

  // Drop any result (and a pending check); restore the Show filter's look.
  function clear() {
    gen++;
    result.set('');
    list.replaceChildren();
    if (!shown) return;
    shown = false;
    collision.clear();
    applyView();
  }

  const auto = checkbox('check after every move', true);
  const legs = rig.legs.map((_, i) => [`legs/leg_${i}`, `leg ${i}`]);
  const show = select('show', [['**', 'everything'], ...legs, ['platform', 'moving plate'],
    ['frame', 'frame'], ['legs/*/drive', 'drives (motor + gearbox)']], pattern,
  (p) => { pattern = p; clear(); applyView(); });
  const ghosted = checkbox('ghost the rest instead of hiding', false,
    (g) => { ghost = g; clear(); applyView(); });

  const root = el('section', {},
    heading('Collision'), auto.root, buttons(button('Check now', () => check(), true), button('Clear', clear)),
    result.root, list,
    heading('Show'), show.root, ghosted.root);
  return {
    root,
    onPose: clear, // a stale result must not stay on a moved model
    onSettle: () => { if (auto.get()) check(false); },
    clear,
  };
}
