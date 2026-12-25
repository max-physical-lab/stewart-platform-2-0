"""Planted faults in the filter and the law of the final candidate: which of the ball tests go red (the golden of the kernel left out: any change turns it), and what the hand tables say.
handmut.py OUT [PART OF [new|rest]]"""
import json, os, re, subprocess, sys
from pathlib import Path
O = Path(sys.argv[1]); part, of = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 2 else (0, 1)
NEW = ("after a hand", "the pull stays", "the slope of", "a stop tells", "a ball held by more", "its own drag", "every stop", "no stop after", "a new ball lay", "the push grows on", "the next way goes", "a run-up", "the run-up")  # the rules changed last and the two joins with main's push
M = [
 ('as it is', 'control/kfkernel.py', None, None),
 ('nothing goes back', 'control/kfkernel.py', '            x[6:10] = Z[j % FRAMES, 3:]\n            break\n', '            break\n'),
 ('the ring keeps what the hand taught', 'control/kfkernel.py', '    for j in range(FRAMES):\n        Z[j, 3:] = x[6:10]\n', ''),
 ('no going back at a stop', 'control/kfkernel.py', '        _unlearns(x, m, Z, t - STILL_S)  # (it stood all that time)\n', ''),
 ('no going back in a hand', 'control/kfkernel.py', '        _unlearns(x, m, Z, was[0])\n', ''),
 ('after a hand all is as sure as it was', 'control/kfkernel.py', '        _unsure(x, P, s.level0 * s.level0, s)\n', '        x[4], x[5] = x[6], x[7]\n'),
 ("the pull stays the hand's", 'control/kfkernel.py', '        x[4 + i] = x[6 + i]\n', ''),
 ("the slope of the place stays the hand's", 'control/kfkernel.py', '    x[10:] = 0.0\n\n\n@numba.njit(cache=True)\ndef begin', '\n\n@numba.njit(cache=True)\ndef begin'),
 ('after a hand the drag and the gain are sure', 'control/kfkernel.py', '    P[8, 8], P[9, 9], P[11, 11] = s.drag_sd * s.drag_sd, s.gain_sd * s.gain_sd, P[10, 10] / 2', '    P[8, 8], P[9, 9], P[11, 11] = 1.0, 1e-6, P[10, 10] / 2'),
 ('a stop tells nothing of the level', 'control/kfkernel.py', '            told_alone(x, P, 6, zx, sd * sd + s.uneven * s.uneven)\n            told_alone(x, P, 7, zy, sd * sd + s.uneven * s.uneven)\n', '            pass\n'),
 ('a stop tells the level as if every place were even', 'control/kfkernel.py', 'sd * sd + s.uneven * s.uneven)', 'sd * sd)'),
 ('a ball held by more than its drag tells the level too', 'control/kfkernel.py', '<= own * own:', '<= most * most:'),
 ('its own drag is the mean, not what it may be', 'control/kfkernel.py', 'x[8] + math.sqrt(P[8, 8])\n        if', 'x[8]\n        if'),
 ('a hand is never told', 'control/kfkernel.py', '    return ex * ex + ey * ey > (PULL_SD * s.uneven) ** 2', '    return False'),
 ('a hand is told at half the pull', 'control/kfkernel.py', '    return ex * ex + ey * ey > (PULL_SD * s.uneven) ** 2', '    return ex * ex + ey * ey > (PULL_SD * s.uneven / 2) ** 2'),
 ('the gain hides the hand', 'control/kfkernel.py', 'x[9] - was[6], x[8] - was[5]', '0.0, x[8] - was[5]'),
 ('the drag hides the hand', 'control/kfkernel.py', 'x[9] - was[6], x[8] - was[5]', 'x[9] - was[6], 0.0'),
 ('the level hides the hand', 'control/kfkernel.py', 'ex, ey = x[4] - was[3] + gain', 'was = x[3:7]; ex, ey = x[4] - was[3] + gain'),
 ('the drag counted the wrong way', 'control/kfkernel.py', 'gain * a0 - drag * x[2] / n, x[5] - was[4] + gain * a1 - drag * x[3] / n', 'gain * a0 + drag * x[2] / n, x[5] - was[4] + gain * a1 + drag * x[3] / n'),
 ('the level has no bound', 'control/kfkernel.py', '    if lean > s.level0:', '    if False:'),
 ('every stop tells the level', 'control/kfkernel.py', '        elsewhere = math.hypot(px - m[AT], py - m[AT + 1]) > 2 * s.uneven_mm\n', '        elsewhere = True\n'),
 ('no stop after the first tells the level', 'control/kfkernel.py', '> 2 * s.uneven_mm\n', '> 1000.0\n'),
 ('a new ball lay where the last did', 'control/kfkernel.py', 'm[LIES], m[AT], m[COUNT], m[MISS], m[ODD] = 0.0, NOWHERE, 0.0, 1.0, 0.0', 'm[LIES], m[COUNT], m[MISS], m[ODD] = 0.0, 0.0, 1.0, 0.0'),
 ('the push grows on a run-up', 'control/balancer.py', '        if not held or (self.way is not None and self.way.thrown):\n', '        if not held:\n'),
 ('the next way goes on from the run-up, not from the ball', 'control/balancer.py', '    if isinstance(way, RunUp):\n        return way.left(tau)\n', ''),
 ("a run-up's ball that lies is led on by its lean", 'control/balancer.py', '            if est["lies"] and not nearer:', '            if est["lies"] and not nearer and not isinstance(on, RunUp):'),
 ('a run-up is walked on from', 'control/balancer.py', 'None if isinstance(self.way, RunUp) else self.way', 'self.way'),
 ('the run-up never lets go', 'control/balancer.py', '            self.way, self.thrown_at = None, t\n', '            pass\n'),
 ('a way does not wait for a held ball', 'control/balancer.py', '        if not way.thrown and not isinstance(way, Path):', '        if False:'),
 ('the pull on a held ball has no bound', 'control/balancer.py', '            u = _clip(net, most) - est["level"]', '            u = net - est["level"]'),
 ('the bound is not counted from the level', 'control/balancer.py', '            u = _clip(net, most) - est["level"]', '            u = _clip(u - push * e / d, most)'),
]
T = ['tests/test_ball_push.py', 'tests/test_ballfilter.py', 'tests/test_balance_sensing.py', 'tests/test_balance_heard.py', 'tests/test_ballplay.py', 'tests/test_balance_ending.py', 'tests/test_held_ball.py', 'tests/test_ballthrow.py', 'tests/test_balancer.py', 'tests/test_pointplan.py', 'tests/test_ballgate.py']
ALL = [m for m in M if m[1] is None or m[1].endswith("balancer.py") or m[2] is None]
M = [m for m in M if (m[0].startswith(NEW) or m[1] is None or m[2] is None) == (len(sys.argv) <= 4 or sys.argv[4] == "new")]
if sys.argv[-1] == "law": M = ALL
for name, f, a, b in M[part::of]:
    F = Path(f); src = F.read_text()
    try:
        if a is not None: assert a in src, name; F.write_text(src.replace(a, b))
        p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "4", *T], capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud"})
        red = sorted(set(re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", p.stdout, re.M)))
        h = subprocess.run(["uv", "run", "python", "review-scripts/heldrev/handfew.py"], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ".:review-scripts/heldrev"}) if f.endswith("kfkernel.py") else None
        r = {"fault": name, "rc": p.returncode, "red": red, "tail": p.stdout.strip().splitlines()[-1:], "hand": (h.stdout.strip().splitlines() or h.stderr[-300:]) if h else None}
        with open(O / "handmut.jsonl", "a") as g: g.write(json.dumps(r) + "\n")
        print(name, p.returncode, len(red), red[:3], r["hand"], flush=True)
    finally: F.write_text(src)
