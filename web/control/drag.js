// Drag the plate in the 3D view (Stream and Move): press on the platform
// and drag — it slides in the horizontal plane through the grabbed point,
// Shift lifts it (a vertical plane facing the camera), Alt (Option) turns it
// about its center. The pose under the pointer is the target, one an
// animation frame (onDrag), and the drop's (onDrop): in Stream each is
// streamed and the host walks it along the wall (space/project.py slide:
// the machine slides where the plate is dragged past it); in Move it sets
// the target for Go. While it drags, the orbit is off; a press elsewhere
// orbits as before, and a press that does not travel is the pick's click
// (pick.js). The arithmetic is dragmath.js; no geometry here but the
// platform's ids and center (rig.json).
import { BATCHED } from '../shared/batch.js';
import { dragKind, dragPlane, dragPose, planeHit } from './dragmath.js';

const TRAVEL = 5; // px before a press on the plate is a drag (less: a click, pick.js)

// active() -> a drag may start (a slider mode, powered, connected); pose() -> the target now;
// onDrag(pose) while it drags, onDrop(pose) when it ends.
export function attachDrag(app, camera, { active, pose, onDrag, onDrop }) {
  const { v, parts, rig } = app, { THREE } = v;
  const canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  ray.layers.enable(BATCHED);
  const plate = new Set(rig.platform.ids);
  let press = null, frame = 0, next = null; // press: the grab; next: the pose waiting for the frame

  function rayAt(x, y) {
    const r = canvas.getBoundingClientRect();
    ndc.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.ray;
  }
  const visible = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };
  // the first hit on the platform, if nothing opaque is in front of it (clear bodies are looked through)
  function grabAt(x, y) {
    rayAt(x, y);
    for (const h of ray.intersectObject(parts.root, true)) {
      if (!h.object.isMesh || !visible(h.object)) continue;
      if (plate.has(h.object.userData.id)) return h.point.toArray();
      if ((h.object.userData.opacity ?? 1) >= 1 && h.object.material.opacity >= 1) return null;
    }
    return null;
  }

  function send(p) {
    next = p;
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; if (next) onDrag(next); next = null; });
  }

  canvas.addEventListener('pointerdown', (e) => { // capture: before the orbit's own press
    if (!e.isPrimary || e.button !== 0 || !active()) return;
    const grab = grabAt(e.clientX, e.clientY);
    if (!grab) return;
    const start = pose(), kind = dragKind(e);
    const c = rig.platform.center;
    const plane = dragPlane(kind, grab, v.camera.position.toArray());
    if (!plane) return;
    press = { id: e.pointerId, x: e.clientX, y: e.clientY, grab, start, kind, plane, moved: false, last: null,
      center: [c[0] + start[0], c[1] + start[1], c[2] + start[2]] };
    camera.stop();
    camera.controls.enabled = false;
    canvas.setPointerCapture(e.pointerId);
  }, { capture: true });

  canvas.addEventListener('pointermove', (e) => {
    if (!press || e.pointerId !== press.id) return;
    if (!press.moved && Math.hypot(e.clientX - press.x, e.clientY - press.y) < TRAVEL) return;
    press.moved = true;
    const r = rayAt(e.clientX, e.clientY);
    const at = planeHit(r.origin.toArray(), r.direction.toArray(), press.plane.point, press.plane.normal);
    if (at) send(press.last = dragPose(press.start, press.kind, press.grab, at, press.center));
  });

  function end(e, drop) {
    if (!press || e.pointerId !== press.id) return;
    const p = press;
    press = null;
    camera.controls.enabled = true;
    if (canvas.hasPointerCapture(e.pointerId)) canvas.releasePointerCapture(e.pointerId);
    if (!p.moved) return; // a click: the pick's
    cancelAnimationFrame(frame);
    frame = 0;
    next = null;
    if (drop && p.last) onDrop(p.last); // the pointer's pose: the Target may have kept its last reachable one
  }
  canvas.addEventListener('pointerup', (e) => end(e, true));
  canvas.addEventListener('pointercancel', (e) => end(e, false));
  return { dragging: () => !!press?.moved };
}
