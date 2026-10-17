// Collision and visibility cards of the user's control page.
// Collision: the target pose (the ghost) checked on its own IK
// (collide/view.js report: parts, joint limits, near misses), on demand or
// after every settled move; the real model is never moved or recolored, so a
// running simulation is undisturbed. A pending or shown result is dropped
// when the target moves. Show: one subsystem alone (the others hidden or ghosted).
import { button, buttons, card, checkbox, el, note, select } from './ui.js';

const GHOST = 0.12;
const nearText = (n) => `${n.d.toFixed(2)} mm  ${n.a} ↔ ${n.b}`;
const hitText = (c) => (c.kind === 'joint'
  ? `leg ${c.leg} ${c.joint} at ${c.qDeg.toFixed(1)}° (limit ${c.limitDeg.toFixed(1)}°): ${c.a} ↔ ${c.b}`
  : `${c.kind}: ${c.a} ↔ ${c.b}`);

// getPose() -> the target; onResult(verdict) with 'clear' | 'collides' | 'unreachable' | null (stale).
export function inspectPanel(app, getPose, { onResult = () => {} } = {}) {
  const { collision, parts, rig } = app;
  let pattern = '**', ghost = false, gen = 0; // gen: a deferred check from before clear() is dropped

  const result = note(), list = el('ul', { class: 'list' });
  function check() {
    const my = ++gen;
    result.set('checking…');
    list.replaceChildren();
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
      list.replaceChildren(...rep.collisions.map((c) => el('li', {}, hitText(c))),
        ...(n ? [] : rep.near.slice(0, 5).map((x) => el('li', {}, nearText(x)))));
      onResult(n ? 'collides' : 'clear');
    }, 30);
  }

  function clear() {
    gen++;
    result.set('');
    list.replaceChildren();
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

  const collide = card('Collision (target)', auto.root,
    buttons(button('Check now', check, true), button('Clear', clear)), result.root, list);
  return {
    root: [collide, card('Show', show.root, ghosted.root)],
    collide,
    onPose: clear, // a result must not outlive the target it was for
    onSettle: () => { if (auto.get()) check(); },
    check,
    clear,
  };
}
