// Part organization: catalog.json names become a THREE.Group tree
// (frame/…, legs/leg_i/…, platform/…), every mesh gets its own
// MeshStandardMaterial (CAD color + finish), and parts are addressed by name
// patterns: "legs/leg_0/rod", "legs/*/fork/**", "**/screw_*".
// Groups keep identity transforms, so rig.js can place meshes in world space.

const glob = (pattern) => new RegExp(`^${pattern
  .replace(/[.+^${}()|[\]\\]/g, '\\$&')
  .replace(/\*\*/g, '\u0000').replace(/\*/g, '[^/]*').replace(/\u0000/g, '.*')}(/.*)?$`);

export function organize(viewer, meshes, catalog) {
  const { THREE, scene, render } = viewer;
  const root = new THREE.Group();
  root.name = 'twin';
  scene.add(root);
  const groups = new Map([['', root]]);
  const groupOf = (path) => {
    if (groups.has(path)) return groups.get(path);
    const i = path.lastIndexOf('/');
    const g = new THREE.Group();
    g.name = path.slice(i + 1);
    groupOf(i < 0 ? '' : path.slice(0, i)).add(g);
    groups.set(path, g);
    return g;
  };

  const parts = new Map(); // name -> { mesh, entry, base }
  for (const e of catalog.parts) {
    const mesh = meshes.get(e.id);
    if (!mesh) throw new Error(`catalog part missing from model: ${e.id} (${e.name})`);
    const f = catalog.finishes[e.finish];
    mesh.material = new THREE.MeshStandardMaterial({
      color: e.color, roughness: f.roughness, metalness: f.metalness });
    mesh.name = e.name.slice(e.name.lastIndexOf('/') + 1);
    mesh.userData = { id: e.id, name: e.name, finish: e.finish };
    groupOf(e.name.slice(0, e.name.lastIndexOf('/'))).add(mesh);
    parts.set(e.name, { mesh, entry: e });
  }
  const byId = new Map([...parts.values()].map((p) => [p.entry.id, p.mesh]));

  const find = (pattern = '**') => {
    const re = glob(pattern);
    return [...parts.keys()].filter((n) => re.test(n));
  };

  // style(pattern, {color, opacity, visible, finish}); omitted keys untouched.
  function style(pattern, s = {}) {
    for (const n of find(pattern)) {
      const { mesh } = parts.get(n), m = mesh.material;
      if (s.color !== undefined) m.color.set(s.color);
      if (s.finish) Object.assign(m, catalog.finishes[s.finish]);
      if (s.visible !== undefined) mesh.visible = s.visible;
      if (s.opacity !== undefined) {
        const transparent = s.opacity < 1;
        if (m.transparent !== transparent) m.needsUpdate = true; // shader define
        Object.assign(m, { transparent, opacity: s.opacity, depthWrite: !transparent });
      }
    }
    render();
  }

  // Back to CAD colors/finishes, everything visible and opaque.
  function reset() {
    for (const { mesh, entry } of parts.values()) {
      mesh.material.color.set(entry.color);
      Object.assign(mesh.material, catalog.finishes[entry.finish]);
      mesh.visible = true;
    }
    style('**', { opacity: 1 });
  }

  // Show only `pattern` (others hidden, or ghosted when ghost > 0).
  function isolate(pattern, ghost = 0) {
    reset();
    const keep = new Set(find(pattern));
    const others = [...parts.keys()].filter((n) => !keep.has(n));
    for (const n of others) style(n, ghost > 0 ? { opacity: ghost } : { visible: false });
  }

  // Distinct hues per matched part (identification renders); returns legend.
  function colorize(pattern, ghost = 0) {
    isolate(pattern, ghost);
    const legend = find(pattern).map((n, i) => {
      parts.get(n).mesh.material.color.setHSL((i * 0.618) % 1, 0.75, 0.5);
      return `${n} #${parts.get(n).mesh.material.color.getHexString()}`;
    });
    render();
    return legend;
  }

  const tree = () => [...groups.keys()].filter(Boolean).sort();
  return { root, parts, byId, find, style, reset, isolate, colorize, tree };
}
