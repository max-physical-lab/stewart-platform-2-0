// Command-line value ranges shared by the design tools: `v` or `v0:v1:dv`.
export function range(text, name) {
  if (!String(text).trim()) throw new Error(`--${name}: empty`);
  const v = String(text).split(':').map(Number);
  if (v.some((x) => !Number.isFinite(x)) || (v.length !== 1 && v.length !== 3)) throw new Error(`--${name} ${text}: want v or v0:v1:dv`);
  if (v.length === 1) return v;
  const [x0, x1, dx] = v;
  if (!(dx > 0) || x1 < x0) throw new Error(`--${name} ${text}: need dv > 0 and v1 >= v0`);
  const out = [];
  for (let x = x0; x <= x1 + 1e-9; x += dx) out.push(+x.toFixed(4));
  return out;
}
