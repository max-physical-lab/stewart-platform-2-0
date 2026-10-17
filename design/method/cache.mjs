// Result cache shared by every study: content-addressed, append-only.
// The engine fingerprint hashes what an evaluation depends on — the built
// twin (web/assets) and the evaluator's own source — so a rebuild or a code
// change starts a fresh file instead of reusing stale results. Entries are
// keyed by (kind, design, fidelity): a ray, a home check, a stiffness or a
// full-model result. design/out/method-cache/<fingerprint>.jsonl
import { createHash } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';

const ROOT = new URL('../../', import.meta.url);
// Files an evaluation result depends on (assets and code): every module the
// evaluator and its workers import (tests/method.test.mjs checks), except
// KEYS_ONLY, which shapes cache keys but no cached value.
export const KEYS_ONLY = ['design/method/spec.mjs'];
export const SOURCES = [
  'web/assets/model.glb', 'web/assets/catalog.json', 'web/assets/rig.json', 'web/assets/joint_limits.json',
  'web/assets/servo.json', 'web/collide/engine.js', 'web/collide/mesh.js', 'web/collide/limits.js', 'web/collide/pairs.js',
  'web/collide/probe.js', 'web/collide/drift.js', 'web/motion/error.js',
  'web/motion/kinematic.js', 'web/kin/leg.js', 'web/kin/math.js',
  'web/kin/placement.js', 'web/kin/platform.js', 'web/sim/dynamics.js', 'web/sim/linalg.js', 'web/sim/massprops.js',
  'web/sim/params.js', 'web/sim/materials.json', 'design/evaluate.mjs', 'design/fullmodel.mjs', 'design/variant.mjs', 'design/scene.mjs',
  'design/method/worker.mjs', 'design/method/evaluator.mjs', 'design/method/ops.mjs', 'design/method/legops.mjs',
  'design/method/rays.mjs', 'design/method/sphere.mjs', 'design/method/pairs.mjs', 'package-lock.json',
];

export function fingerprint(files = SOURCES) {
  const h = createHash('sha256');
  for (const f of files) {
    const url = new URL(f, ROOT);
    if (!existsSync(url)) throw new Error(`${f}: missing (run \`npm run assets\`?)`);
    h.update(f).update(readFileSync(url));
  }
  return h.digest('hex').slice(0, 16);
}

// Map-backed store mirrored to a JSONL file. key: any JSON-able value.
export function openCache(fp = fingerprint(), dir = new URL('design/out/method-cache/', ROOT)) {
  mkdirSync(dir, { recursive: true });
  const file = new URL(`${fp}.jsonl`, dir), map = new Map();
  if (existsSync(file)) {
    const text = readFileSync(file, 'utf8');
    for (const line of text.split('\n')) {
      if (!line) continue;
      try { const { k, v } = JSON.parse(line); map.set(k, v); } catch { /* a torn last line from an interrupted run */ }
    }
    if (text && !text.endsWith('\n')) appendFileSync(file, '\n'); // the next entry on a line of its own
  }
  const id = (key) => JSON.stringify(key);
  return {
    fp, file, size: () => map.size,
    get: (key) => map.get(id(key)),
    set(key, v) {
      const k = id(key);
      map.set(k, v);
      appendFileSync(file, `${JSON.stringify({ k, v })}\n`);
    },
  };
}
