"""LAB: ball tests on emulated hubs, punctual and late, the lateness the only change. One JSON line a run: python -m lab_late.run LAW TEST SEEDS KINDS [-j N]"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.signal import butter, sosfiltfilt

import evals.agentbench.hub as H
from evals.servedbalance import free_port, told
from host.base.rigdata import PARK_POSE
from host.served.runbundle import tape_file
from host.safety.accel import guard_readings
from host.tapes.runlog import RunLog

SCALE = 0.5
KINDS = {
    "ontime": {},
    "late": {"LATE_MED": "16", "LATE_P95": "63", "LATE_MAX": "124"},
    "nobrake": {"LATE_MED": "16", "LATE_P95": "63", "LATE_MAX": "124", "LATE_TTL": "0.5"},
    "sends": {"LATE_MED": "16", "LATE_P95": "63", "LATE_MAX": "124", "LATE_ONLY_SENDS": "1"},
    "mild": {"LATE_MED": "14", "LATE_P95": "30", "LATE_MAX": "45"},
}


class Sub:
    """The subprocess module as evals.agentbench.hub sees it: a hub whose flags end in LATE:<kind>:<seed> starts through lab_late.server with that lateness."""

    def Popen(self, argv, *a, **k):
        mark = next((x for x in argv if x.startswith("LATE:")), None)
        if mark:
            _, kind, seed = mark.split(":")
            argv = ["lab_late.server" if x == "host.server" else x for x in argv if x != mark]
            k["env"] = {**k["env"], **KINDS[kind], "LATE_SEED": seed, "LATE_SCALE": str(SCALE)}
        return subprocess.Popen(argv, *a, **k)

    def __getattr__(self, n):
        return getattr(subprocess, n)


H.subprocess = Sub()


def read(file):
    run, _ = RunLog.read_tape(file, frames=False)
    t, age = run.tick_t - run.tick_t[0], np.asarray(run.aim_age_ms, float)
    s = t > t[-1] - 24.0
    fs = 1 / np.median(np.diff(t))
    q = np.degrees(run.sent)
    f = lambda lo, hi: butter(2, [lo, hi], btype="band", fs=fs, output="sos")
    hf, lf = sosfiltfilt(f(8, 18), q, axis=0), sosfiltfilt(f(1, 5), q, axis=0)
    lpf = butter(2, 25, fs=fs, output="sos")
    acc = []
    for i in range(6):
        u, r = run.reads(i)
        u, k = np.unique(u - run.tick_t[0], return_index=True)
        z = sosfiltfilt(lpf, np.interp(t, u, np.degrees(r[k])))
        acc.append(np.gradient(np.gradient(z, t), t))
    a = np.abs(np.array(acc)).max(0)
    g = np.arange(t[0], t[-1], 0.00125)
    u = np.column_stack([np.interp(g, t, q[:, i]) for i in range(6)])
    v10, a10 = np.zeros_like(u), np.zeros_like(u)
    v10[4:-4] = (u[8:] - u[:-8]) / 0.01
    a10[4:-4] = (v10[8:] - v10[:-8]) / 0.01
    w10 = np.abs(a10).max(1)[g > g[-1] - 24.0]
    tt = t[np.r_[True, np.diff(t) > 2e-4]]
    guard = np.abs(guard_readings(tt, run.sent[np.r_[True, np.diff(t) > 2e-4]])[1])
    gaps = age[:-1][(np.diff(age) < -1) & s[1:]]
    out = {
        "gaps": [int(((gaps > lo) & (gaps <= hi)).sum()) for lo, hi in ((0, 20), (20, 50), (50, 1e9))],
        "a10_rms": float(np.sqrt((w10**2).mean())),
        "a10_p99": float(np.percentile(w10, 99)),
        "a10_max": float(w10.max()),
        "guard_max": float(guard[-int(24 / np.median(np.diff(tt))) :].max()),
        "age_med": float(np.nanmedian(age[s])),
        "age_p95": float(np.nanpercentile(age[s], 95)),
        "age_max": float(np.nanmax(age[s])),
        "hf": float(np.sqrt((hf[s] ** 2).mean())),
        "lf": float(np.sqrt((lf[s] ** 2).mean())),
        "acc_p99": float(np.percentile(a[s], 99)),
        "acc_max": float(a[s].max()),
        "speed_max": float(np.abs(np.gradient(q, t, axis=0))[s].max()),
    }
    b = []
    for x in np.arange(t[-1] - 24.0, t[-1] - 0.1, 0.1):
        k = (t >= x) & (t < x + 0.1)
        w = (t >= x - 0.2) & (t < x + 0.3)
        b.append(
            [
                float(np.nanmax(age[k])) if np.isfinite(age[k]).any() else -1.0,
                float(np.sqrt((lf[w] ** 2).mean())),
                float(np.sqrt((hf[k] ** 2).mean())),
                float(a[k].max()),
            ]
        )
    return out | {"bins": np.round(b, 3).tolist()}


def one(job):
    law, test, seed, kind = job
    row = {"law": law, "test": test, "seed": seed, "kind": kind}
    try:
        with H.Hub(free_port(), SCALE, ("--truth-ball", "tennis", f"LATE:{kind}:{seed}")) as hub:
            told(hub, "power", "enable")
            told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
            told(hub, "sim", "place", "xy=0,0")
            name = f"late-{law}-{test}-{seed}-{kind}"
            said = hub.cli("mode", "balance", "--test", test, "--seed", str(seed), "--record", name, timeout=280)
            file = tape_file(name, hub.state_dir / "tapes")
            if not file.is_file():
                return row | {"error": str(said)[:600]}
            trial = (said.get("result") or said).get("trial") or {}
            return (
                row | {"test_said": trial.get("test"), "ok": said.get("ok"), "checks": trial.get("checks")} | read(file)
            )
    except Exception as e:  # noqa: BLE001 -- a lab run says why and goes on
        return row | {"error": f"{type(e).__name__}: {e}"[:600]}


if __name__ == "__main__":
    law, test, seeds, kinds = sys.argv[1:5]
    n = int(sys.argv[6]) if len(sys.argv) > 6 else 2
    jobs = [(law, test, int(s), k) for s in seeds.split(",") for k in kinds.split(",")]
    with ThreadPoolExecutor(n) as ex:
        for r in ex.map(one, jobs):
            print(json.dumps(r), flush=True)
