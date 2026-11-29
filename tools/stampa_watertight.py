import json, sys, numpy as np, trimesh
d = sys.argv[1]
z = np.load(f"{d}/collision.npz", allow_pickle=True)
cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
ids = list(z["ids"])
bad = []
for name in ["legs/leg_0/crank_yoke/clamp_b", "legs/leg_0/crank_yoke/clamp_a", "legs/leg_0/rod_yoke/clamp_b"]:
    i = ids.index(cat[name]); V = z["V"][z["voff"][i]:z["voff"][i+1]]; F = z["F"][z["foff"][i]:z["foff"][i+1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i+1]]; F[R] = F[R][:, ::-1]
    m = trimesh.Trimesh(V, F, process=True)
    print(name, "watertight", m.is_watertight, "volume", round(m.volume, 1))
