"""Each surviving fault, put into the tree at the cwd, through few.py."""
import importlib.util, subprocess, sys, re, os
from pathlib import Path
here = Path.cwd(); src = Path(sys.argv[1]); sys.argv = ["x"]
sp = importlib.util.spec_from_file_location("mutants", src / "review-scripts/heldrev/mutants.py"); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
want = ["a throw waits", "a fast ball is left to its drag", "the push's most is not net of the level", "the push's most is net of the pull, not of the level", "a ball that lies 19 mm off has arrived", "a thrown ball is pushed too", "a step passed counts from its own start", "every ball is held by its friction", "the inputs before the frame count again", "what the frames miss by has no least", "a fast ball may lie", "the next ball's level is as unsure as the first's", "two odd frames in a row are believed", "a place pulls without bound", "a ball without friction can lie", "frames over a gap tell the noise"]
few = src.parent / "calm/rev/few.py"
def go(name):
    r = subprocess.run([sys.executable, str(few)], capture_output=True, text=True); print("==", name, flush=True)
    for l in r.stdout.splitlines():
        g = re.findall(r"rail runs (\d+)/\d+, worst\s+([\d.]+), median\s+([\d.]+)", l); print("  ", l[5:28], " | ".join(f"{a} {float(w):.0f}/{float(d):.0f}" for a, w, d in g), flush=True)
    if r.returncode: print(r.stderr[-300:])
go("clean")
for name, f, old, new, _ in m.FAULTS:
    if name in want:
        s = (src / f).read_text(); (here / f).write_text(s.replace(old, new, 1)); go(name); (here / f).write_text(s)
