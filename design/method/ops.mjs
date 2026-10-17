// Variant operators: a design (operator parameters) -> its whole scene
// (meshes, catalog, rig, plate disk). Applied in a fixed order, each edits
// the rig's joint frames and the parts' meshes consistently:
//   e        crank extension (variant.mjs extend): the chain above A slides
//            out along A; joint limits stay valid (only A, unlimited, moves)
//   r, beta  plate layout (variant.mjs variant) and the smallest plate disk
//            covering the mounts (plateFor); home re-solved
import { designScene, extend } from '../variant.mjs';

// -> build(design) = designScene(...) or null (a leg cannot close at home).
// Extended scenes (mesh clones + BVHs) are kept per e.
export function makeOps(scene) {
  const extended = new Map();
  return function build({ r, beta, e }) {
    if (!extended.has(e)) extended.set(e, extend(scene, scene.rig, e));
    return designScene(scene, { r, beta, e }, extended.get(e));
  };
}
