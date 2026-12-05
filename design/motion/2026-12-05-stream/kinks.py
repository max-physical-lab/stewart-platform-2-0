"""Where the stream filter's jerk comes from (design/motion/README.md §8 left it open: spikes of 5e4–7e4 rad/s³ at the stream's kinks; this
file's outputs are in deg: deg/s² and deg/s³).

Offline: the real machine's stream filter (host/rules/streambudget.py stream_filter, on the built assets) and crank IK (kin/crank.py), fed a
hand's motion the way the page sends it, at ωn 25 / 50 / 80. Senders (web/control/drag.js once per frame, web/control/target.js a verdict-gated
slider ≥ 33 ms apart, read on main c009d775): `tick` (the hand at every host tick: the reference), `drag60`, `slider30`, each with a send jitter and a
network delay (ordered, as over one socket); the host takes the latest arrival each tick (hwc Inbox coalescing). Conditioners: `raw` (the
filter's target is the latest arrival), `interp_arr` (the arrivals linearly interpolated in arrival time, one nominal interval late),
`interp_page` (the same in the page's send time: what a page timestamp would buy; an upper bound: the page clock's offset is taken
from the whole run and has no drift). Per run, on the commanded cranks (deg): the acceleration's
ripple above ~25 Hz (the stair's; a 40 ms mean taken off: 77 % passes at 25 Hz, ~13 % of a flick's own ~7 Hz leaks in), its jerk p99 / max, the
share of ticks near the crank cap, the ticks whose IK did not close, and the lag and rms error of x against the hand, all from SKIP s on (the
filter starts at home at rest, the hand fades in from zero over FADE s). Arm `nocap` is the same with the crank cap's trim off (the filter's
crank=None): whether the cap makes the ripple.

    uv run python design/motion/2026-12-05-stream/kinks.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from host.base.rate import HOST_HZ
from host.rules import streambudget
from host.safety.accel import A_PLAN
from kin.crank import CrankIK
from space.scene import ASSETS

SECS = 7.0
SKIP = 1.0  # s: the metrics start here
FADE = 0.5  # s: the smooth hand's fade-in from zero
SEEDS = (1, 2, 3, 4, 5)
OMEGAS = (25.0, 50.0, 80.0)
SENDERS = {"tick": None, "drag60": (1 / 60, 0.002, 0.03), "slider30": (1 / 30, 0.004, 0.0)}  # (interval s, send jitter s, share of dropped frames)
NET = (0.002, 0.003)  # s: the network's base delay and its exponential jitter's mean (one socket: arrivals keep their order)
CONDS = ("raw", "interp_arr", "interp_page")
HP = 32  # ticks: the moving mean taken off the acceleration (40 ms) — what is left is the ripple above ~25 Hz


def hand(kind: str, t: np.ndarray, rng) -> np.ndarray:
    """A hand's pose offsets from home (mm, deg), (n, 6): `smooth` a few sines 0.3–1.5 Hz on x, y, yaw; `flick` quick 15 mm moves with rests."""
    h = np.zeros((t.size, 6))
    if kind == "smooth":
        for ax, amp in ((0, 15.0), (1, 10.0), (5, 5.0)):
            for f in rng.uniform(0.3, 1.5, 3):
                h[:, ax] += amp / 3 * np.sin(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
        u = np.clip(t / FADE, 0, 1)
        h *= (10 * u**3 - 15 * u**4 + 6 * u**5)[:, None]  # from zero at rest, as the filter starts
    else:
        for k, t0 in enumerate(np.arange(0.3, SECS - 0.5, 0.7)):
            u = np.clip((t - t0) / 0.15, 0, 1)
            h[:, 0] += (15.0 if k % 2 == 0 else -15.0) * (10 * u**3 - 15 * u**4 + 6 * u**5)
    return h


def sends(sender: str, rng):
    """The page's send times (s)."""
    iv, jit, drop = SENDERS[sender]
    ts = np.arange(0.0, SECS, iv) + rng.normal(0, jit, int(np.ceil(SECS / iv)))[: int(np.ceil(SECS / iv))]
    ts = np.sort(np.clip(ts, 0, SECS))
    return ts[rng.uniform(size=ts.size) >= drop]


def run(rig, home, kind: str, sender: str, cond: str, omega: float, seed: int, cap: bool = True) -> dict:
    rng = np.random.default_rng(seed)
    n = int(SECS * HOST_HZ)
    tt = (np.arange(n) + 1) / HOST_HZ
    hand_at = lambda ts: hand(kind, np.asarray(ts, float), np.random.default_rng(seed + 1000))
    H = hand_at(tt)
    f = streambudget.stream_filter(rig, HOST_HZ, home)
    f.omega = omega
    if not cap:
        f.crank = None
    if sender != "tick":
        st = sends(sender, rng)
        arr = np.maximum.accumulate(st + NET[0] + rng.exponential(NET[1], st.size))
        val = hand_at(st)
        iv = SENDERS[sender][0]
        off = float(np.min(arr - st))  # the page clock's offset as the host would estimate it (the least delay seen)
    ik, prev, q = CrankIK(rig), None, np.empty((n, 6))
    x = np.empty((n, 6))
    j, misses = 0, 0
    for k, t in enumerate(tt):
        if sender == "tick":
            tgt = H[k]
        else:
            while j < arr.size and arr[j] <= t:
                j += 1
            if j == 0:
                tgt = np.zeros(6)
            elif cond == "raw":
                tgt = val[j - 1]
            else:
                when, ref = (arr[:j], t - iv) if cond == "interp_arr" else (st[:j], t - off - iv)
                tgt = np.array([np.interp(ref, when, val[:j, a]) for a in range(6)])
        f.set(home + tgt)
        x[k] = f.at(t)
        q[k], ok = ik.reach(x[k], prev=prev)
        misses += int(not ok.all())
        prev = q[k]
    s0 = int(SKIP * HOST_HZ)
    qd = np.degrees(q)
    acc = np.diff(qd, 2, axis=0) * HOST_HZ**2
    jerk = np.diff(acc, axis=0) * HOST_HZ
    mean = np.apply_along_axis(lambda c: np.convolve(c, np.ones(HP) / HP, mode="same"), 0, acc)
    ripple = (acc - mean)[s0:-HP]
    acc, jerk = acc[s0:], jerk[s0:]
    ex = x[:, 0] - home[0]
    lags = np.arange(0, int(0.15 * HOST_HZ))
    errs = [np.sqrt(np.mean((ex[s0 + L :] - H[s0 : n - L, 0]) ** 2)) for L in lags]
    best = int(np.argmin(errs))
    return {
        "hand": kind,
        "sender": sender,
        "cond": cond,
        "omega": omega,
        "seed": seed,
        "cap": cap,
        "ik_misses": misses,
        "ripple_rms": float(np.sqrt(np.mean(ripple**2))),
        "jerk_p99": float(np.percentile(np.abs(jerk), 99)),
        "jerk_max": float(np.abs(jerk).max()),
        "acc_max": float(np.abs(acc).max()),
        "near_cap": float(np.mean(np.abs(acc).max(axis=1) > 0.9 * A_PLAN)),
        "lag_ms": best / HOST_HZ * 1e3,
        "err_rms_mm": float(errs[best]),
    }


def main() -> None:
    rig = json.loads((ASSETS / "rig.json").read_text())
    home = np.asarray(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    out, rows = Path(__file__).with_name("kinks.jsonl"), []
    with out.open("w") as fh:
        for kind in ("smooth", "flick"):
            for sender in SENDERS:
                for cond in ("raw",) if sender == "tick" else CONDS:
                    for omega in OMEGAS:
                        for seed in SEEDS:
                            for cap in (True, False) if cond == "raw" else (True,):
                                r = run(rig, home, kind, sender, cond, omega, seed, cap)
                                rows.append(r)
                                fh.write(json.dumps(r) + "\n")
                                fh.flush()
                                print(json.dumps(r), flush=True)
    print(f"wrote {out} ({len(rows)} runs)")


if __name__ == "__main__":
    main()
