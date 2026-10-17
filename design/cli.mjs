// Command-line value sets shared by the design tools: `v`, `v0:v1:dv` or a
// list `a,b,c` (decimal numbers; empty parts and repeats refused).
const num = (part, text, name) => {
  if (!/^\s*[-+]?(\d+\.?\d*|\.\d+)\s*$/.test(part)) throw new Error(`--${name} ${text}: "${part}" is not a number`);
  return Number(part);
};

export function range(text, name) {
  const t = String(text);
  if (t.includes(',')) {
    const v = t.split(',').map((p) => num(p, t, name));
    if (new Set(v).size !== v.length) throw new Error(`--${name} ${t}: repeated value`);
    return v;
  }
  const v = t.split(':').map((p) => num(p, t, name));
  if (v.length !== 1 && v.length !== 3) throw new Error(`--${name} ${t}: want v, v0:v1:dv or a,b,c`);
  if (v.length === 1) return v;
  const [x0, x1, dx] = v;
  if (!(dx > 0) || x1 < x0) throw new Error(`--${name} ${t}: need dv > 0 and v1 >= v0`);
  const out = [];
  for (let x = x0; x <= x1 + 1e-9; x += dx) out.push(+x.toFixed(4));
  return out;
}
