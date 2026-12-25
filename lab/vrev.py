"""vrev.py NAME… : what goes wrong in turn, for variants of the law (lab/variants.py), four processes a variant."""
import os, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vary import ROOT, tree
for name in sys.argv[1:]:
    d = tree(name); shutil.copytree(ROOT / "lab/rev", d / "lab/rev", dirs_exist_ok=True)
    env = {**os.environ, "PYTHONPATH": f"{d}:{d}/lab/rev"}
    ps = [subprocess.Popen([sys.executable, *c.split()], cwd=d, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in (
        "lab/rev/cases.py hand hand20 start16 start60 flip lean4 jumps", "lab/rev/round2.py", "lab/rev/past.py", "lab/poison.py hold,handend tennis,golf 0.5,1.5 0-5 -j 1 -o /dev/null")]
    for p in ps:
        for l in p.communicate()[0].splitlines(): print(f"{name:11}", l[:430], flush=True)
    shutil.rmtree(d)
