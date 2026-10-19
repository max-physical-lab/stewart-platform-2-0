// The slingshot: with Aim on (the Disturb card), press on the plate's top,
// pull back and release — the load goes from where it was released toward
// the point pressed, its size by the pull (model.js pull: linear to the
// slider's top at PULL mm). The pull is read in the vertical plane through
// the point that faces the camera, so up/down is z and left/right the
// camera's right: turn the view for another azimuth. A weight is set down
// where the plate is clicked. While aiming, a press on the plate is the
// slingshot's (the view does not orbit, no part is picked); elsewhere the
// view is as ever. Escape or a second finger cancels.
import { pull } from './model.js';

// v: the viewer; loads: draw.js (onTop, plateNormal, preview); radius: the plate's (mm);
// card: {aiming(), kind(), aimed(a)}; tip: a DOM label that follows the pointer
export function attachSling(v, loads, radius, card, controls) {
  const { THREE } = v, canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  const tip = document.createElement('div');
  tip.className = 'sling-tip';
  tip.hidden = true;
  document.body.append(tip);
  let grab = null; // {id, P (world), xy (plate mm), plane, top (the size at full pull), unit, weight}

  function rayAt(e) {
    const r = canvas.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.ray;
  }
  function onPlate(e) { // the pressed point on the plate's top: {P, xy} | null
    const n = loads.plateNormal(), c = loads.onTop([0, 0]);
    const p = rayAt(e).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, c), new THREE.Vector3());
    if (!p) return null;
    const off = p.clone().sub(c), ex = loads.onTop([1, 0]).sub(c), ey = loads.onTop([0, 1]).sub(c);
    const xy = [off.dot(ex), off.dot(ey)];
    return Math.hypot(...xy) <= radius ? { P: p, xy } : null;
  }
  function end() {
    grab = null;
    tip.hidden = true;
    loads.preview(null);
    if (controls) controls.enabled = true;
  }

  // capture: before the orbit controls and the part picker see the press
  canvas.parentElement.addEventListener('pointerdown', (e) => {
    if (grab && e.isPrimary) end(); // a release that never came (let go over another window)
    if (e.target !== canvas || !card.aiming() || !e.isPrimary || e.button !== 0) return;
    const k = card.kind(), hit = k && onPlate(e);
    if (!hit) return;
    e.stopPropagation();
    e.preventDefault();
    const cam = new THREE.Vector3().subVectors(v.camera.position, hit.P).setZ(0);
    if (cam.lengthSq() < 1e-6) cam.set(0, 1, 0); // straight down: pull in x, z
    grab = { id: e.pointerId, P: hit.P, xy: hit.xy, weight: k.mass !== undefined, top: k.top, unit: k.unit,
      plane: new THREE.Plane().setFromNormalAndCoplanarPoint(cam.normalize(), hit.P) };
    if (controls) controls.enabled = false;
    show(e, grab.weight ? `${k.mass} kg here` : 'pull back');
  }, true);
  window.addEventListener('pointermove', (e) => {
    if (!grab || e.pointerId !== grab.id || grab.weight) return;
    const p = aim(e);
    if (p) { loads.preview(grab.P, p.dir, p.length); show(e, `${p.size} ${grab.unit}`); } else { loads.preview(null); show(e, 'pull back'); }
  });
  window.addEventListener('pointerup', (e) => { // the window's: a release off the canvas (a sheet over it) still lands
    if (!grab || e.pointerId !== grab.id) return;
    const g = grab, p = g.weight ? null : aim(e);
    end();
    if (g.weight) card.aimed({ at: g.xy });
    else if (p) card.aimed({ at: g.xy, dir: p.dir, size: p.size });
  });
  canvas.addEventListener('pointercancel', end);
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape') end(); });
  window.addEventListener('pointerdown', (e) => { // a second finger: cancelled, and not the orbit's either
    if (grab && !e.isPrimary) { end(); e.stopPropagation(); }
  }, true);

  function aim(e) {
    const q = rayAt(e).intersectPlane(grab.plane, new THREE.Vector3());
    return q && pull(grab.P.toArray(), q.toArray(), grab.top);
  }
  function show(e, text) {
    tip.textContent = text;
    tip.style.left = `${e.clientX + 14}px`;
    tip.style.top = `${e.clientY + 14}px`;
    tip.hidden = false;
  }
  return { cancel: end };
}
