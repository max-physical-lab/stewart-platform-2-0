// What the hand gestures draw in the 3D view (gesture.js): the plate's highlight under the cursor, the charge ring of
// a hit filling around the press, and the push's arrow — thicker and longer with the force. Nothing animates by
// itself: each call draws once (the gesture drives its own frames while a button is down). The plate's pose and the
// press point come from draw.js (loads.onTop, plateNormal).
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export function makeHud(v, loads, radius) {
  const { THREE } = v, up = new THREE.Vector3(0, 0, 1);
  const group = new THREE.Group();
  group.name = 'gesture-hud';
  v.scene.add(group);
  const mat = (opacity) => new THREE.MeshBasicMaterial({ transparent: true, opacity, depthTest: false, side: THREE.DoubleSide });
  const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 64), mat(0.18));
  const rim = new THREE.Mesh(new THREE.RingGeometry(radius - 4, radius, 96), mat(0.95));
  const ringM = new THREE.Mesh(new THREE.BufferGeometry(), mat(0.95));
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 1, 16), mat(0.9));
  const head = new THREE.Mesh(new THREE.ConeGeometry(1, 1, 24), mat(0.9));
  const arrow = new THREE.Group();
  arrow.add(shaft, head);
  for (const o of [disc, rim, ringM, arrow, shaft, head]) { o.visible = false; o.renderOrder = 5; }
  group.add(disc, rim, ringM, arrow);

  const paint = () => {
    for (const m of [disc, rim]) m.material.color.set(token('--accent') || '#c80');
    arrow.children.forEach((m) => m.material.color.set(token('--red') || '#e5484d'));
  };
  paint();
  v.stage.watchTheme(() => { paint(); v.render(); });

  const normal = () => loads.plateNormal();
  const aboveTop = (xy, lift = 0.6) => loads.onTop(xy).addScaledVector(normal(), lift);
  const face = (o) => o.quaternion.setFromUnitVectors(up, normal());

  return {
    // the plate lit (the cursor is on it, or not)
    hover(on) {
      disc.visible = rim.visible = on;
      if (on) for (const o of [disc, rim]) { o.position.copy(aboveTop([0, 0])); face(o); }
      v.render();
    },
    // the hit's charge ring around the press at plate point xy (mm): a sweep (rad) filled, red when full; null hides
    ring(xy, sweep, full) {
      if (!xy) { ringM.visible = false; v.render(); return; }
      ringM.geometry.dispose();
      ringM.geometry = new THREE.RingGeometry(12, 19, 48, 1, Math.PI / 2, -Math.max(0.02, sweep));
      ringM.material.color.set(full ? token('--red') || '#e5484d' : token('--accent') || '#c80');
      ringM.position.copy(aboveTop(xy, 1.2));
      face(ringM);
      ringM.visible = true;
      v.render();
    },
    // the push's arrow: from the press P (world), along dir (unit, world), `len` mm long and `thick` mm wide; null hides
    arrow(P, dir, len, thick) {
      if (!P) { arrow.visible = false; shaft.visible = head.visible = false; v.render(); return; }
      const d = new THREE.Vector3(...dir).normalize(), headLen = Math.min(18, 0.4 * len);
      arrow.position.copy(P);
      arrow.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d); // the meshes point up the group's y
      shaft.scale.set(thick / 2, len - headLen, thick / 2);
      shaft.position.set(0, (len - headLen) / 2, 0);
      head.scale.set(thick * 1.6, headLen, thick * 1.6);
      head.position.set(0, len - headLen / 2, 0);
      arrow.visible = shaft.visible = head.visible = true;
      v.render();
    },
    dispose() { v.scene.remove(group); },
  };
}
