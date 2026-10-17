// What a collapsing platform meets, for the MuJoCo contact proxies
// (balance/contacts.py): the pages' kinematics (web/kin) and collider
// (web/collide/engine.js), one JSON request on stdin, one answer on stdout.
//   {"place": [pose, …]}
//     -> {"place": [{ok, q: [[A, Rc, R1, Rr, R2, R3] per leg] rad, Tp: {R, t}} | {ok: false, legs}, …]}
//     each pose walked from zero (pose 0, on the crank branches web/kin keeps), for a model's qpos
//   {"runs": [[{pose, q: [[A, Rc, R1] per leg] rad}, …], …], "margin": mm, "enforced": [joint name, …],
//    "handled": [[part name, part name], …]}
//     -> {"runs": [[{hits}, …], …]}
// A hit is a pair of parts closer than the margin, {a, b, kind, d} (d mm;
// 0: they intersect), or a joint past its swept table (joint_limits.json),
// {kind: 'joint', joint, leg, qDeg, limitDeg, a, b}: the pairs one joint
// alone moves (adjacent bodies, partners at the table's margin) are decided
// by that joint's angle, as in the motion space; the rest by the meshes.
// A run is a trajectory of the model: per sample its plate pose and each
// leg's lower joints as the model has them (MJCF qpos = web/kin q), so a leg
// is where the model put it, on whichever crank branch, closed within the
// model's softness (no IK: near a stretched leg the crank angle is ill-
// conditioned); the upper gimbal (lumped into rod and plate there) nearest
// the previous sample's, the first's walked from zero. A run ends at its
// first sample where a joint not `enforced` is past its table, or two parts
// intersect that are not a `handled` pair (the model that made the run
// stops those itself, within its contact softness): what a model that let
// parts pass did next is not the machine's.
//   node design/contacts.mjs < request.json
import { readFileSync } from 'node:fs';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { compose, poseT } from '../web/kin/math.js';
import { makePlatform } from '../web/kin/platform.js';
import { poseState } from '../web/kin/placement.js';
import { loadScene } from './scene.mjs';

const req = JSON.parse(readFileSync(0, 'utf8'));
const scene = await loadScene();
const failed = (r) => ({ ok: false, legs: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) });
const out = {};

if (req.place) {
  out.place = req.place.map((pose) => {
    const r = makePlatform(scene.rig).solve(pose);
    return r.ok ? { ok: true, q: r.legs.map((l) => l.q), Tp: r.Tp } : failed(r);
  });
}

if (req.runs) {
  if (!(req.margin > 0)) throw new Error('runs want a margin > 0 (mm)');
  const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
  const limits = makeLimits(file, scene.rig, { catalog: scene.catalog }); // stale -> throws
  const collider = makeCollider(scene);
  const enforced = new Set(req.enforced ?? []);
  const key = (a, b) => (a < b ? `${a}|${b}` : `${b}|${a}`);
  const handled = new Set((req.handled ?? []).map(([a, b]) => key(a, b)));
  const stops = (h) => (h.kind === 'joint' ? !enforced.has(h.joint) : h.d === 0 && !handled.has(key(h.a, h.b)));
  const P = makePlatform(scene.rig);
  const at = ({ pose, q }, prev) => { // the model's state: plate, mounts, legs
    const Tp = poseT(pose, P.center), mounts = P.mounts.map((M) => compose(Tp, M));
    const legs = P.legs.map((leg, i) => {
      const low = q[i].slice(0, 3); // A, Rc, R1 (a placement's full q is fine)
      const up = leg.gimbal(low, mounts[i], prev[i]);
      if (!up) throw new Error(`leg ${i}: no gimbal angles for the rod at ${JSON.stringify(q[i])}`);
      const full = [...low, ...up];
      return { q: full, bodies: leg.forward(full) };
    });
    return { plate: compose(Tp, P.home), mounts, legs };
  };
  out.runs = req.runs.map((samples) => {
    const run = [];
    P.reset();
    const first = P.solve(samples[0].pose);
    let prev = first.ok ? first.legs.map((l) => l.q) : P.lastQ();
    for (const s of samples) {
      const r = at(s, prev);
      prev = r.legs.map((l) => l.q);
      const rep = collider.check(poseState(scene.rig, r), { margin: req.margin, limits });
      const hits = [...rep.collisions.map((c) => (c.kind === 'joint' ? c : { a: c.a, b: c.b, kind: c.kind, d: 0 })),
        ...rep.near.map((n) => ({ a: n.a, b: n.b, kind: n.kind, d: n.d }))];
      run.push({ hits });
      if (hits.some(stops)) break;
    }
    return run;
  });
}
process.stdout.write(`${JSON.stringify(out)}\n`);
