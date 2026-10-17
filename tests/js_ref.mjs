// The JS reference the Python space/ is checked against (tests/test_space_*.py):
//   node tests/js_ref.mjs kin <pose> …       IK walked pose to pose: q, ok, plate
//   node tests/js_ref.mjs check <pose|cad> … collider check() at each pose from zero
// prints one JSON document.
import { makeCollider } from '../web/collide/engine.js';
import { makePlatform } from '../web/kin/platform.js';
import { cadState, poseState } from '../web/kin/placement.js';
import { loadScene } from '../design/scene.mjs';

const [what, ...args] = process.argv.slice(2);
const scene = await loadScene();
const P = makePlatform(scene.rig);
const poses = args.map((a) => (a === 'cad' ? a : a.split(',').map(Number)));
const out = [];
if (what === 'kin') {
  for (const pose of poses) {
    const r = P.solve(pose);
    out.push({ ok: r.ok, q: r.legs.map((l) => l.q), legs: r.legs.map((l) => Boolean(l.ok)),
      jump: r.legs.map((l) => Boolean(l.jump)), plate: r.plate, last: P.last() });
  }
} else if (what === 'check') {
  const C = makeCollider(scene);
  for (const pose of poses) {
    P.reset();
    let st;
    if (pose === 'cad') st = cadState(scene.rig);
    else {
      const r = P.solve(pose);
      if (!r.ok) { out.push(null); continue; }
      st = poseState(scene.rig, r);
    }
    const t = performance.now(), rep = C.check(st);
    out.push({ ms: performance.now() - t, collisions: rep.collisions.map(({ a, b, kind, leg, bearing }) => ({ a, b, kind, leg, bearing })),
      near: rep.near.map(({ a, b, kind, d }) => ({ a, b, kind, d })) });
  }
} else throw new Error(`js_ref: ${what}?`);
console.log(JSON.stringify(out));
