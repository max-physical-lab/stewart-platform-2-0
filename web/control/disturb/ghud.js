// What the hands draw (gesture.js): composes the marks, one module per element (ghud-target: the lit target and the table's
// glow; ghud-ring: the charge ring; ghud-arrow: the drag's arrow; ghud-twist: the twist's arc; ghud-ripple: the table's ripples;
// ghud-line: the line under the view; ghud-base: the shared helpers). Each is one visual, its own colour and its own geometry;
// this module owns only the group they sit in and the theme. The plate's pose comes from draw.js; the colours are the tokens
// (TARGETS), never literals.
import { makeArrow } from './ghud-arrow.js';
import { makeLine, plainWords } from './ghud-line.js';
import { makeRipples } from './ghud-ripple.js';
import { makeRing } from './ghud-ring.js';
import { makeTargets } from './ghud-target.js';
import { makeTwist } from './ghud-twist.js';

export { plainWords };

// v: the viewer; loads: draw.js (plateNormal, onTop); radius: the plate's (mm); parts: the model's (app.parts);
// ball(): {pos, radius} | null; center: the platform's [x, y]
export function makeHud(v, loads, radius, { parts, ball, center }) {
  const { THREE } = v;
  const group = new THREE.Group();
  group.name = 'gesture-hud';
  v.scene.add(group);
  const targets = makeTargets(THREE, loads, radius, { parts, ball });
  const ring = makeRing(THREE, v), arrow = makeArrow(THREE, v), twist = makeTwist(THREE, loads, radius, v);
  const ripples = makeRipples(THREE, center, v), line = makeLine();
  // the order the marks are added in is the scene's (the characterization pins it): targets, ring, arrow, twist, ripples
  group.add(...targets.objects, ...ring.objects, ...arrow.objects, ...twist.objects, ...ripples.objects);
  v.stage.watchTheme(() => { targets.paint(); v.render(); });

  return {
    // the thing under the cursor lit in its colour: plate | rim | ball | table | null
    hover: (k) => targets.hover(k),
    // the hit's charge ring around the press: world `at`, surface normal n, sweep (rad), red when full; null hides
    ring: (at, n, sweep, full, name) => ring.set(at, n, sweep, full, name),
    // the drag's arrow: from P (world) to Q (the cursor's projection on the plate's plane); null hides
    arrow: (P, Q, name, opts) => arrow.set(P, Q, name, opts),
    // the twist's curved arrow around the plate: from angle a0 (rad, plate frame), sweeping `sweep` (signed); null hides
    twist: (a0, sweep) => (sweep === null ? twist.clear() : twist.set(a0, sweep)),
    // the floor's ripples out from the machine while the table shakes (level 0..1); false stops them
    ripple: (on, lv = 0.5) => (on ? ripples.start(lv) : ripples.stop()),
    // the line: a live reading (tone 'live'), a result ('ok' | 'bad'), with the cap's meter when frac is given
    say: line.say,
    result: line.result,
    clearSay: line.clearSay,
    dispose() { targets.dispose(); ripples.cancel(); v.scene.remove(group); line.dispose(); },
  };
}
