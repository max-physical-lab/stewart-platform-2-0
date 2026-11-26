// The rally's wall in the replay scene (run.meta.wall; a script's or a ball's run has none).
// The rally's wall (run.meta.wall: distance m from the plate's center, azimuth deg, aim height m): a translucent face
// 1.2 m wide, from the plate's level to 0.5 m over the aim, and the aim's mark. Replaces `old` (or removes it: none).
export function showWall(v, rig, w, old) {
  const { THREE, scene } = v;
  if (old) { scene.remove(old); old.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); }
  if (!w) { v.render(); return null; }
  const c = rig.platform.center, a = (w.azimuth * Math.PI) / 180, d = w.distance * 1000, h = (w.height + 0.5) * 1000;
  const g = new THREE.Group();
  const face = new THREE.Mesh(new THREE.PlaneGeometry(1200, h),
    new THREE.MeshStandardMaterial({ color: '#9aa4ae', transparent: true, opacity: 0.35, side: THREE.DoubleSide }));
  face.position.set(0, 0, h / 2);
  face.rotation.set(Math.PI / 2, 0, 0); // the plane's normal along the group's y: toward the machine
  const mark = new THREE.Mesh(new THREE.RingGeometry(25, 32, 40), new THREE.MeshBasicMaterial({ color: '#e64a3a', side: THREE.DoubleSide }));
  mark.position.set(0, -1, w.height * 1000 + 100);
  mark.rotation.set(Math.PI / 2, 0, 0);
  g.add(face, mark);
  g.position.set(c[0] + d * Math.cos(a), c[1] + d * Math.sin(a), c[2]);
  g.rotation.set(0, 0, a - Math.PI / 2); // the group's y toward the wall's azimuth: its face across it
  scene.add(g);
  v.render();
  return g;
}
