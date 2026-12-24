"""A queued line's place, for variants of the production law: the first of its --only says which (lab/variants.py LINES)."""
import subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from variants import LINES, VARIANTS

SET = "G1,G2 0-39 tennis;G1,G2,F2gap 0-39 rand;H6,F6 0-19 tennis,rand"
out, only = sys.argv[3], sys.argv[sys.argv.index("--only") + 1].split(";")[0]
t0 = time.time()
with open(out, "w") as f:
    for name in LINES[only].split():
        if time.time() - t0 > 285:
            break
        r = subprocess.run([sys.executable, str(HERE / "vary.py"), SET, name], capture_output=True, text=True)
        f.write(r.stdout + r.stderr[-500:]); f.flush()
        print(name, time.time() - t0, flush=True)
