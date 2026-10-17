// The JS reference the Python space/ is checked against (tests/test_space_*.py):
//   node tests/js_ref.mjs kin <pose> …       IK walked pose to pose: q, ok, plate
//   node tests/js_ref.mjs check <pose|cad> … collider check() at each pose from zero
//   node tests/js_ref.mjs checkl <margin> <pose> …  the same with the joint tables, at that margin
//   node tests/js_ref.mjs viol <{q, slack} json> …  joint_limits.json violations (slack: rad or null)
//   node tests/js_ref.mjs partners <margin> <leg>   the partner sweep of one leg at that margin
//   node tests/js_ref.mjs signature           spaceSignature (machine, design) and SEARCH
//   node tests/js_ref.mjs seg [--no-err] <to> …   the machine's motion space: a walk from zero to each
//   node tests/js_ref.mjs slice [--no-err] <axis,sign> …   a slice from zero (the three passes)
// prints one JSON document.
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits, sweepPartners } from '../web/collide/limits.js';
import { makePlatform } from '../web/kin/platform.js';
import { cadState, poseState } from '../web/kin/placement.js';
import { ERR } from '../web/motion/error.js';
import { CLEAR, stopText } from '../web/motion/kinematic.js';
import { makeSpace, SEARCH, spaceSignature } from '../web/motion/space.js';
import { loadScene } from '../design/scene.mjs';

const [what, ...args] = process.argv.slice(2);
const scene = await loadScene();
const P = makePlatform(scene.rig);
const noErr = args[0] === '--no-err';
if (noErr) args.shift();
const margin = what === 'checkl' ? Number(args.shift()) : undefined;
const poses = ['kin', 'check', 'checkl'].includes(what) ? args.map((a) => (a === 'cad' ? a : a.split(',').map(Number))) : [];
const out = [];
if (what === 'kin') {
  for (const pose of poses) {
    const r = P.solve(pose);
    out.push({ ok: r.ok, q: r.legs.map((l) => l.q), legs: r.legs.map((l) => Boolean(l.ok)),
      jump: r.legs.map((l) => Boolean(l.jump)), plate: r.plate, last: P.last() });
  }
} else if (what === 'check' || what === 'checkl') {
  const C = makeCollider(scene);
  const limits = margin === undefined ? undefined : makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))),
    scene.rig, { catalog: scene.catalog });
  for (const pose of poses) {
    P.reset();
    let st;
    if (pose === 'cad') st = cadState(scene.rig);
    else {
      const r = P.solve(pose);
      if (!r.ok) { out.push(null); continue; }
      st = poseState(scene.rig, r);
    }
    const t = performance.now(), rep = C.check(st, margin === undefined ? {} : { margin, limits });
    out.push({ ms: performance.now() - t, collisions: rep.collisions.map(({ a, b, kind, leg, bearing, joint }) => ({ a, b, kind, leg, bearing, joint })),
      near: rep.near.map(({ a, b, kind, d }) => ({ a, b, kind, d })) });
  }
} else if (what === 'signature') {
  const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
  out.push({ search: SEARCH, machine: spaceSignature(scene.rig, scene.catalog, file, CLEAR, ERR),
    design: spaceSignature(scene.rig, scene.catalog, file, CLEAR, null) });
} else if (what === 'viol') {
  const L = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))),
    scene.rig, { catalog: scene.catalog });
  for (const a of args) {
    const { q, slack } = JSON.parse(a);
    out.push(L.violations(q, { slack }));
  }
} else if (what === 'partners') {
  const [margin, leg] = args.map(Number);
  out.push(sweepPartners(makeCollider(scene), scene.rig, margin, () => {}, (l) => l === leg)[leg]);
} else if (what === 'seg' || what === 'slice') {
  const limits = makeLimits(JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url))),
    scene.rig, { catalog: scene.catalog });
  const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits, err: noErr ? null : ERR });
  for (const a of args) {
    const Q = space.platform(), t = performance.now(), v = a.split(',').map(Number);
    if (what === 'seg') {
      const r = space.segment(Q, v);
      out.push({ pose: r.pose, u: r.u, stop: r.stop, text: stopText(r.stop), ms: performance.now() - t });
    } else {
      const res = {};
      for (const y of space.slice(Q, v[0], v[1])) if ('value' in y) res[y.pass] = { value: y.value, stop: y.stop };
      out.push({ ...res, ms: performance.now() - t });
    }
  }
} else throw new Error(`js_ref: ${what}?`);
console.log(JSON.stringify(out));
