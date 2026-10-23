"""The level bank: levels (rl/disturb.py) drawn over a range of difficulty, each labelled by the oracle (rl/oracle.py)
with two margins (the best closest approach to the rim; < 0: no plate motion keeps the ball on): m, clairvoyant
(F known in advance: it pre-positions for a kick it knows is coming, so it is a loose upper bound), and mc,
event-causal (no reaction before an event: the difficulty label the curriculum and the frontier use).

The oracle's authority is the machine's as the env has it: the action box (rl/region.py) for tilt and
translation, and the drive's limits (rl/cascade.py) mapped to the pose axes: a crank turns at most v_cap/N and
accelerates at most Σ_m |M⁻¹|_km·η·N·J0·amax + |M⁻¹g|_k (every drive at its ceiling, gravity helping: `authority`),
so along pose axis i the rate is at most
min_k q̇max/|Jq[k, i]| (likewise the acceleration): per axis alone, optimistic for combined moves (the oracle
bounds what is possible, so optimism is on the safe side of a frontier).

    uv run python -m rl.bank [--n 10000] [--d 0.1 3] [-j cores] [-o design/out/rl/bank.npz]   # rerun to resume

Writes the levels' arrays plus m (mm) and the bank's hash (sha256 of its arrays, the run manifest's).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import time
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any

import numpy as np

from . import law as L
from .disturb import Levels, draw, series
from .dr import DRSpec
from .oracle import Authority, Ball, causal, grid, solve
from .pool import pool
from .region import box, shape

OUT = L.LAW.parent / "bank.npz"
HERE = Path(__file__).resolve().parent
LABEL_CODE = ("oracle.py", "hop.py", "disturb.py", "crng.py", "bank.py", "dr.py")
RATE, DURATION = 800.0, 10.0


def authority(law: dict, dr: DRSpec = DRSpec()) -> Authority:
    """The machine's authority per pose axis, an upper bound: the drives at the DR's most favourable draw (ceiling
    + 2σ, inertia − its spread). A crank turns at most v_cap/N; its acceleration, the drives being coupled
    (q̈ = M⁻¹(η·N·J0·α − g)), at most Σ_m |M⁻¹|_km·η·N·J0·α_max + |M⁻¹g|_k (every drive at its ceiling, gravity
    helping). Along pose axis i alone the rate is at most min_k q̇max_k/|Jq[k, i]| (likewise the acceleration):
    per axis, optimistic for combined moves. x tilts about pitch, y about roll."""
    d = law["drive"]
    corr = dict(zip(("td_extra", "kp", "kv", "ceiling", "inertia"), d["corr"]))
    jq = np.abs(np.asarray(law["jq"], float))  # crank rad per pose SI unit
    minv = np.asarray(d["minv"]) / (corr["inertia"] * (1 - dr.inertia))
    amax = d["amax"] * corr["ceiling"] * (1 + 2 * dr.ceiling)
    qd_max = np.full(6, d["vcap"] / d["n_gear"])
    qdd_max = np.abs(minv).sum(1) * d["n_gear"] * d["j0"] * d["eta"] * amax + np.abs(minv @ np.asarray(d["g"]))
    per = np.where(jq > 0, jq, np.nan)
    rate, acc = np.nanmin(qd_max[:, None] / per, 0), np.nanmin(qdd_max[:, None] / per, 0)  # per pose axis, SI (m/s, rad/s)
    def xy(v, i, j, s=1.0):
        return float(v[i] * s), float(v[j] * s)

    b = box()
    return Authority(cap=xy(b, 4, 3), W=xy(rate, 4, 3), Wdot=xy(acc, 4, 3), P=xy(b, 0, 1), V=xy(rate, 0, 1, 1e3),
                     A=xy(acc, 0, 1, 1e3), disk=shape() == "disk")


def ball_of(law: dict) -> Ball:
    from balance.ball import BALLS
    b = BALLS[law["ball"]]
    return Ball(k=b.k, mu=b.mu, R=float(law["plate"]["radius"]), e=b.restitution)


def _label(args) -> np.ndarray:
    return label_levels(*args)


def label_levels(lv: Levels, au: Authority, ball: Ball, duration: float = DURATION) -> np.ndarray:
    """(n, 2): m, mc of each level."""
    acc, kick = series(lv, RATE, duration)
    still = Levels(**{k: v.copy() for k, v in vars(lv).items()})
    still.push_t0[:], still.push_t1[:] = np.inf, np.inf
    cont, _ = series(still, RATE, duration)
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
        with pool(jobs) as ex:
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


def code() -> str:
    """The labels' code: the levels' generator and its noise, the oracle, the authority and its DR."""
    return hashlib.sha256(b"".join((HERE / f).read_bytes() for f in LABEL_CODE)).hexdigest()[:16]


def stamp(law: dict, code_hash: str | None = None) -> dict:
    """What the labels depend on: the authority (the law's drive, frame and the region), the ball, the label code
    (code_hash: the one the labels were made with; default the code now). Not the law's own stamp: that hashes the
    fit's whole import closure, so an unrelated commit there would void a bank whose every label is unchanged."""
    return _sig({"authority": vars(authority(law)), "ball": vars(ball_of(law)), "box": box().tolist(),
                 "code": code() if code_hash is None else code_hash})


def _sig(x: Any) -> Any:
    """Floats to 9 significant digits, recursively: a stamp compares across machines (BLAS's last bits differ)."""
    if isinstance(x, dict):
        return {k: _sig(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_sig(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return float(f"{float(x):.9g}")
    return x.item() if isinstance(x, np.generic) else x


def load(path: Path = OUT, law: dict | None = None) -> tuple[Levels, np.ndarray, str]:
    """(levels, (n, 2) [m, mc], hash); with `law`, refused unless labelled with its authority and ball, in this region,
    by this code."""
    z = np.load(path)
    if law is not None:
        got, want = json.loads(str(z["stamp"])) if "stamp" in z else None, stamp(law)
        if got != want:
            raise RuntimeError(f"{path.name} was labelled under {got}, now {want}: relabel (`uv run python -m rl.bank -o {path}`)")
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
    c = code()  # once: the parts' key and the stamp name the code that labelled (an edit mid-run changes neither)
    key = digest({"levels": np.concatenate([np.ravel(v).astype(float) for v in vars(lv).values()]),
                  "au": np.concatenate([np.ravel(np.asarray(v, float)) for v in vars(au).values()]), "ball": np.array(list(vars(ball).values())),
                  "code": np.frombuffer(c.encode(), np.uint8)})
    parts = a.o.parent / f"{a.o.stem}.parts" / key  # resumable: rerun the same command after a stop
    m = label(lv, au, ball, a.j, parts=parts)
    arrays = {**vars(lv), "m": m}
    h = digest(arrays)
    np.savez_compressed(a.o, **arrays, hash=h, stamp=json.dumps(stamp(law, c)))
    meta = {"n": a.n, "d": a.d, "seed": a.seed, "hold_out": a.hold_out, "authority": vars(au), "ball": vars(ball),
            "law": law["inputs"], "hash": h, "wall_s": round(time.time() - t0, 1),
            "feasible": [float(np.mean(m[:, 0] >= 0)), float(np.mean(m[:, 1] >= 0))],
            "m_pct": np.percentile(m[:, 0], [5, 25, 50, 75, 95]).round(1).tolist(),
            "mc_pct": np.percentile(m[:, 1], [5, 25, 50, 75, 95]).round(1).tolist()}
    a.o.with_suffix(".json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta))
    shutil.rmtree(parts.parent, ignore_errors=True)


if __name__ == "__main__":
    main()
