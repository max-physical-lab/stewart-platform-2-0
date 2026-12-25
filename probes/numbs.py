"""PROBE. The numbers of the filter that the author's sweep leaves out, at half and at double, in the quick simulator.
python probes/numbers.py I OF   (the I-th part of the variants, base in each)"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
K, E, B = "control/kfkernel.py", "control/estimator.py", "control/balancer.py"
V = {}


def two(name, file, old, half, double, more=()):
    for n, new in (("half", half), ("double", double)):
        V[f"{name}.{n}"] = [(file, old, new)] + [(file, a, b[n == "double"]) for a, b in more]


two("loose_line_0.49", K, "dx * dx + dy * dy > 0.49 * far * far", "dx * dx + dy * dy > 0.245 * far * far", "dx * dx + dy * dy > 0.98 * far * far")
two("loose_last_1/9", K, "far * far / 9:", "far * far / 18:", "far * far / 4.5:")
two("loose_4sigma", K, "4 * math.sqrt(m[NOISE] + blur)", "2 * math.sqrt(m[NOISE] + blur)", "8 * math.sqrt(m[NOISE] + blur)")
two("loose_speed_15", K, "max(15.0, 2 * on[4] * sig)", "max(7.5, on[4] * sig)", "max(30.0, 4 * on[4] * sig)")
two("creep_speed_5", K, "_rolls(x, P, m, on, R, 5.0)", "_rolls(x, P, m, on, R, 2.5)", "_rolls(x, P, m, on, R, 10.0)")
two("lie_smooth_0.05", K, "m[AT] += 0.05 * (z0 - m[AT])", "m[AT] += 0.025 * (z0 - m[AT])", "m[AT] += 0.1 * (z0 - m[AT])", [("m[AT + 1] += 0.05 * (z1 - m[AT + 1])", ("m[AT + 1] += 0.025 * (z1 - m[AT + 1])", "m[AT + 1] += 0.1 * (z1 - m[AT + 1])"))])
two("still_1.5sigma", K, "STILL_V + 1.5 * on[4]", "STILL_V + 0.75 * on[4]", "STILL_V + 3.0 * on[4]")
two("creep_3sigma", K, "CREEP_V + 3 * on[4] * sig", "CREEP_V + 1.5 * on[4] * sig", "CREEP_V + 6 * on[4] * sig")
two("loose_place_4R", K, "4 * R / on[5], sv * sv", "2 * R / on[5], sv * sv", "8 * R / on[5], sv * sv")
two("NOISE_GAP", K, "NOISE_GAP = 0.06 ", "NOISE_GAP = 0.03 ", "NOISE_GAP = 0.12 ")
two("NOISE_CLIP", K, "NOISE_CLIP = 4.0 ", "NOISE_CLIP = 2.0 ", "NOISE_CLIP = 8.0 ")
two("adapt", E, "    adapt: float = 0.02", "    adapt: float = 0.01", "    adapt: float = 0.04")
two("ON_WAY_MM", B, "ON_WAY_MM = 25.0", "ON_WAY_MM = 12.5", "ON_WAY_MM = 50.0")


def tree(name):
    d = Path(tempfile.mkdtemp(prefix="v-"))
    for f in subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n"):
        if f and (f.endswith(".py") or f.startswith("cad/") or "/" not in f) and (ROOT / f).is_file():
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, d / f) if f.endswith(".py") else (d / f).symlink_to(ROOT / f)
    shutil.copy(ROOT / "lab/machine.pkl", d / "lab/machine.pkl")
    for file, old, new in V.get(name, ()):
        s = (d / file).read_text()
        assert s.count(old) == 1, (name, s.count(old), old)
        (d / file).write_text(s.replace(old, new))
    return d


if __name__ == "__main__":
    i, n = int(sys.argv[1]), int(sys.argv[2])
    t0 = time.time()
    for name in ["base"] + sorted(V)[i::n]:
        d = tree(name)
        out = []
        for what in ("G1,G2,H1,H6 100-107 tennis,rand", "F9,F12 100-103 tennis,rand"):
            r = subprocess.run([sys.executable, "lab/fast.py", "main", *what.split(), "-j", "4", "--short"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
            out.append((r.stdout.strip() or r.stderr[-800:]).replace(" | main", ""))
        print(f"== {name} ({time.time() - t0:.0f} s)\n" + "\n".join(out), flush=True)
        shutil.rmtree(d)
