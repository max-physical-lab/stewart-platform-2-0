// Load the built twin (web/assets) in node: meshes, catalog, rig.
import { readFileSync } from 'node:fs';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';

const ASSETS = new URL('../web/assets/', import.meta.url);
const json = (f) => JSON.parse(readFileSync(new URL(f, ASSETS)));

export async function loadScene() {
  const buf = readFileSync(new URL('model.glb', ASSETS));
  const gltf = await new Promise((ok, err) => new GLTFLoader()
    .parse(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength), '', ok, err));
  gltf.scene.updateMatrixWorld(true);
  const geometries = new Map();
  gltf.scene.traverse((o) => {
    if (!o.isMesh) return;
    // geometry must already be in CAD coordinates (the viewer relies on it)
    if (!o.matrixWorld.equals(o.matrixWorld.clone().identity())) {
      throw new Error(`mesh ${o.name} has a node transform`);
    }
    geometries.set(o.name, o.geometry);
  });
  return { geometries, catalog: json('catalog.json'), rig: json('rig.json') };
}
