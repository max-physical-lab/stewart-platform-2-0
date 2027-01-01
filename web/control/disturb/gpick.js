// What is under the pointer, for the hand gestures (gesture.js): the ball (a sphere at the frame's ball) or the plate (its top, within
// the radius). Plus the planes a drag is read in and the plate's radius on the screen (px: a drag's length is measured against it).
// Geometry only: a pick carries the press point P (world mm), the plate point xy (mm), a surface normal n and, on the ball, the
// direction a hit sends it (away from the hand: horizontal).
import { pointRay } from 'hwc/control/ray.js';

// v: the viewer; loads: draw.js (onTop, plateNormal); radius: the plate's (mm); ball(): {pos [x, y, z] mm, radius} | null
export function makePicker(v, loads, radius, ball) {
  const { THREE } = v, canvas = v.renderer.domElement, picker = pointRay(v);
  const rayAt = (e) => picker.aim(e.clientX, e.clientY).ray;
  function plateXY(e) { // the pointer on the plate's plane: {P, xy} (anywhere on the plane)
    const n = loads.plateNormal(), c = loads.onTop([0, 0]);
    const p = rayAt(e).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, c), new THREE.Vector3());
    if (!p)
      return null;
    const off = p.clone().sub(c), ex = loads.onTop([1, 0]).sub(c), ey = loads.onTop([0, 1]).sub(c);
    return { P: p, xy: [off.dot(ex), off.dot(ey)] };
  }
  const flat = (e, z) => rayAt(e).intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -z), new THREE.Vector3());
  // the plate's radius on the screen (px, CSS): its top's centre and rim projected — what a drag's length is measured against
  function radiusPx() {
    const r = canvas.getBoundingClientRect(), a = loads.onTop([0, 0]).project(v.camera), b = loads.onTop([radius, 0]).project(v.camera);
    return Math.hypot((b.x - a.x) * r.width / 2, (b.y - a.y) * r.height / 2);
  }
  // the way a hit sends the ball: the pressed point's normal reversed, flattened onto the table; a press on its very top goes the
  // way the ray looks
  function awayFrom(n, ray) {
    const d = new THREE.Vector3(-n.x, -n.y, 0);
    if (d.length() < 0.2)
      d.set(ray.direction.x, ray.direction.y, 0);
    return d.normalize();
  }

  return {
    rayAt, plateXY, flat, radiusPx,
    // {key: ball | plate, P, xy?, n, dir? (the ball's hit)} | null; `balls` false: the ball is not grabbable (Rotate turns the plate under it)
    pick(e, balls = true) {
      const b = balls && ball(), r = rayAt(e);
      const onBall = b && r.intersectSphere(new THREE.Sphere(new THREE.Vector3(...b.pos), b.radius * 1.15), new THREE.Vector3());
      if (onBall) {
        const n = onBall.clone().sub(new THREE.Vector3(...b.pos)).normalize();
        return { key: 'ball', P: onBall, n, dir: awayFrom(n, r).toArray(), center: b.pos, radius: b.radius };
      }
      const p = plateXY(e);
      return p && Math.hypot(...p.xy) <= radius ? { key: 'plate', ...p, n: loads.plateNormal() } : null;
    },
  };
}
