"""The runs of one text of the law, in a tree of its own (tune/run.py): python tune/work.py SPLIT N SALT GROUPS -> a json line a run.

A case is a level or a hand's doing, and its number: the number alone gives the ball, the camera, the plate's delay and the base's lean, so every variant meets the same ones."""
import json, math, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "lab")]
import numpy as np
import control.balancer, control.kfkernel
assert Path(control.kfkernel.__file__).is_relative_to(ROOT)
import fast
sys.path.insert(0, str(ROOT / "probes"))  # (lab has a poison.py of its own)
import poison

# the balls, by the seed of their draw: fixed before the first run. `tune` and `check`: to look at and to tune on; `last`: for the last run alone
SPLIT = {"tune": 10000, "check": 12000, "last": 20000}
GROUPS = {
    "goal": ["G1", "G2"],
    "fast": ["G3", "G4", "G5", "G6"],
    "push": ["H1", "H2", "H3", "H4", "H5", "H6"],
    "path": ["F1", "F3", "F5", "F7", "F13", "F14"],
    "turn": ["F9", "F10", "F11", "F12"],
    "lies": ["calm@more=8", "brought@dwell=0.3+more=8", "hold@dwell=1.5", "handend"],
    "hand": ["wiggle", "again", "hold@dwell=-0.25+go=1", "taken", "swap1"],
    "hard": ["kick", "step", "gap", "railrest", "calm@odd=0.06", "hold@dwell=0.3+odd=0.06"],
}
LATE = 0.025  # s more until the plate follows: 51 ms in all, as slow as it was ever measured (45 to 60 before #1906); without: 26, as now


def case(i):
    """(ball, frames a second, s of delay more, deg of lean, its bearing) of case i."""
    r = np.random.default_rng([i, 31])
    return ("tennis", "rand")[i % 2], (120.0, 75.0)[i // 2 % 2], LATE * (i // 4 % 3 == 2), float(r.uniform(0, 2.1)), float(r.uniform(0, 2 * math.pi))


def shake(t, a):
    """deg: rms of the tilt asked for between 4 and 15 Hz."""
    if len(t) < 100:
        return None
    u = np.arange(t[0], t[-1], 0.01)
    z = np.column_stack([np.interp(u, t, a[:, k]) for k in (0, 1)])
    k = np.arange(len(u)) - (len(u) - 1) / 2
    z = z - z.mean(0) - k[:, None] * (k @ z) / (k @ k)
    f, q = np.fft.rfftfreq(len(u), 0.01), np.abs(np.fft.rfft(z * np.hanning(len(u))[:, None], axis=0)) ** 2
    return float(math.sqrt(2 * q[(f >= 4) & (f <= 15)].sum() / len(u) ** 2 / 0.375) * (1 + fast.B.k) / fast.G * 180 / math.pi)


def test(name, seed, i, salt):
    ball, fps, late, lean, way = case(i)
    v, z, base = fast.fly("main", name, seed, ball, late, keep=True, level=(lean * math.cos(way), lean * math.sin(way)), real=True, fps=fps, salt=salt)
    w = z[:, 0] >= base
    out = dict(ok=v["ok"], void=v["void"], rail=v["rail"]["contacts"] if v.get("rail") else int(np.hypot(z[-1, 1], z[-1, 2]) > 120), shake=shake(z[w, 0], z[w, 5:7]), out=float(np.hypot(z[w, 1], z[w, 2]).max()) if w.any() else None)
    if name in ("G1", "G2"):
        r, gap = v["rest"], fast.balltests.LEVELS["G"][int(name[1]) - 1].every
        s = [e.get("settle_s") for e in v.get("steps", {}).get("each", [])]
        out |= dict(off=float(np.mean([q[1] for q in r])) if r else None, worst=float(np.mean([q[0] for q in r])) if r else None, back=float(np.mean([gap if x is None else x for x in s])) if s else None,
                    points=float(np.mean([p[0] == "ok" for p in v["points"]])) if v["points"] else None)
    elif name[0] == "H":
        s, r = [q["back_s"] for q in v.get("pushes") or []], v["rest"]
        out |= dict(back=float(np.mean([4.2 if x is None else x for x in s])) if s else None, off=float(np.mean([q[1] for q in r])) if r else None, worst=float(np.mean([q[0] for q in r])) if r else None)
    elif name[0] == "F" and v.get("path"):
        out |= dict(off=v["path"].get("rms_mm"), worst=v["path"].get("max_mm"))
    return out


def hand(name, seed, i, salt):
    ball, fps, late, lean, _ = case(i)
    if late:
        name += ("+" if "@" in name else "@") + f"late={late * 1000:g}"
    v, z = poison.fly(name, ball, lean, seed, keep=True, real=True, fps=fps, salt=salt)
    w = z[:, 0] >= z[-1, 0] - 7.0
    long = 7.0 + (8.0 if "more" in name else 0.0)
    return dict(ok=v["hits"] == 0 and v["rest"] <= 10, void=None, rail=v["hits"], shake=shake(z[w, 0], z[w, 5:7]), out=v["rmax"], off=v["rest"], worst=v["past"], back=long if v["back"] is None else v["back"])


if __name__ == "__main__":
    split, n, salt, groups = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4].split(",")
    lo = int(sys.argv[5]) if len(sys.argv) > 5 else 0
    for g in groups:
        for name in GROUPS.get(g, [g]):
            for i in range(lo, lo + n):
                f = test if name.partition("@")[0] in fast.balltests.TESTS else hand
                print(json.dumps(dict(g=g, c=name, i=i) | {k: round(x, 4) if isinstance(x, float) else x for k, x in f(name, SPLIT[split] + i, i, salt).items()}), flush=True)
