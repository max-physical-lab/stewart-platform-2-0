// The ball's path over the last second (Catch mode): a line through its
// centers, in the scene's frame (mm). Not in the camera window's shot. No
// input handling.
const SPAN = 1.0; // s of path kept
const MAX = 512; // points (frames come at ~60 Hz: room to spare)

// Keep the points of the last `span` s: [t, x, y, z] in time order.
export function keep(points, t, span = SPAN) {
  let i = 0;
  while (i < points.length && t - points[i][0] > span) i++;
  return i ? points.slice(i) : points;
}

export function makeTrail(v) {
  const { THREE, scene } = v;
  const pos = new Float32Array(3 * MAX);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setDrawRange(0, 0);
  const css = getComputedStyle(document.documentElement).getPropertyValue('--sky').trim();
  const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: css || '#7cc3ee', transparent: true, opacity: 0.8 }));
  line.frustumCulled = false;
  line.userData.inShot = false;
  scene.add(line);
  let points = [];

  function draw() {
    points.forEach(([, x, y, z], i) => pos.set([x, y, z], 3 * i));
    geo.setDrawRange(0, points.length);
    geo.attributes.position.needsUpdate = true;
  }

  return {
    // t: sim s; world: ball center mm | null (a gap: the path starts over)
    push(t, world) {
      if (!world) points = [];
      else {
        if (points.length && t < points.at(-1)[0]) points = []; // a new run
        points = keep([...points, [t, ...world]], t).slice(-MAX);
      }
      draw();
    },
    clear() { points = []; draw(); },
    show(on) { line.visible = on; },
    dispose() { scene.remove(line); geo.dispose(); },
  };
}
