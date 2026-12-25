"""N40 of labtz/tilt.py (a still ball knocked to 40 mm/s at its place) for variants of the law: python lab/knock.py OUT TRUTHS NAME…"""
import os, shutil, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from vary import ROOT, tree
out, truths, names = sys.argv[1], sys.argv[2], sys.argv[3:]
for name in names:
    d = tree(name)
    shutil.copytree(ROOT / "labtz", d / "labtz", dirs_exist_ok=True)
    (d / "rtcore").mkdir(exist_ok=True)
    if not (d / "rtcore/testdata").exists():
        (d / "rtcore/testdata").symlink_to(ROOT / "rtcore/testdata")
    f = f"{out}/{name}.jsonl"
    r = subprocess.run([sys.executable, "labtz/tilt.py", "main", "N40,H1", "0-39", truths, "-j", "4", "-o", f], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
    if r.returncode:
        print(name, r.stderr[-1500:], flush=True); continue
    c = subprocess.run([sys.executable, "labtz/cmp.py", f], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
    print(name, "\n", c.stdout, c.stderr[-500:], flush=True)
    shutil.rmtree(d)
