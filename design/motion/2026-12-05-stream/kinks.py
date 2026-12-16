"""Where the stream filter's jerk comes from (design/motion/README.md §8 left it open: spikes of 5e4–7e4 rad/s³ at the stream's kinks; this
file's outputs are in deg: deg/s² and deg/s³).

Offline: the real machine's stream filter (host/rules/streambudget.py stream_filter, on the built assets) and crank IK (kin/crank.py), fed a
hand's motion the way the page sends it, at ωn 25 / 50 / 80 / 120. Senders (web/control/drag.js once per frame, web/control/target.js a verdict-gated
slider ≥ 33 ms apart, read on main c009d775): `tick` (the hand at every host tick: the reference), `drag60`, `slider30`, each with a send jitter and a
network delay (ordered, as over one socket); the host takes the latest arrival each tick (hwc Inbox coalescing). Conditioners: `raw` (the
filter's target is the latest arrival), `interp_arr` (the arrivals linearly interpolated in arrival time, one nominal interval late),
`interp_page` (the same in the page's send time: what a page timestamp would buy; an upper bound: the page clock's offset is taken
from the whole run and has no drift), `hold` (the latest arrival, played back by the filter itself: host/rules/playout.py, the product's
interp_arr with no sender's interval known: its delay is the median of the last spacings and one tick,
at most HOLD_MAX). Per run, on the commanded cranks (deg): the acceleration's
ripple above ~25 Hz (the stair's; a 40 ms mean taken off: 77 % passes at 25 Hz, ~13 % of a flick's own ~7 Hz leaks in), its jerk p99 / max, the
share of ticks near the crank cap, the ticks whose IK did not close, and the lag and rms error of x against the hand, all from SKIP s on (the
filter starts at home at rest, the hand fades in from zero, host/analysis/streamreplay.py hand). Arm `nocap` is the same with the crank cap's trim off (the filter's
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

from host.analysis.streamana import accel, ripple
from host.analysis.streamreplay import SENDERS as PAGE, hand, sends
from host.base.rate import HOST_HZ
from host.rules import streambudget
from host.safety.accel import A_PLAN
from kin.crank import CrankIK
from space.scene import ASSETS

SECS = 7.0
SKIP = 1.0  # s: the metrics start here
SEEDS = (1, 2, 3, 4, 5)
OMEGAS = (25.0, 50.0, 80.0, 120.0)
SENDERS = {
    "tick": None,
    **PAGE,
}  # the reference (the hand at every tick) and the page's senders (host/analysis/streamreplay.py)
NET = (
    0.002,
    0.003,
)  # s: the network's base delay and its exponential jitter's mean (one socket: arrivals keep their order)
CONDS = ("raw", "interp_arr", "interp_page", "hold")


def run(rig, home, kind: str, sender: str, cond: str, omega: float, seed: int, cap: bool = True) -> dict:
    rng = np.random.default_rng(seed)
    n = int(SECS * HOST_HZ)
    tt = (np.arange(n) + 1) / HOST_HZ
    hand_at = lambda ts: hand(kind, ts, seed)
    H = hand_at(tt)
    f = streambudget.stream_filter(rig, HOST_HZ, home)
    f.omega = omega
    if not cap:
        f.crank = None
    if cond != "hold":  # (the others hand the filter its target ready: each a step, as before the filter's own ramp)
        f.play.hold = 0.0
    if sender != "tick":
        st = sends(sender, SECS, rng)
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
            elif cond in ("raw", "hold"):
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
    acc, jerk = accel(qd, np.arange(len(qd)) / HOST_HZ)
    rip = ripple(acc, s0)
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
        "ripple_rms": rip,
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
