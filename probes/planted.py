"""PROBE. Faults planted where a hand makes the filter unsure and where a ball that lies tells the level: which of the repository's own tests see them, and what they do to the level left (stuck.py LEFT).
python probes/planted.py OUTDIR"""
import os, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numbs
K, B = "control/kfkernel.py", "control/balancer.py"
LEFT = re.search(r'LEFT = """(.*?)"""', (Path(__file__).parent / "stuck.py").read_text(), re.S).group(1).replace("\\n", "\n").replace("from tests.test_ballplay import BALL, REST_MM, Bench, ball_accel", "from control.balltests import REST_MM\nfrom control.estimator import ball_accel\nfrom tests.ballbench import BALL, Bench")
HAND = "        _unsure(x, P, s.level0 * s.level0, s)\n"
SIX, SEVEN = ("            told_alone(x, P, %d, z%s, sd * sd + s.uneven * s.uneven)\n" % a for a in ((6, "x"), (7, "y")))
OWN = "        if elsewhere and (zx - x[6]) ** 2 + (zy - x[7]) ** 2 <= own * own:"
numbs.V.update({
    "none": [],
    "hand: stays sure": [(K, HAND, "        x[4], x[5] = x[6], x[7]\n")],
    "hand: level stays sure": [(K, HAND, "        _unsure(x, P, 100.0, s)\n")],
    "hand: drag stays sure": [(K, HAND, "        d2 = P[8, 8]\n" + HAND + "        P[8, 8] = d2\n")],
    "hand: place is kept": [(K, "    x[10:] = 0.0\n", "")],
    "hand: unsure of what it taught": [(K, "        _unlearns(x, m, Z, was[0])\n", "")],
    "unsure: pull and level apart": [(K, "P[4 + i, 6 + i] = P[6 + i, 4 + i] = level2", "P[4 + i, 6 + i] = P[6 + i, 4 + i] = 0.0")],
    "lies: level not told": [(K, OWN, "        if False:")],
    "lies: level always told": [(K, OWN, "        if elsewhere:")],
    "lies: tells again at the same place": [(K, "        elsewhere = math.hypot(px - m[AT], py - m[AT + 1]) > 2 * s.uneven_mm\n", "        elsewhere = True\n")],
    "run-up: the push goes on": [(B, "if not held or (self.way is not None and self.way.thrown):", "if not held:")],
    "run-up: next way from its own point": [(B, "    if isinstance(way, RunUp):\n        return way.left(tau)\n    at = way.at(tau)", "    at = way.at(tau)")],
    "lies: level told as sure as the pull": [(K, SIX, SIX.replace(" + s.uneven * s.uneven", "")), (K, SEVEN, SEVEN.replace(" + s.uneven * s.uneven", ""))],
    "lies: only within the drag itself": [(K, "x[8] + math.sqrt(P[8, 8])\n", "x[8]\n")],
})
FILES = [f"tests/test_{n}.py" for n in ("ballplay", "ballfilter", "ball_push", "held_ball", "ball_state", "balancer", "balance_sensing", "kfkernel", "balance_ending", "ballthrow", "pointplan")]


def one(name):
    t0, d = time.time(), numbs.tree(name)
    if not (d / "web/assets").exists():
        (d / "web").mkdir(exist_ok=True); (d / "web/assets").symlink_to(numbs.ROOT / "web/assets")
    (d / "tests/test_zz_left.py").write_text(LEFT)
    say = [f"== {name}"]
    for args in (["tests/test_zz_left.py", "-s"], FILES):
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
        lines = (r.stdout + r.stderr[-600:]).split("\n")
        say += [l[:230] for l in lines if l.startswith(("LEFT", "FAILED", "ERROR")) or " passed" in l or " failed" in l]
    shutil.rmtree(d)
    print("\n".join(say) + f"\n   ({time.time() - t0:.0f} s)", flush=True)


one("none")
with ThreadPoolExecutor(3) as pool:
    list(pool.map(one, [n for n in numbs.V if n.startswith(tuple(sys.argv[2].replace("_", " ").split(",")) if len(sys.argv) > 2 else ("hand", "unsure", "lies", "run-up"))]))
