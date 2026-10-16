// Mass properties of a closed triangle mesh (divergence theorem over signed
// tetrahedra from the origin; Tonon 2004 / Eberly). Units: mm, density 1.
// Returns { V (mm³), c (mm), I (mm⁵, 3×3 row-major about the centroid) }.
export function meshProps(geometry) {
  const pos = geometry.attributes.position, idx = geometry.index;
  const n = idx ? idx.count : pos.count;
  const at = (k) => { const i = idx ? idx.getX(k) : k; return [pos.getX(i), pos.getY(i), pos.getZ(i)]; };
  let V = 0;
  const m1 = [0, 0, 0], m2 = [0, 0, 0, 0, 0, 0]; // ∫x,∫y,∫z; ∫xx,yy,zz,xy,yz,zx
  for (let k = 0; k < n; k += 3) {
    const a = at(k), b = at(k + 1), c = at(k + 2);
    const d = a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
      + a[2] * (b[0] * c[1] - b[1] * c[0]); // 6 × signed tet volume
    V += d / 6;
    for (let i = 0; i < 3; i++) m1[i] += (d / 24) * (a[i] + b[i] + c[i]);
    const sq = (i, j) => a[i] * a[j] + b[i] * b[j] + c[i] * c[j]
      + (a[i] + b[i] + c[i]) * (a[j] + b[j] + c[j]);
    [[0, 0], [1, 1], [2, 2], [0, 1], [1, 2], [2, 0]].forEach(([i, j], k2) => {
      m2[k2] += (d / 120) * sq(i, j);
    });
  }
  if (V < 0) { // inward winding (mirrored copies): flip every integral
    V = -V; m1.forEach((_, i) => { m1[i] = -m1[i]; }); m2.forEach((_, i) => { m2[i] = -m2[i]; });
  }
  const c = m1.map((x) => x / V);
  const [xx, yy, zz, xy, yz, zx] = [
    m2[0] - V * c[0] * c[0], m2[1] - V * c[1] * c[1], m2[2] - V * c[2] * c[2],
    m2[3] - V * c[0] * c[1], m2[4] - V * c[1] * c[2], m2[5] - V * c[2] * c[0]];
  const I = [yy + zz, -xy, -zx, -xy, xx + zz, -yz, -zx, -yz, xx + yy];
  return { V, c, I };
}

// Sum of {m (kg), c (mm), I (kg·mm², about c)} items -> one rigid body.
export function combine(items) {
  const m = items.reduce((s, x) => s + x.m, 0);
  if (!m) return { m: 0, c: [0, 0, 0], I: new Array(9).fill(0) };
  const c = [0, 1, 2].map((k) => items.reduce((s, x) => s + x.m * x.c[k], 0) / m);
  const I = new Array(9).fill(0);
  for (const x of items) {
    const d = [0, 1, 2].map((k) => x.c[k] - c[k]), dd = d[0] ** 2 + d[1] ** 2 + d[2] ** 2;
    for (let i = 0; i < 3; i++) {
      for (let j = 0; j < 3; j++) I[3 * i + j] += x.I[3 * i + j] + x.m * ((i === j ? dd : 0) - d[i] * d[j]);
    }
  }
  return { m, c, I };
}
