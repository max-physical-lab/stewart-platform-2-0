"""lab/slowd.py on variants of the law: python lab/varyd.py "SLOWD'S ARGS" NAME…"""
import os, shutil, subprocess, sys
from vary import tree
for name in sys.argv[2:]:
    d = tree(name)
    r = subprocess.run([sys.executable, "lab/slowd.py", *sys.argv[1].split(), "--label", name], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
    print(r.stdout.strip() or r.stderr[-800:], flush=True)
    shutil.rmtree(d)
