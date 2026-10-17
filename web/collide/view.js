// Collision inspection in the viewer: run the engine at a pose and show what
// touches what — colliding parts red, near misses amber, the rest ghosted,
// contact segments (red) and closest-point links (amber) drawn on top.
import { makeCollider } from './engine.js';
import { makeLimits, sweptState } from './limits.js';
import { makePlatform } from '../kin/platform.js';
import { poseState } from '../kin/placement.js';
import { CLEAR } from '../motion/kinematic.js';

const RED = '#ff2d2d', AMBER = '#ffb020';

export function attachCollision(viewer, org, rig, catalog, kin, limitsTable) {
  const { THREE, scene, render } = viewer;
  const geometries = new Map([...org.byId].map(([id, m]) => [id, m.geometry]));
  let collider = null; // BVHs are built on first use
  // The joint tables only: a report names the parts and gaps of every other
  // pair, the partners' too (their tables only say a range closes, at the
  // motion space's margin). A stale table (other leg geometry) -> mesh checks.
  let limits = null, stale = null;
  try { limits = limitsTable && makeLimits(limitsTable, rig); } catch (e) { stale = e.message; }
  const overlay = new THREE.Group();
  overlay.name = 'collision';
  scene.add(overlay);

  function clearOverlay() {
    for (const o of [...overlay.children]) {
      o.geometry.dispose();
      o.material.dispose();
      overlay.remove(o);
    }
  }

  function draw(flat, color, mode) {
    if (!flat.length) return;
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(flat, 3));
    const common = { color, depthTest: false, transparent: true };
    overlay.add(mode === 'points'
      ? new THREE.Points(g, new THREE.PointsMaterial({ ...common, size: 5, sizeAttenuation: false }))
      : new THREE.LineSegments(g, new THREE.LineBasicMaterial(common)));
    overlay.children.at(-1).renderOrder = 10;
  }

  function show(rep, ghost) {
    clearOverlay();
    org.reset(false);
    const hit = new Set(rep.collisions.flatMap((c) => [c.a, c.b]));
    const close = new Set(rep.near.flatMap((n) => [n.a, n.b]).filter((n) => !hit.has(n)));
    const rest = [...org.parts.keys()].filter((n) => !hit.has(n) && !close.has(n));
    org.style(rest, { opacity: ghost }, false);
    org.style([...close], { color: AMBER, opacity: 1 }, false);
    org.style([...hit], { color: RED, opacity: 1 }, false);
    const segs = rep.collisions.flatMap((c) => c.segs ?? []).flat();
    draw(segs, RED, 'lines');
    draw(segs, RED, 'points');
    draw(rep.near.flatMap((n) => [...n.pa, ...n.pb]), AMBER, 'lines');
    render();
  }

  const summary = (rep) => ({
    ok: true, minClearance: rep.minClearance,
    collisions: rep.collisions.map(({ kind, a, b, count, joint, leg, qDeg, limitDeg }) =>
      (kind === 'joint' ? { kind, leg, joint, qDeg, limitDeg, a, b } : { kind, a, b, count })),
    near: rep.near.slice(0, 12).map(({ kind, a, b, d }) => ({ kind, a, b, d: +d.toFixed(2) })),
  });

  // Check an arbitrary state (placement.js) and highlight it in place.
  function inspectState(state, { margin = CLEAR, ghost = 0.12 } = {}) {
    collider ??= makeCollider({ geometries, catalog, rig });
    const rep = collider.check(state, { margin, limits });
    show(rep, ghost);
    return summary(rep);
  }

  // Report a pose without touching the model (its own IK, nothing drawn):
  // e.g. a target pose while the model shows something else. Besides the
  // summary: state (placement.js, for drawing it elsewhere), contacts
  // ({a, b, segs: flat xyz pairs} per colliding pair) and per entry `at`, a
  // point to look at (contact centroid, joint center, or the gap's midpoint);
  // per collision `bearing`, the chain index of the joint two bodies share
  // (contact inside its bearing zone is by design; with `leg`), else -1.
  let probe = null;
  function report(pose, { margin = CLEAR } = {}) {
    probe ??= makePlatform(rig);
    probe.reset();
    const r = probe.solve(pose);
    if (!r.ok) return { ok: false, unreachable: r.legs.flatMap((l, i) => (l.ok ? [] : [i])) };
    collider ??= makeCollider({ geometries, catalog, rig });
    const state = poseState(rig, r), rep = collider.check(state, { margin, limits }), out = summary(rep);
    const joint = ({ leg, joint: name }) => {
      const j = rig.chain.indexOf(name), J = rig.legs[leg].joints[j], { R, t } = state.legT[leg][j];
      return [0, 1, 2].map((k) => R[3 * k] * J.point[0] + R[3 * k + 1] * J.point[1] + R[3 * k + 2] * J.point[2] + t[k]);
    };
    out.collisions.forEach((c, i) => {
      const r = rep.collisions[i];
      c.at = c.kind === 'joint' ? joint(c) : r.center;
      c.bearing = c.kind === 'joint' ? rig.chain.indexOf(c.joint) : r.bearing ?? -1;
      if (r.bearing >= 0) c.leg = r.leg;
    });
    out.near.forEach((x, i) => { x.at = rep.near[i].pa.map((p, k) => (p + rep.near[i].pb[k]) / 2); });
    return { ...out, state, contacts: rep.collisions.filter((c) => c.segs?.length).map(({ a, b, segs }) => ({ a, b, segs: segs.flat() })) };
  }

  // Pose (relative to home) -> report summary; parts are highlighted in place.
  function inspect(pose, opts) {
    const out = kin.setPose(pose);
    if (!out.ok) return { ok: false, unreachable: out.failed };
    return inspectState(poseState(rig, kin.last()), opts);
  }

  // One joint turned alone from the CAD state, its two bodies checked by
  // mesh (the swept range is what this reproduces): joint-limit inspection.
  function inspectJoint(leg, joint, qDeg, opts) {
    const j = rig.chain.indexOf(joint);
    if (j < 0) throw new Error(`unknown joint ${joint} (one of ${rig.chain})`);
    if (!rig.legs[leg]) throw new Error(`unknown leg ${leg} (0..${rig.legs.length - 1})`);
    const state = sweptState(rig, leg, j, qDeg);
    kin.applyState(state);
    collider ??= makeCollider({ geometries, catalog, rig });
    const only = (A, B) => A.leg === leg && B.leg === leg
      && Math.min(A.chain, B.chain) === j && Math.max(A.chain, B.chain) === j + 1;
    const rep = collider.check(state, { only });
    show(rep, opts?.ghost ?? 0.12);
    return rep.collisions.map(({ a, b, count }) => ({ a, b, count }));
  }

  function clear() {
    clearOverlay();
    org.reset();
  }

  return { inspect, inspectState, inspectJoint, report, clear, limits: !!limits, stale };
}
