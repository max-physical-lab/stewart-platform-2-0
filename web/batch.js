// Draw-call batching of the model: the parts of one rigid set (kin/placement.js
// rigidSets: the frame, the plate, each leg body, each pulley group) that look
// alike (same finish, shadow flags; colors become vertex colors) are drawn as
// one merged mesh, ~110 draws per pass instead of ~600. The parts stay the
// model: their meshes keep names, materials, visibility, geometry and
// raycasting (a batch mesh is not hit: userData.batch, raycast is a no-op);
// while their batch draws them they are only moved to layer BATCHED, which no
// camera draws (main, shadow and camera-window passes skip them before any
// work: no frustum test, no GPU upload of their geometry) — a Raycaster that
// picks parts enables it (control/pick.js).
// sync() before each draw (viewer pass): a batch draws only while every part
// in it is as it was when batched (color, finish, opacity, emissive glow,
// visibility of the part and its groups, shadow flags) and still placed with
// the set's first part; otherwise its own parts draw, until restored. The
// check reads the parts' state, so any module may style a part directly
// (parts.js style, pick.js glow, eyecam's emissive mute).
export const BATCHED = 1; // the layer of parts their batch draws
const TRANSPARENT_SKIP = true; // see-through parts keep their own draw: sorted by depth one by one

// A part's look into out[o..o+N): color, then what equal looks share a batch by
// (emissive, finish, opacity, flags, side, mesh flags). Spelled out: it runs
// for every batched part before every draw.
const N = 19;
function read(mesh, out, o) {
  const m = mesh.material, c = m.color, e = m.emissive;
  out[o] = c.r; out[o + 1] = c.g; out[o + 2] = c.b;
  out[o + 3] = e.r; out[o + 4] = e.g; out[o + 5] = e.b;
  out[o + 6] = m.roughness; out[o + 7] = m.metalness; out[o + 8] = m.envMapIntensity;
  out[o + 9] = m.opacity; out[o + 10] = m.emissiveIntensity;
  out[o + 11] = m.transparent ? 1 : 0; out[o + 12] = m.depthWrite ? 1 : 0; out[o + 13] = m.wireframe ? 1 : 0;
  out[o + 14] = m.flatShading ? 1 : 0; out[o + 15] = m.vertexColors ? 1 : 0; out[o + 16] = m.side;
  out[o + 17] = (mesh.visible ? 1 : 0) + (mesh.castShadow ? 2 : 0) + (mesh.receiveShadow ? 4 : 0);
  out[o + 18] = m.alphaTest;
}

// a material that can share a batch: a plain MeshStandardMaterial without maps
const plain = (m) => m?.isMeshStandardMaterial && !m.map && !m.alphaMap && !m.normalMap
  && !m.roughnessMap && !m.metalnessMap && !m.emissiveMap && !m.aoMap && !m.lightMap
  && !m.vertexColors;

// position, normal, vertex color (the part's linear color) and index of the parts, merged
function merge(THREE, meshes) {
  let nv = 0, ni = 0;
  for (const { geometry: g } of meshes) { nv += g.attributes.position.count; ni += g.index.count; }
  const pos = new Float32Array(nv * 3), nor = new Float32Array(nv * 3), col = new Float32Array(nv * 3);
  const idx = nv > 65535 ? new Uint32Array(ni) : new Uint16Array(ni);
  let v = 0, i = 0;
  const copy = (attr, dst) => {
    if (!attr.isInterleavedBufferAttribute && attr.itemSize === 3 && attr.array instanceof Float32Array
      && !attr.normalized && attr.array.length === attr.count * 3) dst.set(attr.array, v * 3);
    else for (let k = 0; k < attr.count; k++) dst.set([attr.getX(k), attr.getY(k), attr.getZ(k)], (v + k) * 3);
  };
  for (const m of meshes) {
    const g = m.geometry, n = g.attributes.position.count, { r, g: gg, b } = m.material.color;
    copy(g.attributes.position, pos);
    copy(g.attributes.normal, nor);
    for (let k = 0; k < n; k++) { col[3 * (v + k)] = r; col[3 * (v + k) + 1] = gg; col[3 * (v + k) + 2] = b; }
    const src = g.index;
    for (let k = 0; k < src.count; k++) idx[i + k] = src.getX(k) + v;
    v += n;
    i += src.count;
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(nor, 3));
  out.setAttribute('color', new THREE.BufferAttribute(col, 3));
  out.setIndex(new THREE.BufferAttribute(idx, 1));
  out.computeBoundingSphere();
  out.computeBoundingBox();
  return out;
}

// byId: part id -> Mesh (in the model's group tree); sets: [{key, ids}]
// (rigidSets). Returns {sync, batches, stats}; batch meshes go into the
// model's top group (the scene's child above the parts).
export function batchModel(THREE, byId, sets) {
  const first = byId.values().next().value;
  let top = first;
  while (top.parent?.parent) top = top.parent;
  const holder = new THREE.Group();
  holder.name = 'batches';
  top.add(holder);
  const sig = new Float64Array(N);
  const batches = [];
  for (const { key, ids } of sets) {
    const looks = new Map(); // look key -> meshes
    for (const id of ids) {
      const m = byId.get(id);
      if (!m) throw new Error(`batch: part ${id} missing from the model`);
      if (!plain(m.material) || !m.geometry.index || !m.geometry.attributes.normal) continue;
      if (TRANSPARENT_SKIP && m.material.transparent) continue;
      read(m, sig, 0);
      const look = Array.from(sig.subarray(3)).join(',');
      if (!looks.has(look)) looks.set(look, []);
      looks.get(look).push(m);
    }
    for (const members of looks.values()) {
      if (members.length < 2) continue; // one part: nothing to save
      const ref = members[0];
      const material = ref.material.clone();
      material.color.setRGB(1, 1, 1);
      material.vertexColors = true;
      const mesh = new THREE.Mesh(merge(THREE, members), material);
      Object.assign(mesh, { name: `${key}:${ref.userData.finish ?? material.uuid.slice(0, 4)}`,
        matrixAutoUpdate: false, castShadow: ref.castShadow, receiveShadow: ref.receiveShadow, visible: false });
      mesh.raycast = () => {}; // picking hits the parts
      mesh.userData = { batch: true, ids: members.map((m) => m.userData.id) };
      holder.add(mesh);
      const base = new Float64Array(N * members.length);
      members.forEach((m, k) => read(m, base, k * N));
      const groups = new Set();
      for (const m of members) for (let o = m.parent; o && o !== top.parent; o = o.parent) groups.add(o);
      const layers = new Map(members.map((m) => [m, m.layers.mask]));
      batches.push({ mesh, members, ref, base, groups: [...groups], layers, on: false });
    }
  }

  // every part as batched, every group shown, every part placed with the first
  function intact(b) {
    for (const g of b.groups) if (!g.visible) return false;
    const R = b.ref.matrix.elements;
    for (let k = 0; k < b.members.length; k++) {
      const m = b.members[k];
      read(m, sig, 0);
      for (let j = 0, o = k * N; j < N; j++) if (sig[j] !== b.base[o + j]) return false;
      if (m !== b.ref) {
        const E = m.matrix.elements;
        for (let j = 0; j < 16; j++) if (E[j] !== R[j]) return false;
      }
    }
    return true;
  }

  function sync() {
    for (const b of batches) {
      const on = intact(b);
      if (on !== b.on) {
        b.on = on;
        b.mesh.visible = on;
        for (const m of b.members) {
          if (on) m.layers.set(BATCHED); else m.layers.mask = b.layers.get(m);
        }
      }
      if (on && !b.mesh.matrix.equals(b.ref.matrix)) {
        b.mesh.matrix.copy(b.ref.matrix);
        b.mesh.matrixWorldNeedsUpdate = true;
      }
    }
  }

  const stats = () => ({ batches: batches.length, drawn: batches.filter((b) => b.on).length,
    parts: batches.reduce((s, b) => s + b.members.length, 0) });
  return { sync, batches, stats, holder };
}
