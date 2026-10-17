// The motion space over JSON lines (stdin -> stdout) for Python
// (twin/space.py) and anything else outside JS: the code the pages run.
// One request per line, one answer per line, in order; a session is a
// platform of its own (it starts at zero, pose 0, and carries its IK branch).
//   {"id", "op": "open"}                               -> {"id", "session"}
//   {"id", "op": "close" | "reset", "session"}         -> {"id"}
//   {"id", "op": "check", "session", "pose", "meshes"?} -> {"id", "stop", "pose"}
//        the session moves to pose if it is feasible (meshes false: the kinematic side only)
//   {"id", "op": "report", "session", "pose"}          -> {"id", "reach"} | {"id", "pairs", "joints"}
//        the nominal geometry at pose, feasible or not (no error ball): every part pair
//        closer than the margin {a, b, d mm (0: touching)} and every joint past its
//        swept range {leg, joint, past deg}; the session moves there (reach: it cannot)
//   {"id", "op": "segment", "session", "to", "meshes"?} -> {"id", "pose", "u", "stop"}
//        a walk (web/motion/space.js): the last feasible pose on the line
//   {"id", "op": "path", "session", "poses"}          -> {"id", "pose", "index", "u", "stop"}
//        walks the polyline through poses: the last feasible pose, on segment index
//   {"id", "op": "slice", "session", "axis", "sign"}   -> {"id", "kinematic", "scan", "certify"}
//        each {value, stop}: the feasible interval end along one axis
//   {"id", "op": "state", "session"}                   -> {"id", "pose", "crankDeg"}
//   {"id", "op": "forget", "session"}                  -> {"id"}
//        drops the collider's memo (shared by every session here): the next
//        walks' verdicts do not depend on earlier queries (web/collide/probe.js)
// A stop is the violation (web/motion/kinematic.js) plus "text" (stopText).
// Failures answer {"id", "error"}. First line: {"ready", "signature", "margin", "err"}.
// The machine's space: the operational error ERR (web/motion/error.js).
//   node design/space_server.mjs
import { readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { makeCollider } from '../web/collide/engine.js';
import { makeLimits } from '../web/collide/limits.js';
import { ERR } from '../web/motion/error.js';
import { CLEAR, stopText } from '../web/motion/kinematic.js';
import { poseState } from '../web/kin/placement.js';
import { makeSpace, spaceSignature } from '../web/motion/space.js';
import { loadScene } from './scene.mjs';

const scene = await loadScene();
const file = JSON.parse(readFileSync(new URL('../web/assets/joint_limits.json', import.meta.url)));
const limits = makeLimits(file, scene.rig, { catalog: scene.catalog }); // stale -> throws (the client reports it)
const space = makeSpace({ rig: scene.rig, collider: makeCollider(scene), limits, err: ERR });
const sessions = new Map();
let next = 0;

const stop = (s) => s && { ...s, text: stopText(s) };
const vec = (v, n) => {
  if (!Array.isArray(v) || v.length !== n || !v.every(Number.isFinite)) throw new Error(`want ${n} finite numbers, got ${JSON.stringify(v)}`);
  return v;
};

function answer({ op, session, ...a }) {
  if (op === 'open') {
    sessions.set(++next, space.platform());
    return { session: next };
  }
  const P = sessions.get(session);
  if (!P) throw new Error(`no session ${session}`);
  if (op === 'close') { sessions.delete(session); return {}; }
  if (op === 'reset') { P.reset(); return {}; }
  if (op === 'forget') { space.collider.forget(); return {}; }
  if (op === 'state') return { pose: P.last(), crankDeg: P.lastQ().map((q) => q[0] * 180 / Math.PI) };
  if (op === 'check') {
    const c = space.check(P, vec(a.pose, 6), { meshes: a.meshes ?? true });
    return { stop: stop(c.stop), pose: P.last() };
  }
  if (op === 'report') {
    const r = P.solve(vec(a.pose, 6)); // transactional: on failure P stays
    if (!r.ok) return { reach: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) };
    const rep = space.collider.check(poseState(scene.rig, r), { margin: CLEAR }); // the meshes, no tables
    const pairs = [...rep.collisions.map((c) => ({ a: c.a, b: c.b, d: 0 })), ...rep.near.map((n) => ({ a: n.a, b: n.b, d: n.d }))];
    const joints = limits.violations(r.legs.map((l) => l.q), { partners: false })
      .map((j) => ({ leg: j.leg, joint: j.joint, past: Math.abs(j.qDeg - j.limitDeg) }));
    return { pairs, joints };
  }
  if (op === 'segment') {
    const r = space.segment(P, vec(a.to, 6), { meshes: a.meshes ?? true });
    return { pose: r.pose, u: r.u, stop: stop(r.stop) };
  }
  if (op === 'path') {
    if (!Array.isArray(a.poses) || !a.poses.length) throw new Error(`want a non-empty list of poses, got ${JSON.stringify(a.poses)}`);
    const r = space.certify(P, a.poses.map((p) => vec(p, 6)));
    return { pose: r.pose, index: r.index, u: r.u, stop: stop(r.stop) };
  }
  if (op === 'slice') {
    if (![0, 1, 2, 3, 4, 5].includes(a.axis) || ![-1, 1].includes(a.sign)) throw new Error(`axis 0..5 and sign ±1, got ${a.axis}, ${a.sign}`);
    const out = {};
    for (const y of space.slice(P, a.axis, a.sign)) if ('value' in y) out[y.pass] = { value: y.value, stop: stop(y.stop) };
    return out;
  }
  throw new Error(`unknown op ${op}`);
}

const say = (o) => process.stdout.write(`${JSON.stringify(o)}\n`);
say({ ready: true, signature: spaceSignature(scene.rig, scene.catalog, file, space.margin, ERR), margin: space.margin, err: ERR });
for await (const line of createInterface({ input: process.stdin })) {
  if (!line.trim()) continue;
  let req;
  try { req = JSON.parse(line); } catch (e) { say({ error: `bad JSON: ${e.message}` }); continue; }
  try { say({ id: req.id, ...answer(req) }); } catch (e) { say({ id: req.id, error: e.message }); }
}
