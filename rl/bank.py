"""The level bank: levels (rl/disturb.py) drawn over a range of difficulty, each labelled by the oracle (rl/oracle.py)
with two margins (the best closest approach to the rim; < 0: no plate motion keeps the ball on): m, clairvoyant
(F known in advance: it pre-positions for a kick it knows is coming, so it is a loose upper bound), and mc,
event-causal (no reaction before an event: the difficulty label the curriculum and the frontier use).

The oracle's authority is the machine's as the env has it: the action box (rl/region.py) for tilt and
translation, and the drive's limits (rl/cascade.py) mapped to the pose axes: a crank turns at most v_cap/N and
accelerates at most N·J0·amax·M⁻¹ (its own row, the others idle), so along pose axis i the rate is at most
min_k q̇max/|Jq[k, i]| (likewise the acceleration): per axis alone, optimistic for combined moves (the oracle
bounds what is possible, so optimism is on the safe side of a frontier).

    uv run python -m rl.bank [--n 10000] [--d 0.1 3] [-j cores] [-o design/out/rl/bank.npz]   # rerun to resume

Writes the levels' arrays plus m (mm) and the bank's hash (sha256 of its arrays, the run manifest's).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import os
import shutil
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

from . import law as L
from .disturb import Levels, draw, series
from .oracle import Authority, Ball, causal, grid, solve
from .region import BOX

OUT = L.LAW.parent / "bank.npz"
HERE = Path(__file__).resolve().parent
RATE, DURATION = 800.0, 10.0


def authority(law: dict) -> Authority:
    d = law["drive"]
    corr = dict(zip(("td_extra", "kp", "kv", "ceiling", "inertia"), d["corr"]))
    jq = np.abs(np.asarray(law["jq"], float))  # crank rad per pose SI unit
    qd_max = d["vcap"] / d["n_gear"]
    minv = np.asarray(d["minv"]) / corr["inertia"]
    qdd_max = d["n_gear"] * d["j0"] * d["amax"] * corr["ceiling"] * np.diag(minv).min()
    rate = qd_max / jq.max(0)  # per pose axis, SI (m/s, rad/s)
    acc = qdd_max / jq.max(0)
    tilt_rate = min(rate[3], rate[4])  # rad/s ≈ |ṅ|
    tilt_acc = min(acc[3], acc[4])
    return Authority(cap=float(min(BOX[3], BOX[4])), W=float(tilt_rate), Wdot=float(tilt_acc), P=float(min(BOX[0], BOX[1])),
                     V=float(min(rate[0], rate[1]) * 1e3), A=float(min(acc[0], acc[1]) * 1e3))


def ball_of(law: dict) -> Ball:
    from balance.ball import BALLS
    b = BALLS[law["ball"]]
    return Ball(k=b.k, mu=b.mu, R=float(law["plate"]["radius"]))


def _label(args) -> np.ndarray:
    """(n, 2): m, mc of each level."""
    lv, au, ball = args
    acc, kick = series(lv, RATE, DURATION)
    still = Levels(**{k: v.copy() for k, v in vars(lv).items()})
    still.push_t0[:], still.push_t1[:] = np.inf, np.inf
    cont, _ = series(still, RATE, DURATION)
    out = np.empty((len(lv), 2))
    for i in range(len(lv)):
        a, k = grid(acc[i], kick[i], RATE)
        c, _ = grid(cont[i], kick[i], RATE)
        out[i, 0] = solve(a, k, lv.x0[i], lv.v0[i], au, ball)["m"]
        out[i, 1] = causal(c, a - c, k, lv.x0[i], lv.v0[i], au, ball)["m"]
    return out


def label(lv: Levels, au: Authority, ball: Ball, jobs: int = 1, chunk: int = 32, parts: Path | None = None) -> np.ndarray:
    """(n, 2) [m, mc]; with `parts` (a directory) each chunk is saved as it is labelled and a rerun skips the saved
    ones (resume after a stop: the chunks are a pure function of the levels, the authority and the ball)."""
    starts = list(range(0, len(lv), chunk))
    out: dict[int, np.ndarray] = {}
    if parts is not None:
        parts.mkdir(parents=True, exist_ok=True)
        out = {i: np.load(f) for i in starts if (f := parts / f"{i:07d}.npy").exists()}
    todo = [i for i in starts if i not in out]
    t0, done = time.time(), 0

    def keep(i: int, r: np.ndarray) -> None:
        nonlocal done
        out[i], done = r, done + 1
        if parts is not None:
            tmp = parts / f"{i:07d}.tmp.npy"
            np.save(tmp, r)
            tmp.replace(parts / f"{i:07d}.npy")
        if done % 10 == 0 or done == len(todo):
            el = time.time() - t0
            print(f"bank: {len(out)}/{len(starts)} chunks ({el:.0f} s, ~{el / done * (len(todo) - done):.0f} s left)", flush=True)

    args = [(lv.take(slice(i, i + chunk)), au, ball) for i in todo]
    if jobs <= 1:
        for i, a in zip(todo, args):
            keep(i, _label(a))
    else:
        with ProcessPoolExecutor(jobs) as ex:
            futs = {ex.submit(_label, a): i for i, a in zip(todo, args)}
            for f in as_completed(futs):
                keep(futs[f], f.result())
    return np.concatenate([out[i] for i in starts])


def digest(arrays: dict) -> str:
    h = hashlib.sha256()
    for k in sorted(arrays):
        h.update(k.encode())
        h.update(np.ascontiguousarray(arrays[k]).tobytes())
    return h.hexdigest()[:16]


def load(path: Path = OUT) -> tuple[Levels, np.ndarray, str]:
    """(levels, (n, 2) [m, mc], hash)."""
    z = np.load(path)
    lv = Levels(**{k: z[k] for k in Levels.__dataclass_fields__})
    return lv, z["m"], str(z["hash"])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--d", type=float, nargs=2, default=[0.1, 3.0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--hold-out", nargs="*", default=[])
    ap.add_argument("-j", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--law", type=Path, help="the law to label with (default design/out/rl/law.json; the cloud lane does not ship design/out)")
    ap.add_argument("-o", type=Path, default=OUT)
    a = ap.parse_args(argv)
    law = L.load(a.law) if a.law else L.load()
    rng = np.random.default_rng(a.seed)
    lv = draw(rng, a.n, rng.uniform(a.d[0], a.d[1], a.n), DURATION, hold_out=tuple(a.hold_out))
    au, ball = authority(law), ball_of(law)
    t0 = time.time()
    key = digest({"levels": np.concatenate([np.ravel(v).astype(float) for v in vars(lv).values()]),
                  "au": np.array(list(vars(au).values())), "ball": np.array(list(vars(ball).values())),
                  "code": np.frombuffer(b"".join((HERE / f).read_bytes() for f in ("oracle.py", "disturb.py", "bank.py")), np.uint8)})
    parts = a.o.parent / f"{a.o.stem}.parts" / key  # resumable: rerun the same command after a stop
    m = label(lv, au, ball, a.j, parts=parts)
    arrays = {**vars(lv), "m": m}
    h = digest(arrays)
    np.savez_compressed(a.o, **arrays, hash=h)
    meta = {"n": a.n, "d": a.d, "seed": a.seed, "hold_out": a.hold_out, "authority": vars(au), "ball": vars(ball),
            "law": law["inputs"], "hash": h, "wall_s": round(time.time() - t0, 1),
            "feasible": [float(np.mean(m[:, 0] >= 0)), float(np.mean(m[:, 1] >= 0))],
            "m_pct": np.percentile(m[:, 0], [5, 25, 50, 75, 95]).round(1).tolist(),
            "mc_pct": np.percentile(m[:, 1], [5, 25, 50, 75, 95]).round(1).tolist()}
    a.o.with_suffix(".json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta))
    shutil.rmtree(parts.parent)


if __name__ == "__main__":
    main()
