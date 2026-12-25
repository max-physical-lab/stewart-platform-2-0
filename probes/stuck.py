"""PROBE. A ball brought in the hand that then lies away from its target: what holds it there. python probes/stuck.py trace CASE/TRUTH/LEAN/SEED … | vary OUTDIR VARIANT[,…] | left OUTDIR VARIANT[,…]
none: as it is; lay: a ball said to lie keeps what it has taught; own: nothing is unlearnt from how a ball goes; both; frompull: the push's limit counts from the pull, not the level."""
import math, os, shutil, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
K, B = "control/kfkernel.py", "control/balancer.py"
# the author's test of the level that a balance leaves behind, all the way round and with its number: mm/s2 that still pull the ball (the tennis ball's drag is 113)
LEFT = """import math
import numpy as np
from tests.test_ballplay import BALL, REST_MM, Bench, ball_accel


def test_left(rig_json):
    for deg in (1.0, 1.5, 2.1):
        out, bad = [], 0
        for way in range(0, 360, 20):
            lean, w = 6327.0 * math.sin(math.radians(deg)), math.radians(way)
            b = Bench(rig_json, xy=(60.0, 0.0), lean=(lean * math.cos(w), lean * math.sin(w)), drag=113.0)
            b.run(2.0); b.end(); b.run(4.0)
            left = float(np.hypot(*(ball_accel(b.host.setpoint, BALL.k) + b.lean)))
            out.append(left); bad += not (left < 113.0 and b.track[-1][3] == 0.0 and np.hypot(*b.p) <= REST_MM)
        print(f"LEFT base {deg}: not as asked {bad} of {len(out)}, left most {max(out):.0f}, all " + " ".join(f"{x:.0f}" for x in out))
"""
if sys.argv[1] == "trace":
    from poison import DEG, G, fly
    from fast import B as BALL
    to = (1 + BALL.k) / G * DEG
    for job in sys.argv[2:]:
        case, truth, lean, seed = job.split("/")
        v, z = fly(case, truth, float(lean), int(seed), keep=True)
        rng = np.random.default_rng([int(seed), 77]); th = rng.uniform(0, 2 * math.pi)
        up = math.radians(float(lean)) / to * DEG * np.array([math.cos(th), math.sin(th)])
        free = z[-1, 0] - 7.0 - float(case.partition("more=")[2] or 0)
        print(f"== {job} {v['arm']}: back {v['back']} rest {v['rest']:.1f}; the base pulls {up[0]:.0f},{up[1]:.0f} mm/s2")
        print(" s from letting go | ball x, y, speed | plate's pull x, y and its size in deg against the true level | lies drag gain | level x, y | pull x, y")
        for t in np.r_[np.arange(-free, 0, 0.2), np.arange(0, 2, 0.1), np.arange(2, 7, 0.5), np.arange(7, z[-1, 0] - free, 1.0)]:
            r = z[min(int(np.searchsorted(z[:, 0], t + free)), len(z) - 1)]
            print(f"{t:6.2f} | {r[1]:6.1f} {r[2]:6.1f} {math.hypot(r[3], r[4]):4.0f} | {r[5]:5.0f} {r[6]:5.0f} {math.hypot(r[5] + up[0], r[6] + up[1]) * to:5.1f} | {r[14]:.0f} {r[13]:4.0f} {r[15]:5.2f} | {r[7]:5.0f} {r[8]:5.0f} | {r[9]:5.0f} {r[10]:5.0f}", flush=True)
else:
    import numbs
    LAY = (K, "        _unlearns(x, m, Z, t - STILL_S)  # (it stood all that time)\n", "")
    OWN = (K, "    if _not_its_own(x, a0, a1, was, s):", "    if False:")
    numbs.V.update({"none": [], "lay": [LAY], "own": [OWN], "both": [LAY, OWN], "frompull": [(B, 'net = u - push * e / d + est["level"]', 'net = u - push * e / d + est["pull"]'), (B, 'u = _clip(net, most) - est["level"]', 'u = _clip(net, most) - est["pull"]')]})
    OPEN = (K, "@numba.njit(cache=True)\ndef _not_its_own(", """@numba.njit(cache=True)
def _open(P, s):
    u2, l2 = s.uneven * s.uneven, s.level0 * s.level0
    P[4:] = 0.0
    P[:, 4:] = 0.0
    for i in range(2):
        P[4 + i, 4 + i], P[6 + i, 6 + i] = l2 + u2, l2
        P[4 + i, 6 + i] = P[6 + i, 4 + i] = l2
        P[10 + 2 * i, 10 + 2 * i] = u2 / (s.uneven_mm * s.uneven_mm)
    P[8, 8], P[9, 9], P[11, 11] = s.drag_sd * s.drag_sd, s.gain_sd * s.gain_sd, P[10, 10] / 2


@numba.njit(cache=True)
def _not_its_own(""")
    AT_OWN = (K, "        _unlearns(x, m, Z, was[0])\n", "        _unlearns(x, m, Z, was[0])\n        _open(P, s)\n")
    AT_LAY = (K, LAY[1], LAY[1] + "        _open(P, s)\n")
    # what is unlearnt is unsure again, as of any ball: where it goes as none does, where it comes to lie, both
    numbs.V.update({"back": [], "openown": [OPEN, AT_OWN], "openlay": [OPEN, AT_LAY], "open": [OPEN, AT_OWN, AT_LAY]})
    out, t0 = sys.argv[2], time.time()
    for name in sys.argv[3].split(","):
        d = numbs.tree(name)
        if name == "back":  # (what is unlearnt is as unsure as it was at the frame it goes back to)
            f = d / K; t = f.read_text()
            one = lambda t, a, b, n=1: (t.replace(a, b) if t.count(a) == n else sys.exit(f"{t.count(a)} x {a}"))
            t = one(t, "_keep(x, m, Z, ", "_keep(x, P, m, Z, ", 6)
            t = one(t, "Z[j, 3:] = t, z0, z1, x[6:10]", "Z[j, 3:7] = t, z0, z1, x[6:10]\n    Z[j, 7], Z[j, 8], Z[j, 9] = (P[6, 6] + P[7, 7]) / 2, P[8, 8], P[9, 9]")
            t = one(t, "def _unlearns(x, m, Z, t):", "def _unlearns(x, P, m, Z, t, s):")
            t = one(t, "            x[6:10] = Z[j % FRAMES, 3:]\n            break\n    for j in range(FRAMES):\n        Z[j, 3:] = x[6:10]\n", """            x[6:10] = Z[j % FRAMES, 3:7]
            l2, d2, g2 = Z[j % FRAMES, 7], Z[j % FRAMES, 8], Z[j % FRAMES, 9]
            for k in range(FRAMES):
                Z[k, 3:7] = x[6:10]
                Z[k, 7], Z[k, 8], Z[k, 9] = l2, d2, g2
            u2 = s.uneven * s.uneven
            P[4:] = 0.0
            P[:, 4:] = 0.0
            for i in range(2):
                P[4 + i, 4 + i], P[6 + i, 6 + i] = l2 + u2, l2
                P[4 + i, 6 + i] = P[6 + i, 4 + i] = l2
                P[10 + 2 * i, 10 + 2 * i] = u2 / (s.uneven_mm * s.uneven_mm)
            P[8, 8], P[9, 9], P[11, 11] = d2, g2, P[10, 10] / 2
            break
""")
            t = one(t, "_unlearns(x, m, Z, was[0])", "_unlearns(x, P, m, Z, was[0], s)")
            t = one(t, LAY[1], LAY[1].replace("(x, m, Z, t - STILL_S)", "(x, P, m, Z, t - STILL_S, s)"))
            f.write_text(t)
            f = d / "control/estimator.py"; f.write_text(one(f.read_text(), "(kfkernel.FRAMES, 7)", "(kfkernel.FRAMES, 10)"))
        if not (d / "web/assets").exists():
            (d / "web").mkdir(exist_ok=True); (d / "web/assets").symlink_to(numbs.ROOT / "web/assets")
        if sys.argv[1] == "vary":
            for what, args in (("brought", ["brought@dwell=0+more=8,brought@dwell=0.3+more=8,brought@dwell=2+more=8", "tennis", "1.5,2.1", "800-829"]), ("hold", ["hold@dwell=0.1,hold@dwell=0.3,hold@dwell=0.6,hold@dwell=1.5", "tennis,golf", "0.5,1.5", "600-619"])):
                r = subprocess.run([sys.executable, "probes/poison.py", *args, "-j", "4", "-o", f"{out}/{name}-{what}.jsonl"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
                print(f"== {name} {what} ({time.time() - t0:.0f} s)\n" + "\n".join(l[:200] for l in (r.stdout.strip() or r.stderr[-1500:]).split("\n")), flush=True)
            r = subprocess.run([sys.executable, "probes/carry.py"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
            print(f"== {name} carry ({time.time() - t0:.0f} s)\n" + (r.stdout or r.stderr[-1500:]), flush=True)
        (d / "tests/test_zz_left.py").write_text(LEFT)
        for what, args in (("left", ["tests/test_zz_left.py", "-s"]), ("tests", ["tests/test_ballplay.py", "tests/test_ballfilter.py", "tests/test_ball_push.py", "tests/test_held_ball.py", "tests/test_ball_state.py"])):
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
            print(f"== {name} {what} ({time.time() - t0:.0f} s)\n" + "\n".join(l[:260] for l in (r.stdout + r.stderr[-800:]).split("\n") if what == "left" or l.startswith(("FAILED", "ERROR", "E  ")) or " passed" in l or " failed" in l), flush=True)
        if sys.argv[1] == "left":
            r = subprocess.run([sys.executable, "lab/fast.py", "main", "G1,G2", "10-29", "tennis", "-j", "4", "-o", f"{out}/{name}-G.jsonl"], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
            print(f"== {name} G1,G2 ({time.time() - t0:.0f} s)\n" + (r.stdout or r.stderr)[-1500:], flush=True)
        shutil.rmtree(d)
