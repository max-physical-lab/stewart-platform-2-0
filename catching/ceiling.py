"""What Catch's self-imposed tilt caps cost: a ceiling screen (docs/catching-frontier.md §4, "ceiling"). NOT certified; the default is untouched.

Catch tilts at most 8° anywhere: the table home.tilt was certified to CAP 8° (catching/tiltreach.py) to save compute, steer asks 4° (TILT_MAX)
and 8° (TILT_HI) of it, and the aim law, the pull-in and the heave depth plan for the same 8° (tiltcap.NEED), the clamp of g reads tiltcap.REACH. This lifts them together, per trial
(`frontier --ceiling t18m4h18[n8]`: table cap 18°, TILT_MAX 4°, TILT_HI 18°, [the aim law, pull-in and heave depth planning for 8°: tiltcap.NEED]), from a table that is a screen, not a proof:

- `build`: for each node (z, az, d) and sector whose certified cap is at the table's 8° ceiling, the largest θ ≤ 18° (whole degrees, from 8°)
  at which the sector's five push azimuths all pass the table's own corner check at ladder level 0 (balance/cone.py _Corners: the exact
  meshes, the joint tables, the operating error ball e) - without the cover's inflation over a cell, so a few degrees above what certify_sector
  would give. Nodes under 8° keep their certified value. ~25x cheaper than certify_sector at CAP 18.
- `apply(name)`, in the worker before the first table read: home.tilt cap = min(fast table, t), tiltcap.REACH, shield.L_PHI = t, steer's
  TILT_MAX, TILT_HI. Everything else stays: the shield (Lipschitz slope, joints, IK), the drive limits (F5 filter, steer's rate/torque share),
  the plant. A pose that collides or overruns a joint shows up in the plant: `Watch` counts, per trial, the host steps with a machine-machine
  contact (not the ball's) and with a joint limit active in MuJoCo.
- `show`: arms against the base, paired (catching/compare.py), with the safety counts.

    uv run python -m catching.ceiling build [-j N] [--cap 18] -o design/out/catching/ceiling/tilt18.json
    uv run python -m catching.ceiling show <frontier-*.json or dirs …>   (main = the files without -ceil, paired per trial)
    env SP2_CEILING=t18m4h18 sh tools/throws.sh default <outdir> 4 2 0 - 1000:180   (tools/throws.sh forwards it as --ceiling)
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

CERT = 8.0  # deg: the certified table's ceiling (catching/tiltreach.py CAP)
STEP = 1.0  # deg: the build's θ step
F = (0.0, 0.25, 0.5, 0.75, 1.0)  # push azimuths tried per sector (fractions of its 45°)
TABLE = Path(__file__).resolve().parent.parent / "design" / "out" / "catching" / "ceiling" / "tilt18.json"
_ON: list = [None]


def _ok(corners, memo: dict, theta: float, k: int) -> bool:
    """Sector k's five push azimuths all pass at θ deg (memo: the node's checks, shared by neighbouring sectors)."""
    n = len(F) - 1
    for f in F:
        j = (n * k + round(n * f)) % (8 * n)
        if (theta, j) not in memo:
            memo[theta, j] = corners.passes(math.radians(theta), 2 * math.pi * j / (8 * n), 0)
        if not memo[theta, j]:
            return False
    return True


def ray(job: tuple) -> list[list[float]]:
    """Caps per d node per sector along the ray at height z toward az (deg): `rows` (the certified ones) raised to ≤ cap where they are CERT:
    the cap itself if its sector's five push azimuths all pass, else bisected on whole degrees (a cone: what passes at θ passes below). A pose
    passes as in the table's corners (balance/cone.py _Corners at ladder level 0): the exact meshes, the joint tables, the operating error
    ball e; the cover's inflation over a cell is what is left out."""
    from balance.cone import _Corners
    from space.space import FAST
    from twin.space import Space

    from .tiltreach import DS, SECTORS

    z, az, rows, cap = job
    space = Space()
    srv = space.srv.space
    P = srv.platform()
    ca, sa = math.cos(math.radians(az)), math.sin(math.radians(az))
    out = []
    for d, row in zip(DS, rows):
        row, memo = list(row), {}
        if any(x >= CERT - 1e-9 for x in row):
            r = srv.segment(P, [d * ca, d * sa, z, 0.0, 0.0, 0.0], meshes=FAST)  # (the walk from the last node)
            if r["stop"] is not None:
                out.append(row)
                continue
            corners = _Corners(srv, r["pose"], np.zeros(3), P=P)

            for k in range(SECTORS):
                if row[k] < CERT - 1e-9:
                    continue
                lo, hi = CERT, cap  # lo passes (the table's), hi unknown
                if _ok(corners, memo, hi, k):
                    lo = hi
                else:
                    while hi - lo > STEP + 1e-9:
                        mid = math.floor((lo + hi) / 2)
                        lo, hi = (mid, hi) if _ok(corners, memo, mid, k) else (lo, mid)
                row[k] = lo
            P.restore(corners.s0)
        out.append(row)
    space.close()
    return out


def build(cap: float, j: int) -> dict:
    from .machine import assets

    tilt = assets()[1]["home"]["tilt"]
    jobs = [(z, az, tilt["cap"][i][a], cap) for i, z in enumerate(tilt["z"]) for a, az in enumerate(tilt["az"])]
    with ProcessPoolExecutor(j) as ex:
        got = list(ex.map(ray, jobs, chunksize=1))
    n = len(tilt["az"])
    new = [[got[i * n + a] for a in range(n)] for i in range(len(tilt["z"]))]
    return {**tilt, "cap": new, "cap_max": cap, "uncertified": f"level-0 corner checks, whole degrees from {CERT}° (catching/ceiling.py)"}


def parse(name: str) -> tuple[float, float, float, float]:
    """`t18m4h18[n8]`: table cap, TILT_MAX, TILT_HI, and the tilt the aim law, pull-in and heave depth plan for (default: the table cap) (deg)."""
    m = re.fullmatch(r"t(\d+)m(\d+)h(\d+)(?:n(\d+))?", name)
    if not m:
        raise ValueError(f"ceiling {name!r}: want t<table°>m<TILT_MAX°>h<TILT_HI°>[n<planned need°>], e.g. t18m4h18n8")
    t, mx, h, n = m.groups()
    return float(t), float(mx), float(h), float(n if n is not None else t)


def apply(name: str) -> None:
    """The ceiling `name` for this process (once; before the first table read: tiltcap and Shield read home.tilt from assets())."""
    if _ON[0] is not None:
        assert _ON[0] == name, f"one ceiling per process: {_ON[0]} then {name}"
        return
    from . import shield, steer, tiltcap
    from .machine import assets

    t, m, h, need = parse(name)
    tab = assets()[1]["home"]["tilt"]
    full = np.asarray(json.loads(TABLE.read_text())["cap"], float)
    assert full.shape == np.shape(tab["cap"]), "ceiling table is not on home.tilt's grid: rebuild it"
    tab["cap"], tab["cap_max"] = np.minimum(full, t).tolist(), t
    tiltcap.REACH, tiltcap.NEED, tiltcap._T[:] = t, need, [None, None]
    shield.L_PHI = t  # (a cap change never outruns the normal's swing at the ceiling)
    steer.TILT_MAX, steer.TILT_HI = math.sin(math.radians(m)), math.sin(math.radians(h))
    _ON[0] = name


class Watch:
    """frontier.trial's on_step with the plant's own verdicts: host steps with a machine contact (not the ball's), with a joint limit active."""

    def __init__(self, inner=None):
        self.inner, self.con, self.lim, self.pairs, self.ball = inner, 0, 0, Counter(), None

    def __call__(self, p, catch, t0) -> None:
        import mujoco

        if self.inner is not None:
            self.inner(p, catch, t0)
        d = p.d
        if d.nefc:
            self.lim += bool((d.efc_type[:d.nefc] == mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT).any())
        if d.ncon:
            self.ball = p.m.geom("ball").id if self.ball is None and p.ball else self.ball
            g, dist = d.contact.geom[:d.ncon], d.contact.dist[:d.ncon]
            hit = (dist < 0) & ~(g == (-1 if self.ball is None else self.ball)).any(1)
            if hit.any():
                self.con += 1
                self.pairs.update(f"{p.m.geom(int(a)).name}|{p.m.geom(int(b)).name}" for a, b in g[hit][:3])

    def result(self) -> dict:
        return {"ceil_con": self.con, "ceil_lim": self.lim, "ceil_pairs": dict(self.pairs.most_common(4))}


def line(name: str, ts: list[dict], base: list[dict] | None, rng) -> str:
    """One markdown row: caught, the paired gain over base, the plant's verdicts, the tilt used, why the lost were lost."""
    from collections import Counter

    from .compare import cause, paired

    g: dict = paired(base, ts, rng) if base is not None and ts is not base else {"n": 0}
    tm = [t["tilt_max"] for t in ts if t.get("tilt_max") is not None]
    st = [t["steer_tilt_max"] for t in ts if t.get("steer_tilt_max") is not None]
    gain = f"{100 * g['gain']:+.1f} [{100 * g['ci'][0]:+.1f}, {100 * g['ci'][1]:+.1f}] (+{g['won']} −{g['lost']}; main on these {g['n']}: {round(g['n'] * (sum(not t['lost'] for t in ts) / len(ts) - g['gain']))})" if g.get("n") else ""
    lost = ", ".join(f"{k} {v}" for k, v in Counter(cause(t) for t in ts if t["lost"]).most_common())
    return (f"| {name} | {sum(not t['lost'] for t in ts)}/{len(ts)} | {gain} | {sum(bool(t.get('violated')) for t in ts)} "
            f"| {sum(t.get('ceil_con', 0) > 0 for t in ts)} ({sum(t.get('ceil_con', 0) for t in ts)}) | {sum(t.get('ceil_lim', 0) > 0 for t in ts)} "
            f"({sum(t.get('ceil_lim', 0) for t in ts)}) | {sum('error' in t for t in ts)} "
            f"| {np.percentile(tm, 50) if tm else 0:.1f} / {np.percentile(tm, 99) if tm else 0:.1f} / {max(tm, default=0):.1f} "
            f"| {np.percentile(st, 99) if st else 0:.1f} / {max(st, default=0):.1f} | {lost} |")


def show(paths: list[Path]) -> None:
    from .compare import load

    runs = load(paths)
    rng = np.random.default_rng(0)
    rows = sorted({re.sub(r"-ceil.*", "", n) for n in runs})
    pooled: dict[str, list[dict]] = {}
    head = ("| arm | caught | Δ pts [95 % CI] (+won −lost) | violated | trials with a machine contact (steps) | trials with a joint limit (steps) | errors "
            "| plate tilt p50 / p99 / max deg | steer asked p99 / max deg | lost: why |\n|---|---|---|---|---|---|---|---|---|---|")
    for row in [*rows, "ALL"]:
        base = runs.get(row) if row != "ALL" else pooled.get("")
        if base is None:
            continue
        arms = sorted(x.removeprefix(row + "-") for x in runs if x.startswith(row + "-ceil")) if row != "ALL" else sorted(k for k in pooled if k)
        print(f"\n### {row}\n\n{head}")
        if row != "ALL":
            pooled.setdefault("", []).extend(base)
        print(line("main", base, None, rng))
        for n in arms:
            ts = runs[f"{row}-{n}"] if row != "ALL" else pooled[n]
            if row != "ALL":
                pooled.setdefault(n, []).extend(ts)
            print(line(n, ts, base, rng))


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--cap", type=float, default=18.0)
    b.add_argument("-j", type=int, default=4)
    b.add_argument("-o", type=Path, default=TABLE)
    s = sub.add_parser("show")
    s.add_argument("paths", type=Path, nargs="+")
    a = ap.parse_args()
    if a.cmd == "show":
        return show(a.paths)
    t = build(a.cap, a.j)
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(t))
    c = np.array(t["cap"])
    print(f"-> {a.o}: nodes at {a.cap:g}: {int((c >= a.cap - 1e-9).sum())}, above 8: {int((c > CERT + 1e-9).sum())} of {c.size}")


if __name__ == "__main__":
    main()
