// What is under the pointer, for the hand gestures (gesture.js): the ball (a sphere at the frame's ball), the plate
// (its top, within the radius; the outer RIM_FRAC of it, or any press with Alt, is the twist's), or the table (a part
// of the machine's frame, when nothing nearer is hit). Plus the planes a drag is read in and the plate's radius on the
// screen (px: a drag's length is measured against it). Geometry only: the picks carry the press point P (world mm), the
// plate point xy (mm) and a surface normal n.
import { BATCHED } from '../../shared/batch.js';

export const RIM_FRAC = 0.82; // of the plate's radius: beyond it a press is a twist

// v: the viewer; loads: draw.js (onTop, plateNormal); radius: the plate's (mm); parts: the model's (app.parts);
// ball(): {pos [x, y, z] mm, radius} | null
export function makePicker(v, loads, radius, parts, ball) {
  const { THREE } = v, canvas = v.renderer.domElement, ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  ray.layers.enable(BATCHED);
  const visible = (o) => { for (; o; o = o.parent) if (!o.visible) return false; return true; };

  const rayAt = (e) => {
    const r = canvas.getBoundingClientRect();
    ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, v.camera);
    return ray.ray;
  };
  function plateXY(e) { // the pointer on the plate's plane: {P, xy} (anywhere on the plane)
    const n = loads.plateNormal(), c = loads.onTop([0, 0]);
    const p = rayAt(e).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, c), new THREE.Vector3());
    if (!p) return null;
    const off = p.clone().sub(c), ex = loads.onTop([1, 0]).sub(c), ey = loads.onTop([0, 1]).sub(c);
    return { P: p, xy: [off.dot(ex), off.dot(ey)] };
  }
  const flat = (e, z) => rayAt(e).intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -z), new THREE.Vector3());
  // the plate's radius on the screen (px, CSS): its top's centre and rim projected — what a drag's length is measured against
  function radiusPx() {
    const r = canvas.getBoundingClientRect(), a = loads.onTop([0, 0]).project(v.camera), b = loads.onTop([radius, 0]).project(v.camera);
    return Math.hypot((b.x - a.x) * r.width / 2, (b.y - a.y) * r.height / 2);
  }
  let frame = []; // the frame's meshes (the table), found once: a ray against the whole model is for clicks, not for hovers
  function tableAt(e) { // the machine's frame under the pointer (off the plate and the ball)
    if (!frame.length) parts.root.traverse((o) => { if (o.isMesh && o.userData.name?.startsWith('frame/')) frame.push(o); });
    rayAt(e);
    const h = ray.intersectObjects(frame, false).find((x) => visible(x.object) && x.object.material.opacity >= 0.5);
    return h && { P: h.point.clone(), n: new THREE.Vector3(0, 0, 1), mesh: h.object };
  }

  return {
    rayAt, plateXY, flat, radiusPx, forget: () => { frame = []; },
    // {key: ball | rim | plate | table, P, xy?, n, over (the ball/table's mesh)} | null
    pick(e) {
      const b = ball(), r = rayAt(e);
      const onBall = b && r.intersectSphere(new THREE.Sphere(new THREE.Vector3(...b.pos), b.radius * 1.15), new THREE.Vector3());
      if (onBall) return { key: 'ball', P: onBall, n: onBall.clone().sub(new THREE.Vector3(...b.pos)).normalize(), center: b.pos, radius: b.radius };
      const p = plateXY(e);
      if (p && Math.hypot(...p.xy) <= radius) {
        const rim = e.altKey || Math.hypot(...p.xy) > RIM_FRAC * radius;
        return { key: rim ? 'rim' : 'plate', ...p, n: loads.plateNormal() };
      }
      const t = tableAt(e);
      return t && { key: 'table', ...t };
    },
  };
}
