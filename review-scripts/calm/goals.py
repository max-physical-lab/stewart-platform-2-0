"""python goals.py SEEDS(0-4) OUT.jsonl NAME: G1 and G2 on an emulated hub of the checkout it runs in, a hub a seed, the plant's own tennis ball with another relief
each: a line a point (when the ball was within 10 mm for good, how far it was after 1.5 s, how the plate swung in the point's last 1.5 s) and one a run."""
import json, os, sys

import numpy as np

import evals.servedbalance as sb
from bench import inputs
from bench.ballrun import read_ball
from control.balltests import Program
from evals.agentbench.hub import Hub
from host.base.rigdata import PARK_POSE
from host.base.tracking import step_score
from host.served.runbundle import tape_file
from host.tapes import tape
from hw.ball import BALLS

LAST_S, TRIES = 1.5, 3


def points(file):
    file, rig, cam = inputs.of(str(file))
    b = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius_mm)
    kept = tape.run_meta(b.document.header)["test"]
    t0, p = kept["t0"], Program.from_dict(kept["program"])
    if t0 is None:
        return []
    seen = np.isfinite(b.xy[:, 0])
    t, xy = b.t[seen] - t0, b.xy[seen]
    keep = (t >= 0) & (t <= p.secs)
    t, xy = t[keep], xy[keep]
    each = step_score(t, xy, list(p.targets), p.arrive_mm)["each"]
    tick, tilt, out = np.asarray(b.run.tick_t) - t0, np.asarray(b.run.setpoint)[:, 3:5], []
    ends = [x[0] for x in p.targets[1:]] + [p.secs]
    for (when, x, y), end in zip(p.targets, ends, strict=True):
        e = next((e for e in each if abs(e["t_s"] + t[0] - when) < 0.02), {})
        since = (t >= when + p.arrive_s) & (t < end)
        w = tilt[(tick >= end - LAST_S) & (tick < end)]
        off = np.hypot(*(xy[since] - [x, y]).T)
        if not len(off) or not len(w):  # the run was cut short
            break
        out.append(dict(at=when, reach=e.get("reach_s"), settle=e.get("settle_s"), exits=e.get("exits"), out_mm=round(float(off.max()), 2), rms_mm=round(float(np.sqrt((off**2).mean())), 2), sway=round(float(np.sqrt(((w - w.mean(0)) ** 2).sum(1).mean())), 3)))
    return out


def moves(file):
    """Each move, also of a run cut short: [when (s), its length (mm), how far past the target the ball went along the move and how far from the middle in the
    1.5 s after it (mm), the most tilt the plate was sent (deg)]"""
    file, rig, cam = inputs.of(str(file))
    b = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius_mm)
    kept = tape.run_meta(b.document.header)["test"]
    t0, p, out = kept["t0"], Program.from_dict(kept["program"]), []
    seen = np.isfinite(b.xy[:, 0])
    if t0 is None or not seen.any():
        return out
    t, xy, tick, tilt = b.t[seen] - t0, b.xy[seen], np.asarray(b.run.tick_t) - t0, np.asarray(b.run.setpoint)[:, 3:5]
    for when, x, y in p.targets:
        w, k = (t >= when) & (t < when + 1.5), (tick >= when) & (tick < when + 1.5)
        if not w.any() or not k.any():
            break
        way = np.array([x, y]) - xy[w][0]
        long = float(np.hypot(*way))
        out.append([when, round(long, 1), round(float(((xy[w] - [x, y]) @ (way / long)).max()), 1), round(float(np.hypot(*xy[w].T).max()), 1), round(float(np.hypot(*tilt[k].T).max()), 1)])
    return out


def start(file):
    """Around the test's start, a line every 50 ms: s from it, where the ball was seen (mm), the tilt the plate was sent (deg)"""
    file, rig, cam = inputs.of(str(file))
    b = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius_mm)
    t0 = tape.run_meta(b.document.header)["test"]["t0"]
    seen, out = np.isfinite(b.xy[:, 0]), []
    if t0 is None or not seen.any():
        return out
    t, xy, tick, tilt = b.t[seen] - t0, b.xy[seen], np.asarray(b.run.tick_t) - t0, np.asarray(b.run.setpoint)[:, 3:5]
    for at in np.arange(max(-1.0, t[0]), min(1.5, t[-1]), 0.05):
        i, j = int(np.abs(t - at).argmin()), min(int(np.searchsorted(tick, at)), len(tick) - 1)
        out.append([round(float(v), 2) for v in (at, *xy[i], *tilt[j])])
    return out


def main():
    a, _, b = sys.argv[1].partition("-")
    sb.build_daemon()
    os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk")
    with open(sys.argv[2], "a") as f:
        for seed in range(int(a), int(b or a) + 1):
            for _ in range(TRIES):
                try:
                    with Hub(sb.free_port(), 0.5, ("--truth-ball", f"tennis:relief_seed={seed}")) as hub:
                        sb.told(hub, "power", "enable")
                        for test in os.environ.get("TESTS", "G1 G2").split():
                            for go in range(TRIES):
                                # (level first: a ball set on a plate that still stands tilted from the test before rolls at once)
                                sb.told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
                                sb.told(hub, "sim", "place", "xy=0,0")
                                name = f"{test}-{seed}-{go}"
                                said = hub.cli("mode", "balance", "--test", test, "--seed", str(seed), "--record", name, timeout=sb.TRIAL_WAIT_S)
                                file = tape_file(name, hub.state_dir / "tapes")
                                if not file.is_file():
                                    raise RuntimeError(f"no recording: {said.get('error')}")
                                v = ((said.get("result") or {}).get("trial") or {}).get("test") or {}
                                os.environ["SP2_STATE_DIR"] = str(hub.state_dir)  # (its records)
                                run = sb.read(file, 24.0)
                                row = dict(host=sys.argv[3], test=test, seed=seed, go=go, ok=v.get("ok"), void=v.get("void"), fail=v.get("fail"), rail=(v.get("rail") or {}).get("contacts"), late=run["late"], late_pct=run["late_pct"], points=points(file), start=start(file), moves=moves(file))
                                f.write(json.dumps(row) + "\n")
                                f.flush()
                                print(json.dumps({k: x for k, x in row.items() if k not in ("points", "start", "moves")}), flush=True)
                                if v.get("void") is None and not run["late"]:
                                    break
                    break
                except (RuntimeError, TimeoutError, OSError) as e:
                    print("again:", str(e)[:300], flush=True)


if __name__ == "__main__":
    main()
