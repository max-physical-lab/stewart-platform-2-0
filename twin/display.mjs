// The display GLB (#488): the render model (model GLB) with every part's geometry simplified by hw-console's own simplifier
// (hwc/web/shared/simplify.js: the function the interactive pages ran at load), written as a GLB with the same nodes, meshes and
// materials. Run by twin/display.py:
//   node twin/display.mjs <model GLB> <display GLB> <error> <hwc's simplify.js>
// The inputs are read as the page reads them: positions float32, normals denormalized (an int8 normal c is max(c/127, -1), as three's
// getX), indices as stored. The output's accessors are tightly packed, float32 normals and indices (uint16 or uint32): a page never meets
// an interleaved int8 normal, which simplify.js passes through unsimplified (three's GLTFLoader makes one of a 4-byte stride).
// Prints one JSON line: the triangles before and after, the milliseconds, the bytes written.
import { readFileSync, renameSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import * as THREE from 'three';
import { MeshoptSimplifier as S } from 'meshoptimizer/simplifier';

const [src, dst, errorArg, simplifyJs] = process.argv.slice(2);
const error = Number(errorArg);
const { simplifyGeometry } = await import(pathToFileURL(simplifyJs).href);
await S.ready;
if (!S.supported) throw new Error('meshoptimizer: WebAssembly is not available here');

const GLB_MAGIC = 0x46546c67;
const COMPONENTS = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };
const TYPED = { 5120: Int8Array, 5121: Uint8Array, 5122: Int16Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array };
const ARRAY_BUFFER = 34962, ELEMENT_ARRAY_BUFFER = 34963;

function readGlb(file) {
  const buf = readFileSync(file);
  if (buf.readUInt32LE(0) !== GLB_MAGIC || buf.readUInt32LE(4) !== 2 || buf.readUInt32LE(8) !== buf.length) throw new Error(`${file}: not a GLB 2.0`);
  const jsonLen = buf.readUInt32LE(12);
  if (buf.toString('latin1', 16, 20) !== 'JSON') throw new Error(`${file}: first chunk is not JSON`);
  const gltf = JSON.parse(buf.toString('utf8', 20, 20 + jsonLen));
  const binAt = 20 + jsonLen;
  if (buf.toString('latin1', binAt + 4, binAt + 8) !== 'BIN\0') throw new Error(`${file}: no BIN chunk`);
  const binLen = buf.readUInt32LE(binAt);
  return { gltf, bin: new Uint8Array(buf.subarray(binAt + 8, binAt + 8 + binLen)) }; // a copy: aligned for the typed views
}

// an accessor's elements, read through its buffer view's stride; normalized integers come back denormalized as floats
function readAccessor({ gltf, bin }, index) {
  const a = gltf.accessors[index], view = gltf.bufferViews[a.bufferView];
  const C = TYPED[a.componentType], n = COMPONENTS[a.type], size = C.BYTES_PER_ELEMENT;
  const stride = view.byteStride ?? n * size, base = (view.byteOffset ?? 0) + (a.byteOffset ?? 0);
  const dv = new DataView(bin.buffer, bin.byteOffset, bin.byteLength);
  const read = {
    5120: (o) => dv.getInt8(o), 5121: (o) => dv.getUint8(o), 5122: (o) => dv.getInt16(o, true), 5123: (o) => dv.getUint16(o, true),
    5125: (o) => dv.getUint32(o, true), 5126: (o) => dv.getFloat32(o, true),
  }[a.componentType];
  const norm = a.normalized ? { 5120: (c) => Math.max(c / 127, -1), 5121: (c) => c / 255, 5122: (c) => Math.max(c / 32767, -1), 5123: (c) => c / 65535 }[a.componentType] : null;
  const out = new (norm ? Float32Array : C)(a.count * n);
  for (let k = 0; k < a.count; k++) for (let c = 0; c < n; c++) {
    const v = read(base + k * stride + c * size);
    out[k * n + c] = norm ? norm(v) : v;
  }
  return out;
}

const { gltf, bin } = readGlb(src);
const meshes = gltf.meshes.map((mesh) => {
  if (mesh.primitives.length !== 1) throw new Error(`mesh ${mesh.name}: ${mesh.primitives.length} primitives (one per part expected)`);
  const prim = mesh.primitives[0];
  const extra = Object.keys(prim.attributes).filter((k) => k !== 'POSITION' && k !== 'NORMAL');
  if ((prim.mode ?? 4) !== 4) throw new Error(`mesh ${mesh.name}: mode ${prim.mode} (triangles expected)`);
  if (extra.length || prim.attributes.POSITION === undefined || prim.attributes.NORMAL === undefined || prim.indices === undefined) {
    throw new Error(`mesh ${mesh.name}: attributes ${Object.keys(prim.attributes)} (POSITION, NORMAL and indices expected)`);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(readAccessor({ gltf, bin }, prim.attributes.POSITION), 3));
  g.setAttribute('normal', new THREE.BufferAttribute(readAccessor({ gltf, bin }, prim.attributes.NORMAL), 3));
  g.setIndex(new THREE.BufferAttribute(readAccessor({ gltf, bin }, prim.indices), 1));
  return { mesh, prim, geometry: g };
});
const used = new Set(meshes.flatMap(({ prim }) => [prim.attributes.POSITION, prim.attributes.NORMAL, prim.indices]));
if (used.size !== gltf.accessors.length) throw new Error(`${src}: ${gltf.accessors.length - used.size} accessors belong to no part`);

// the simplifier, per part, as the page's simplifyMeshes calls it
const t0 = performance.now();
let before = 0, after = 0;
for (const m of meshes) {
  before += m.geometry.index.count / 3;
  m.out = simplifyGeometry(S, THREE, m.geometry, { error });
  after += m.out.index.count / 3;
}
const ms = Math.round(performance.now() - t0);

// the GLB again: the same nodes, meshes and materials; new accessors and buffer views, tightly packed
const parts = [];
let len = 0;
const views = [], accessors = [];
const addView = (typed, target) => {
  const pad = (4 - (len % 4)) % 4;
  if (pad) { parts.push(new Uint8Array(pad)); len += pad; }
  const bytes = new Uint8Array(typed.buffer, typed.byteOffset, typed.byteLength);
  parts.push(bytes);
  views.push({ buffer: 0, byteOffset: len, byteLength: bytes.byteLength, target });
  len += bytes.byteLength;
  return views.length - 1;
};
const addAccessor = (typed, componentType, type, target, extra = {}) => {
  accessors.push({ bufferView: addView(typed, target), componentType, count: typed.length / COMPONENTS[type], type, ...extra });
  return accessors.length - 1;
};
const bounds = (arr, n) => {
  const min = Array(n).fill(Infinity), max = Array(n).fill(-Infinity);
  for (let i = 0; i < arr.length; i += n) for (let c = 0; c < n; c++) { min[c] = Math.min(min[c], arr[i + c]); max[c] = Math.max(max[c], arr[i + c]); }
  return { min, max };
};
for (const { mesh, out } of meshes) {
  const pos = out.attributes.position.array, nor = out.attributes.normal.array, idx = out.index.array;
  const { min, max } = bounds(pos, 3);
  const p = addAccessor(pos, 5126, 'VEC3', ARRAY_BUFFER, { min, max });
  const n = addAccessor(nor, 5126, 'VEC3', ARRAY_BUFFER);
  const i = addAccessor(idx, idx instanceof Uint16Array ? 5123 : 5125, 'SCALAR', ELEMENT_ARRAY_BUFFER);
  mesh.primitives[0] = { ...mesh.primitives[0], attributes: { POSITION: p, NORMAL: n }, indices: i };
}
const QUANT = 'KHR_mesh_quantization'; // no accessor is normalized now
gltf.extensionsUsed = (gltf.extensionsUsed ?? []).filter((x) => x !== QUANT);
if (gltf.extensionsRequired) gltf.extensionsRequired = gltf.extensionsRequired.filter((x) => x !== QUANT);
if (!gltf.extensionsRequired?.length) delete gltf.extensionsRequired;
if (!gltf.extensionsUsed.length) delete gltf.extensionsUsed;
gltf.accessors = accessors;
gltf.bufferViews = views;
gltf.buffers = [{ byteLength: len }];

const chunk = (data, kind, pad) => {
  const padded = Buffer.concat([data, Buffer.alloc((4 - (data.length % 4)) % 4, pad)]);
  const head = Buffer.alloc(8);
  head.writeUInt32LE(padded.length, 0);
  head.write(kind, 4, 'latin1');
  return [head, padded];
};
const [jsonHead, jsonBody] = chunk(Buffer.from(JSON.stringify(gltf)), 'JSON', 0x20);
const [binHead, binBody] = chunk(Buffer.concat(parts.map((b) => Buffer.from(b.buffer, b.byteOffset, b.byteLength))), 'BIN\0', 0);
const head = Buffer.alloc(12);
head.writeUInt32LE(GLB_MAGIC, 0);
head.writeUInt32LE(2, 4);
head.writeUInt32LE(12 + jsonHead.length + jsonBody.length + binHead.length + binBody.length, 8);
const glb = Buffer.concat([head, jsonHead, jsonBody, binHead, binBody]);
writeFileSync(`${dst}.tmp`, glb);
renameSync(`${dst}.tmp`, dst);
console.log(JSON.stringify({ parts: meshes.length, triangles_before: before, triangles_after: after, simplify_ms: ms, bytes: glb.length }));
