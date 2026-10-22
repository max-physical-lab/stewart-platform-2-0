"""The fast wall's speed and verdicts against a base, paired: `sh tools/rtf.sh uv run python -m space.wallab
<base ref> [--rounds n] [--work <dir>]`. Both checkouts run at once, each in a process of its own (imports and
numba warm once; host/perfab.py's base worktree and sides), on the same corpus of the machine's FAST wall
(space/project.py: the Stream gate's walks, the sliders' ranges and an RL clamp's projections), taking turns item
by item and round by round (A then B, then B then A), so a drift in load falls on both alike.

Per item, both sides digest every check the wall makes — the pose, its stop, and on a pass the solved joints, the
error ball's joint swings, ratios, IK states and residuals and the placement — so a rewrite that keeps every
verdict and every number reports `identical` (CLAUDE.md rule 8: a behaviour-preserving rewrite compares its
trajectories' hashes); and its CPU ms per check (≥ 6 rounds: the interval needs them), with the median of the rounds' paired differences
and its distribution-free 95 % interval (host/perfab.py sign_ci).

The corpus: STREAM (60 Hz slider events from home along y, x, z, roll, yaw), RANGES (the sliders' intervals at
home, home tilted, zero) and RAYS (projections from home toward seeded directions on the error ball's measure,
far past the wall: each ends in a bisection on the wall) and MESH (the mesh test's walks along the first rays:
every probe's verdict digested)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from host.perfab import Side, base_checkout, sign_ci

STREAM = [(1, 20.0), (0, 20.0), (2, 15.0), (3, 8.0), (5, 15.0)]  # (axis, amplitude mm | deg): 120 events a period
RANGES = [[0, 0, 0, 0, 0, 0], [0, 0, 0, 6, -4, 10], None]  # offsets from home (None: zero itself)
RAYS = 8  # projections from home, seeded
MESH = 4  # the first rays walked 60 (mm, deg·ρ) on the mesh test instead (meshes=True: the pipeline's, a way out's)
ITEMS = ([f"stream{k}" for k in range(len(STREAM))] + [f"ranges{k}" for k in range(len(RANGES))]
         + [f"ray{k}" for k in range(RAYS)] + [f"mesh{k}" for k in range(MESH)])

SERVE = r"""
import hashlib, json, math, sys, time
import numpy as np
import space.space as S
from space.project import ranges, project
from space.space import FAST, run
from twin.space import server
STREAM, RANGES, RAYS = json.loads(sys.argv[1])
out = lambda d: print("PERFAB " + json.dumps(d), flush=True)
eng = server()
sp = eng.space
P = sp.platform()
home = np.array(json.loads(open("web/assets/motion_space.json").read())["home"]["pose"], float)
h, n = None, 0
real = S.Space.check

def arr(x):
    return np.ascontiguousarray(np.asarray(x, float)).tobytes()

def text(v):  # a stop: a need not yet computed (space/need.py Later) by its known part, never an address
    return json.dumps(v, sort_keys=True, default=lambda x: ["later", x.plus] if hasattr(x, "plus") else repr(x)).encode()

def check(self, P_, pose, meshes=True):
    global n
    c = real(self, P_, pose, meshes)
    n += 1
    if h is not None:
        h.update(arr(pose))
        h.update(text(c["stop"]))
        if not c["stop"]:
            r, b = c["r"], c.get("ball")
            for x in (r.q, c.get("dq"), c.get("ratio"), [c.get("rigid") or 0.0], c["st"].R, c["st"].t):
                if x is not None:
                    h.update(arr(x))
            if b is not None:
                h.update(arr(b.q))
                h.update(arr(b.res))
    return c

S.Space.check = check
real_probe = S.Space._probe

def probe(self, k, meshes=True):
    global n
    v = real_probe(self, k, meshes)
    if meshes is True:  # the mesh test's probes are its walk's checks (a FAST check is counted in check)
        n += 1
    if h is not None:
        h.update(text(v))
    return v

S.Space._probe = probe
g = np.random.default_rng(2026).standard_normal((RAYS, 6))
g /= np.linalg.norm(g, axis=1, keepdims=True)
g[:, 3:] /= math.pi / 180 * 150

def item(name):
    if name.startswith("stream"):
        k = int(name[6:])
        axis, amp = STREAM[k]
        P.reset()
        sp.check(P, home, FAST)
        for j in range(120):
            to = home.copy()
            to[axis] += amp * math.sin(2 * math.pi * j / 120)
            r = run(sp.walk(P, to, meshes=FAST))
            h.update(arr(r["pose"]))
    elif name.startswith("ranges"):
        off = RANGES[int(name[6:])]
        r = run(ranges(sp, P, np.zeros(6) if off is None else home + off))
        h.update(text(r))
    elif name.startswith("mesh"):
        P.reset()
        sp.check(P, home)
        r = run(sp.walk(P, home + 60 * g[int(name[4:])]))
        h.update(arr(r["pose"]))
        h.update(text(r["stop"]))
    else:
        P.reset()
        sp.check(P, home, FAST)
        r = project(sp, P, home + 260 * g[int(name[3:])])
        h.update(arr(r["pose"]))
        h.update(text(r["stop"]))

for name in ("stream0", "ranges0", "ray0", "mesh0"):  # warm: numba, the tables, the ladder
    h = hashlib.sha256()
    item(name)
out({"ready": True})
for line in sys.stdin:
    cmd, *a = line.split()
    if cmd != "item":
        break
    h, n = hashlib.sha256(), 0
    t0 = time.process_time()
    item(a[0])
    out({"cpu": time.process_time() - t0, "checks": n, "digest": h.hexdigest()})
"""


class _Side(Side):
    def __init__(self, name: str, root: Path, cmd: list):  # host/perfab.py Side with this corpus's SERVE
        self.name = name
        env = {**os.environ, "PYTHONPATH": str(root)}
        corpus = json.dumps([STREAM, RANGES, RAYS])
        self.proc = subprocess.Popen([*cmd, "-c", SERVE, corpus], cwd=root, env=env, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._read()


def run(ref: str, rounds: int, work: Path) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="sp2-wallab-"))
    sides: list = []
    try:
        root, cmd = base_checkout(ref, work, tmp)
        sides.append(_Side("base", root, cmd))
        sides.append(_Side("work", work, [sys.executable]))
        got: dict = {k: [] for k in ITEMS}
        for r in range(rounds):
            for name in ITEMS:
                pair: list = [None, None]
                for s in (0, 1) if r % 2 == 0 else (1, 0):
                    pair[s] = sides[s].ask("item", name)
                got[name].append(pair)
        return report(got)
    finally:
        for s in sides:
            try:
                s.close()
            except subprocess.TimeoutExpired:
                s.proc.kill()
        subprocess.run(["git", "-C", str(work), "worktree", "remove", "--force", str(tmp / "base")], check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def report(got: dict) -> dict:
    """Per item: identical (every round's digests the same on both sides), checks, ms per check each side, the
    median paired difference and its interval; and the corpus's totals."""
    out, same, ta, tb = {}, True, 0.0, 0.0
    for name, rows in got.items():
        ok = all(a["digest"] == b["digest"] and a["checks"] == b["checks"] for a, b in rows)
        same &= ok
        n = rows[0][0]["checks"]
        a = np.array([x["cpu"] / x["checks"] for x, _ in rows]) * 1e3
        b = np.array([y["cpu"] / y["checks"] for _, y in rows]) * 1e3
        ta, tb = ta + float(np.median(a)) * n, tb + float(np.median(b)) * n
        lo, hi = sign_ci(b - a)
        out[name] = {"identical": ok, "checks": n, "base_ms": float(np.median(a)), "work_ms": float(np.median(b)),
                     "median_diff": float(np.median(b - a)), "ci": [lo, hi]}
        print(f"{name:8s} {n:5d} checks  base {out[name]['base_ms']:.3f} → work {out[name]['work_ms']:.3f} ms/check"
              f"  ({out[name]['median_diff']:+.3f} [{lo:+.3f}, {hi:+.3f}])  {'identical' if ok else 'DIFFER'}", flush=True)
    out["total"] = {"identical": same, "base_s": ta / 1e3, "work_s": tb / 1e3, "speedup": ta / tb if tb else None}
    print(f"total    base {ta / 1e3:.2f} s → work {tb / 1e3:.2f} s ({ta / tb:.2f}×)  verdicts "
          + ("identical" if same else "DIFFER"), flush=True)
    return out


def main(argv: list) -> dict:
    if not argv or argv[0].startswith("-"):
        raise SystemExit(__doc__)
    opt = {k: argv[argv.index(k) + 1] for k in ("--rounds", "--work") if k in argv}
    rounds = int(opt.get("--rounds", 6))
    if rounds < 6:
        raise SystemExit("--rounds: at least 6 (the paired differences' 95 % interval needs 6)")
    return run(argv[0], rounds, Path(opt.get("--work", ".")).resolve())


if __name__ == "__main__":
    main(sys.argv[1:])
