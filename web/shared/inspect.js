// Collision inspection in the viewer, answered by the host (host/tools/inspect.py:
// space/'s exact-mesh collider and joint tables, in Python): this module only
// asks and draws — colliding parts red, near misses amber, the rest ghosted,
// contact segments (red) and closest-point links (amber) on top. No collider
// runs in the browser. Adds no input handlers (the agent page is read-only).
import { token } from 'hwc/shared/tokens.js';

// The opacity of the parts a check leaves ghosted (the rest): one owner for every page's inspection (control's ghost toggle reads it too)
export const GHOST = 0.12;

// Where the questions go: the page's own hub (a relative URL), or the origin a page whose line can move to a sibling hub gives
// (askAt: control's hubTarget.origin; shared/ does not import control/). Read at each question, so a switch redirects the next one.
let origin = () => '';
export const askAt = (f) => {
  origin = f;
};

// A question to the host: GET with no body, else POST of JSON. Rejects with
// the host's reason (a 400 is the question's fault: {error}), or once
// `timeout` ms pass unanswered or `signal` aborts (none: it waits).
export async function ask(what, body, { timeout = undefined, signal = timeout ? AbortSignal.timeout(timeout) : undefined } = {}) {
  const at = origin();
  const r = await fetch(at ? `${at}/api/${what}` : `./api/${what}`, body === undefined ? { signal }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  const out = await r.json().catch((e) => { // an answer that cannot be read is none (never a refusal)
    if (r.ok)
      throw e;
    return { error: `HTTP ${r.status} (is the page served by \`npm run serve\`?)` };
  });
  if (!r.ok)
    throw new Error(out.error ?? `HTTP ${r.status}`);
  return out;
}

// A report as the host sends it; JSON has no infinity: no clearance under the margin arrives as null, read here as
// Infinity (the pages' >margin sentinel). No minClearance at all is unknown, never that sentinel: an error.
const unpack = (rep) => {
  if (rep.ok && rep.minClearance === undefined)
    throw new Error('the host report has no minClearance (an older host?)');
  return rep.ok ? { ...rep, minClearance: rep.minClearance ?? Infinity } : rep;
};

export function attachInspect(viewer, org, kin) {
  const { THREE, scene, render } = viewer;
  const overlay = new THREE.Group();
  overlay.name = 'collision';
  scene.add(overlay);
  let info = null; // the host's assumptions (margin, joint tables), asked until answered
  const hello = () => (info ??= ask('inspect').catch((e) => {
    info = null;
    throw e;
  }));
  let gen = 0; // bumped by every question and clear(): an answer for an older one is not drawn

  function clearOverlay() {
    for (const o of [...overlay.children]) {
      o.geometry.dispose();
      o.material.dispose();
      overlay.remove(o);
    }
  }

  function draw(flat, color, mode) {
    if (!flat.length)
      return;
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
    const red = token('--heat-hot'), amber = token('--amber'); // the contact and the near miss, the theme's
    const hit = new Set(rep.collisions.flatMap((c) => [c.a, c.b]));
    const close = new Set(rep.near.flatMap((n) => [n.a, n.b]).filter((n) => !hit.has(n)));
    const rest = [...org.parts.keys()].filter((n) => !hit.has(n) && !close.has(n));
    org.style(rest, { opacity: ghost }, false);
    org.style([...close], { color: amber, opacity: 1 }, false);
    org.style([...hit], { color: red, opacity: 1 }, false);
    const segs = rep.contacts.flatMap((c) => c.segs);
    draw(segs, red, 'lines');
    draw(segs, red, 'points');
    draw(rep.near.flatMap((n) => [...n.pa, ...n.pb]), amber, 'lines');
    render();
  }

  // The report at a pose on the host's own IK (from zero), nothing drawn: e.g.
  // a target while the model shows something else (space/report.py fields).
  const report = async (pose) => unpack(await ask('report', { pose }));

  // Pose -> the report, its findings highlighted on the model (placed at
  // pose by the caller: twin.inspect awaits kin.setPose first).
  async function inspect(pose, { ghost = GHOST } = {}) {
    const my = ++gen, rep = await report(pose);
    if (rep.ok && my === gen)
      show(rep, ghost);
    return rep;
  }

  // One joint turned alone from the CAD state, its two bodies checked by mesh
  // (the swept range is what this reproduces): joint-limit inspection.
  async function inspectJoint(leg, joint, qDeg, { ghost = GHOST } = {}) {
    const my = ++gen, rep = unpack(await ask('joint', { leg, joint, qDeg }));
    if (my === gen) {
      kin.applyState({ place: new Map(Object.entries(rep.state)) });
      show(rep, ghost);
    }
    return rep.collisions.map(({ a, b, count }) => ({ a, b, count }));
  }

  function clear() {
    gen++;
    clearOverlay();
    org.reset();
  }

  // The model moved on its own (twin.setPose): an answer still out is for another pose.
  const forget = () => {
    gen++;
  };

  return { inspect, inspectJoint, report, clear, forget, hello };
}
