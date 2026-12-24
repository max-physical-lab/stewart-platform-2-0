"""LAB. Ball tests on the served emulated machine (host, sp2-daemon's engine, the board's own firmware), one hub a ball, several tests on it.
python lab/hub.py LAW TESTS SEED TRUTH [--scale 0.5] -o FILE    LAW as lab/tilt.py's; R, R2, ..: 20 s of balance at the centre; TRUTH a ball of hw/ball.py, more of it after a colon (tennis:relief=0)"""
import argparse, json, os, sys, time
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from core.rig import rig_of
from evals.agentbench.hub import Hub
from evals.servedbalance import build_daemon, free_port, told
from host.base.rigdata import PARK_POSE
from host.safety.ladder import loop_health
from host.served.runbundle import tape_file
from host.tapes import tape
from host.tapes.runlog import RunLog
from kin.crank import CrankIK
from kin.tilt import lean

LAWS = {"today": "", "step1": "2,74.3,0.2"}


def read(file, test, keep):
    run, doc = RunLog.read_tape(file)
    end = doc.end or {}
    ev = Counter(e.get("what") for e in doc.events if e.get("type") == "log")
    loop = loop_health(end.get("loop"), "emu").get("loop") or {}
    t, sp = np.asarray(run.tick_t), np.asarray(run.setpoint)
    ok = np.isfinite(t)
    t, sp = t[ok], sp[ok]
    q = np.degrees(CrankIK(rig_of()).reach_many(sp)[0])
    dt = np.diff(t)
    good = (dt > 1e-4) & (dt < 0.01)
    qd = np.diff(q, axis=0)[good] / dt[good, None]
    tv = np.hypot(*(np.diff(sp[:, 3:5], axis=0)[good] / dt[good, None]).T)
    tt = t[1:][good]
    kept = tape.run_meta(doc.header).get("ball") or {}
    down = next((e["t"] for e in doc.events if e.get("type") == "log" and e.get("what") == "put_down"), None)
    t0 = (down if down is not None else t[-1]) - (kept.get("secs") or 0.0)  # the trial's clock on the ticks'
    off = [[x[0] + t0, *x[1:]] for x in kept.get("off") or []]
    np.savez_compressed(keep, t=t[::4].astype(np.float64), pose=sp[::4, 3:5].astype(np.float32), ball=np.array([[x if x is not None else np.nan for x in q[:3]] for q in off], float) if off else np.zeros((0, 3)))
    w = (tt > tt[-1] - 14) & (tt < tt[-1] - 4) if len(tt) else []
    return {"ended": end.get("ended"), "events": dict(ev), "tilt_v": [float(np.sqrt(np.mean(tv**2))), float(np.percentile(tv, 99)), float(tv.max())],
            "crank_v": [float(np.sqrt(np.mean(qd**2))), float(np.abs(qd).max())], "clip_pct": float(100 * np.mean(np.abs(qd).max(1) >= 0.985 * 74.3)), "near_pct": float(100 * np.mean(np.abs(qd).max(1) >= 0.9 * 74.3)), "crank_v_mid": float(np.sqrt(np.mean(qd[w] ** 2))) if test[0] == "R" else None,
            "lean": max(float(lean(p)) for p in sp[::8]), "late_pct": round(100 * loop["overruns"] / loop["ticks"], 3) if loop else None, "late": not loop.get("valid", False)}


def main():
    ap = argparse.ArgumentParser()
    for x in ("law", "tests", "seed", "truth"):
        ap.add_argument(x)
    ap.add_argument("--scale", type=float, default=0.5)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    nums, _, ctl = a.law.partition("|")
    if nums := LAWS.get(nums, nums):
        os.environ["TILT_LAB"] = nums
    build_daemon()
    seed = int(a.seed)
    head, _, more = a.truth.partition(":")
    truth = f"rand:{seed}" if head == "rand" else f"{head}:relief_seed={seed}" + (f",{more}" if more else "")
    out = open(a.o, "a")
    t0 = time.time()
    with Hub(free_port(), a.scale, ("--truth-ball", truth)) as hub:
        told(hub, "power", "enable")
        told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
        for test in a.tests.split(","):
            row = {"law": a.law, "test": test, "seed": seed, "truth": a.truth, "at": round(time.time() - t0)}
            name = f"lab-{test}-{seed}"
            try:
                told(hub, "sim", "place", "xy=0,0")
                words = ["--secs", "20"] if test[0] == "R" else ["--test", test, "--seed", str(seed)]
                said = hub.cli("mode", "balance", *words, "--record", name, *(["--ctl", ctl] if ctl else []), timeout=400)
                res = said.get("result") or {}
                trial = res.get("trial") or {}
                v = trial.get("test") or {}
                row |= {"said": {k: x for k, x in v.items() if k not in ("checks",)}, "err": said.get("error"), "limits": res.get("limits") or trial.get("limits")}
                file = tape_file(name, hub.state_dir / "tapes")
                row |= read(file, test, f"{os.path.dirname(a.o)}/{a.law.replace(chr(124), chr(43))}-{test}-{a.truth.replace(":", "+").replace(",", "+")}-{seed}") if file.is_file() else {"error": "no recording"}
            except (RuntimeError, TimeoutError, OSError, ValueError, KeyError) as e:
                row["error"] = f"{type(e).__name__}: {e}"[:400]
            out.write(json.dumps(row, default=float) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
