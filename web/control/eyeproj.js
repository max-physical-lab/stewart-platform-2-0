// The pinhole of the camera under the cover (eyeview.js draws it): the lens's focal length in sensor pixels, the world ray
// through a sensor pixel, the NDC of a world point seen by the camera (three's lookAt and perspective, written out), and the
// throttle of a moving model's shots. Pure: no DOM, no three; the camera is rig JSON's `camera` (twin/camera.py).
// Its numbers are three's: tests/control_eyeview.test.mjs checks them against three's own project().

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = (a) => {
  const r = Math.hypot(...a);
  return a.map((x) => x / r);
};

// the focal length of the lens, in sensor pixels: half the sensor's height over the half-angle of the vertical FOV (degrees)
export const lensPx = (rh, fovVDeg) => rh / 2 / Math.tan((fovVDeg * Math.PI) / 360);

// the world direction (unit-length in the camera's frame, not normalized) of the ray through sensor pixel [u, v] (x right, y down)
export function pixelDir(cam, [u, v]) {
  const [rw, rh] = cam.resolution, f = lensPx(rh, cam.fov_v_deg);
  return cam.dir.map((d, i) => d + cam.right[i] * ((u - rw / 2) / f) - cam.up[i] * ((v - rh / 2) / f));
}

// the NDC [x, y] (-1..1, y up) at which a world point lands on the view: three's lookAt basis (z = -dir, x = up × z, y = z × x)
// and its perspective (x scaled by 1/aspect, both by 1/tan(fov/2), divided by the depth -z)
export function ndcOf(point, cam) {
  const [rw, rh] = cam.resolution, z = unit(cam.dir.map((d) => -d)), x = unit(cross(cam.up, z)), y = cross(z, x);
  const p = point.map((c, i) => c - cam.position[i]);
  const t = Math.tan((cam.fov_v_deg * Math.PI) / 360), depth = -dot(p, z);
  return [dot(p, x) / (rw / rh) / t / depth, dot(p, y) / t / depth];
}

// how many draws to hold back a moving model's next shot: the shots are at least `shotMs` apart; a shot held back with the
// shadow map pending waits one draw (the draw that redraws the shadow map is not shared with a shot); 0 shoots now
export function holdDraws(sinceMs, shotMs, shadowPending) {
  return sinceMs < shotMs ? shotMs - sinceMs : shadowPending && sinceMs < 2 * shotMs ? 1 : 0;
}
