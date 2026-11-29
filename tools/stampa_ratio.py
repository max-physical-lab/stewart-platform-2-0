import re, sys, json, numpy as np
from scipy.spatial import ConvexHull
D = sys.argv[1]
xml = open(f"{D}/stewart.xml").read()
meshes = {m.group(1): np.array(m.group(2).split(), float).reshape(-1, 3) * 1000
          for m in re.finditer(r'<mesh name="([^"]+)"[^>]*vertex="([^"]+)"', xml)}
z = np.load(f"{D}/collision.npz", allow_pickle=True)
cat = {p["name"]: p["id"] for p in json.load(open(f"{D}/catalog.json"))["parts"]}
ids = list(z["ids"])
def part_vol(name):
    i = ids.index(cat[name]); V = z["V"][z["voff"][i]:z["voff"][i+1]]; F = z["F"][z["foff"][i]:z["foff"][i+1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i+1]]; F[R] = F[R][:, ::-1]
    a, b, c = (V[F[:, k]] for k in range(3)); return abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6
for leg, part, stem in [(3, "rod_yoke/clamp_b", "px_rod_yoke_b3"), (4, "crank_yoke/clamp_a", "px_crank_yoke_a4")]:
    name = f"legs/leg_{leg}/{part}"; vol = part_vol(name)
    pieces = [k for k in meshes if k == stem or k.startswith(stem + ".")]
    hv = {k: ConvexHull(meshes[k]).volume for k in pieces}
    print(f"{name}: part {vol:.0f} mm3, proxies {len(pieces)}, sum of hulls {sum(hv.values())/vol:.2f}x, "
          f"largest piece {max(hv.values())/vol:.2f}x" if hv else f"{name}: no proxy {stem}")
