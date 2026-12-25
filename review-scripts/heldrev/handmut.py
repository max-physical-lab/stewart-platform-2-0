"""Planted faults in what 128155390 adds to the filter: which of the ball tests go red (the golden of the kernel left out: any change turns it), and what the hand tables say.
handmut.py OUT"""
import json, os, re, subprocess, sys
from pathlib import Path
O, F = Path(sys.argv[1]), Path("control/kfkernel.py"); src = F.read_text()
M = [
 ("as it is", None, None),
 ("nothing goes back", "            x[6:10] = Z[j % FRAMES, 3:]\n            break\n", "            break\n"),
 ("the ring keeps what the hand taught", "    for j in range(FRAMES):\n        Z[j, 3:] = x[6:10]\n", ""),
 ("no going back at a stop", "        _unlearns(x, m, Z, t - STILL_S)  # (it stood all that time)\n", ""),
 ("no going back in a hand", "        _unlearns(x, m, Z, was[0])\n", ""),
 ("the pull stays the hand's", "        x[4], x[5] = x[6], x[7]\n    lean", "    lean"),
 ("a hand is never told", "    return ex * ex + ey * ey > (PULL_SD * s.uneven) ** 2", "    return False"),
 ("a hand is told at half the pull", "    return ex * ex + ey * ey > (PULL_SD * s.uneven) ** 2", "    return ex * ex + ey * ey > (PULL_SD * s.uneven / 2) ** 2"),
 ("the gain hides the hand", "x[9] - was[6], x[8] - was[5]", "0.0, x[8] - was[5]"),
 ("the drag hides the hand", "x[9] - was[6], x[8] - was[5]", "x[9] - was[6], 0.0"),
 ("the level hides the hand", "ex, ey = x[4] - was[3] + gain", "was = x[3:7]; ex, ey = x[4] - was[3] + gain"),
 ("the drag counted the wrong way", "gain * a0 - drag * x[2] / n, x[5] - was[4] + gain * a1 - drag * x[3] / n", "gain * a0 + drag * x[2] / n, x[5] - was[4] + gain * a1 + drag * x[3] / n"),
 ("a slow ball tells drag and gain", "    if x[2] * x[2] + x[3] * x[3] < STOPS_V * STOPS_V:\n        told_slow", "    if False:\n        told_slow"),
 ("a slow ball's drag gets surer", "    x[8:10], P[8:10, 8:10] = are, sure\n", "    x[8:10] = are\n"),
 ("the level has no bound", "    if lean > s.level0:", "    if False:"),
 ("no ball tells drag and gain", "    if x[2] * x[2] + x[3] * x[3] < STOPS_V * STOPS_V:\n        told_slow", "    if True:\n        told_slow"),
]
T = "tests/test_ball_push.py tests/test_ballfilter.py tests/test_balance_sensing.py tests/test_balance_heard.py tests/test_ballplay.py".split()
T = [t for t in T if Path(t).exists()]
try:
    for name, a, b in M:
        if a is not None:
            assert src.count(a) == 1, (name, src.count(a)); F.write_text(src.replace(a, b))
        p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "4", *T], capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud"})
        red = sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+)", p.stdout, re.M)))
        h = subprocess.run(["uv", "run", "python", "review-scripts/heldrev/handfew.py"], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ".:review-scripts/heldrev"})
        r = {"fault": name, "rc": p.returncode, "red": red, "tail": p.stdout.strip().splitlines()[-1:], "hand": h.stdout.strip().splitlines() or h.stderr[-300:]}
        with open(O / "handmut.jsonl", "a") as f: f.write(json.dumps(r) + "\n")
        print(name, p.returncode, len(red), red[:3], r["hand"], flush=True); F.write_text(src)
finally: F.write_text(src)
