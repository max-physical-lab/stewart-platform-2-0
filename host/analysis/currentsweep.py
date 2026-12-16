"""The drives' static and dynamic characteristics against their working current, driven through the hub as a client (host/client): each level
sets a trial current (`calrun.current trial`: the released G474 boots the drives with it, RAM only; the calibration file is never written).

Per level, highest first: release, current, wait for off, Enable, home, then
  static   a tape (`rec`) while poses that load the legs differently are held; home is held twice more, reached from below and from above
           (what is left between the two is friction)
  dynamic  each chirp of MOTIONS as a recorded script (its own tape): each leg's response to the command (host/analysis/currentfrf.py)
then home and release. The hub ends the trial itself when this client is gone (host/calrun/calcurrent.py). A fault while moving stops the chirps at every lower current; the static part goes on.

The sweep goes down until a level's holds sag, then halves the current between it and the last level that held BISECT times (a
resolution of about a tenth), and ends. Sag, at any pose, judged against the first (highest) level:
  error  the mean plate pose's offset from the setpoint moves by more than ERR_MM (or ERR_DEG), or a leg's mean crank error by more than LEG_DEG
  drift  over the hold the pose's peak-to-peak grows by more than DRIFT_MM (or DRIFT_DEG)
  fault  the hub faulted or tripped, the machine left `on`, or a move or Enable was refused
Cannot keep up, at a chirp frequency f: a leg's following error beyond the first level's at f, |H(f) - H_first(f)| times the amplitude the
leg was commanded (H = read/command), reaches TRACK_DEG: the leg limit a hold is judged by, so moving is held to what holding is, and the
drive's own lag and backlash, there at every current, cancel. The lowest such f is the level's limit for that chirp; `report` gives it
with the motor torque the model says the chirp needs there. A relation is measured, no current is recommended. The load is the plate's own
(the header says whether a ball lies on it).
The thresholds are in the header before the first move. On every way out the drives are released and the trial ended, retried; if that
fails the run exits non-zero and says so.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.currentsweep run [NAME] [--hub real] [--levels 3000,2000,...] [--hold 3] [--plan]
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.currentsweep report NAME

Out: <state>/current/<name>/ takes the run's header, its samples (one held frame per line), its levels (each level's holds, verdict and
tapes' names) and how it ended; `report` (where the tapes are) adds its table and the figures."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

import numpy as np

from core import paths
from host.analysis import recdrive, runname
from host.served import runbundle
from space.scene import home_pose

LEVELS: tuple[int, ...] = (3000, 2400, 2000, 1600, 1300, 1000, 800, 650, 500, 400, 300, 200)  # mA, highest first
POSES = (  # (name, offset from home: mm and deg), held in this order: home_up is reached from below, home_down from above
    ("home", (0, 0, 0, 0, 0, 0)),
    ("low", (0, 0, -10.5, 0, 0, 0)),
    ("home_up", (0, 0, 0, 0, 0, 0)),
    ("high", (0, 0, 11.5, 0, 0, 0)),
    ("home_down", (0, 0, 0, 0, 0, 0)),
    ("roll+", (0, 0, 0, 8, 0, 0)),
    ("roll-", (0, 0, 0, -8, 0, 0)),
    ("pitch+", (0, 0, 0, 0, 8, 0)),
    ("pitch-", (0, 0, 0, 0, -8, 0)),
)
MOTIONS = (  # (name, params of the sweep routine): the acceleration rises with the frequency; all legs together, then legs against each other
    ("heave", {"amp": [0, 0, 5.0, 0, 0, 0], "f0": 0.5, "f1": 6.0, "secs": 30.0}),
    ("roll", {"amp": [0, 0, 0, 2.0, 0, 0], "f0": 0.5, "f1": 6.0, "secs": 30.0}),
)
SETTLE = 1.0  # s after a move, before the hold
ERR_MM, ERR_DEG, LEG_DEG = 0.5, 0.3, 0.30
DRIFT_MM, DRIFT_DEG = 0.2, 0.15
LIMITS = {"err_mm": ERR_MM, "err_deg": ERR_DEG, "leg_deg": LEG_DEG, "drift_mm": DRIFT_MM, "drift_deg": DRIFT_DEG}
TRACK_DEG = LEG_DEG  # a chirp is not followed where a leg's error grows by what a hold may
BISECT = 2  # halvings of the interval between the last level that held and the first that sags
CRITERION = {**LIMITS, "track_deg": TRACK_DEG, "bisect": BISECT, "settle_s": SETTLE}
BOOT_WAIT_S = 60.0  # the G474 boots the drives again after a new CONFIG
ENABLE_TRIES, ENABLE_GAP_S = 4, 3.0
RESTORE_TRIES, RESTORE_GAP_S = 3, 5.0


def pose_of(name: str) -> list[float]:
    return [float(h + d) for h, d in zip(home_pose(), dict(POSES)[name], strict=True)]


def sample(f: dict) -> dict:
    """What one frame says of the legs and the plate: the encoders (host.q) and the command (host.qTarget), crank rad; pose and setpoint."""
    h = f["host"]
    return {
        "t": h["t"],
        "q": h.get("q"),
        "cmd": h.get("qTarget"),
        "pose": h.get("pose"),
        "set": h.get("setpoint"),
        "read_age_ms": h.get("readAge"),
    }


def hold_stats(rows: list[dict]) -> dict:
    """A hold's mean errors (pose - setpoint; q - command, deg) and peak-to-peak of the pose."""
    q = np.array([r["q"] for r in rows], float)
    cmd = np.array([r["cmd"] for r in rows], float)
    pose = np.array([r["pose"] for r in rows], float)
    sp = np.array([r["set"] for r in rows], float)
    return {
        "n": len(rows),
        "pose_err": (pose - sp).mean(axis=0).tolist(),
        "leg_err_deg": np.degrees((q - cmd).mean(axis=0)).tolist(),
        "q_deg": np.degrees(q.mean(axis=0)).tolist(),
        "pose_p2p": np.ptp(pose, axis=0).tolist(),
        "leg_p2p_deg": np.degrees(np.ptp(q, axis=0)).tolist(),
    }


def judge(stats: dict, base: dict) -> dict:
    """A hold against the baseline's at the same pose: the changes and which criteria they break."""
    d = np.array(stats["pose_err"]) - np.array(base["pose_err"])
    dp = np.clip(np.array(stats["pose_p2p"]) - np.array(base["pose_p2p"]), 0.0, None)
    leg = np.array(stats["leg_err_deg"]) - np.array(base["leg_err_deg"])
    out: dict = {
        "err_mm": float(np.linalg.norm(d[:3])),
        "err_deg": float(np.linalg.norm(d[3:])),
        "leg_deg": float(np.abs(leg).max()),
        "drift_mm": float(dp[:3].max()),
        "drift_deg": float(dp[3:].max()),
    }
    out["sag"] = [k for k, v in LIMITS.items() if not out[k] <= v]  # (a value that is not a number breaks it too)
    return out


def verdict(res: dict, base: dict) -> dict:
    """`res` with what its holds break against the baseline level: `judged` per pose, `sag` the criteria broken."""
    res["judged"] = {p: judge(s, base["holds"][p]) for p, s in res["holds"].items() if p in base["holds"]}
    broken = {k for j in res["judged"].values() for k in j["sag"]}
    res["sag"] = sorted(broken)
    return res


def _find(doc: object, key: str) -> list[int] | None:
    """The list under `key` in a `cal status` reply, wherever it sits."""
    if isinstance(doc, dict):
        if isinstance(doc.get(key), list):
            return [int(x) for x in doc[key]]
        doc = list(doc.values())
    if isinstance(doc, list):
        for v in doc:
            if (got := _find(v, key)) is not None:
                return got
    return None


def current_of(c) -> list[int]:
    """What the drives are booted with (a trial's current, else the file's)."""
    got = _find(c.ask({"type": "cal", "action": "status"}, timeout=20.0), "current_live_ma")
    if got is None:
        raise RuntimeError("cal status says no current_live_ma")
    return got


def _boot(c, want: list[int], log, **cmd) -> None:
    """Released first, then `calrun.current` with `cmd`, the G474's boot of the drives waited out; the current read back is `want`."""

    if recdrive.state(c) != "off":
        recdrive.release(c)
    c.calrun("current", **cmd)
    time.sleep(2.0)  # (the CONFIG goes at once; the G474's boot starts within a tick)
    if not c.wait_for(lambda f: f["host"]["power"]["state"] == "off" and f["board"]["state"] == "off", BOOT_WAIT_S):
        raise TimeoutError(f"the G474 did not come back off within {BOOT_WAIT_S:g} s after the current {want}")
    got = current_of(c)
    if got != list(want):
        raise RuntimeError(f"the current is {got}, want {want}")
    log({"current": got})


def set_current(c, ma: list[int], log) -> None:
    _boot(c, ma, log, ma=list(ma), trial=True)


def restore(c, connect, before: list[int], log) -> str | None:
    """The trial ended and the drives back on `before`: up to RESTORE_TRIES, on a new connection after the first. -> None, or why not."""
    why = None
    for k in range(RESTORE_TRIES):
        try:
            if k:
                time.sleep(RESTORE_GAP_S)
                c.close()
                c = connect()
            _boot(c, before, log, end=True)
            break
        except Exception as e:  # noqa: BLE001 each try's failure is recorded; the last one is the run's
            why = f"{type(e).__name__}: {e}"
            log({"restore_try": k + 1, "failed": why})
    else:
        c.close()
        return why
    c.close()
    return None


def enable(c) -> None:
    from host.client.api import Refused  # lazy: defers aiohttp

    for k in range(ENABLE_TRIES):
        try:
            c.power("enable", timeout=30)
            return
        except Refused:
            if k == ENABLE_TRIES - 1:
                raise
            time.sleep(ENABLE_GAP_S)


def watch(c, secs: float, out, tag: dict) -> list[dict]:
    """Frames for `secs`, each written with `tag`: the rows that carry the encoders."""
    rows, until = [], time.monotonic() + secs
    while time.monotonic() < until:
        r = {**tag, **sample(c.frame(fresh=True, timeout=5.0))}
        out.write(json.dumps(r) + "\n")
        if r["q"] is not None:
            rows.append(r)
    return rows


def healthy(c) -> str | None:
    """Why the machine is no longer driving cleanly, or None."""
    f = c.frame(fresh=True, timeout=5.0)
    h = f["host"]
    if h["power"]["state"] != "on":
        return f"power {json.dumps(h['power'])}"
    if h.get("failed") or h.get("tripped"):
        return f"failed {h.get('failed')!r}, tripped {h.get('tripped')!r}"
    return None


def _holds(c, ma: int, out, hold_s: float, log, res: dict) -> None:
    """Each pose held and sampled on the static tape; `res["fault"]` set where the machine stopped driving."""

    for name, _ in POSES:
        try:
            recdrive.go(c, pose_of(name))
        except Exception as e:
            if recdrive.space_refusal(e) and name != "home":  # (a pose the space does not certify is skipped)
                log({"ma": ma, "pose": name, "skipped": str(e)[:200]})
                continue
            raise
        time.sleep(SETTLE)
        rows = watch(c, hold_s, out, {"ma": ma, "pose": name})
        if (why := healthy(c)) is not None:
            res["fault"] = f"at {name}: {why}"
            return
        res["holds"][name] = hold_stats(rows)
        log({"ma": ma, "pose": name, "leg_err_deg": [round(x, 3) for x in res["holds"][name]["leg_err_deg"]]})


def tag_of(prefix: str, ma: int, kind: str) -> str:
    """The hub recording of one level's `kind` (static, or a motion)."""
    return f"{prefix}-{ma}-{kind}"


def _static(c, ma: int, name: str, out, hold_s: float, log, res: dict) -> None:
    res["tape"] = tag_of(name, ma, "static")
    c.command({"type": "rec", "action": "start", "name": res["tape"]})
    try:
        _holds(c, ma, out, hold_s, log, res)
    finally:
        c.command({"type": "rec", "action": "end"})


def _dynamic(c, ma: int, name: str, log, res: dict) -> None:
    """Each chirp as a recorded script, until one leaves the machine not driving (`res["dyn_fault"]`)."""
    from .imurec import run_motion  # lazy: defers numba

    for motion, params in MOTIONS:
        recdrive.go(c, pose_of("home"))
        tag = tag_of(name, ma, motion)
        try:
            ran, rec = run_motion(c, tag, "chirp", dict(params), log=lambda s: print(s, flush=True))
        except Exception as e:  # noqa: BLE001 a drive that cannot follow faults the machine: the limit, recorded
            res["dyn_fault"] = f"{motion}: {type(e).__name__}: {e}"
            return
        why = healthy(c)
        res["motions"].append({"name": motion, "tag": tag, "params": ran, "ended": rec.get("ended"), "fault": why})
        log({"ma": ma, "motion": motion, "ended": rec.get("ended"), "fault": why})
        if why is not None:
            res["dyn_fault"] = f"{motion}: {why}"
            return


def _leave(c, res: dict, log) -> None:
    """Home if the level was clean, released: each step tried."""

    steps = [] if res["fault"] or res["dyn_fault"] else [lambda: recdrive.go(c, pose_of("home"))]
    for step in (*steps, lambda: recdrive.release(c)):
        try:
            step()
        except Exception as e:  # noqa: BLE001 each way out step is tried; the record says what failed
            log({"ma": res["ma"], "cleanup": f"{type(e).__name__}: {e}"[:300]})


def level(c, ma: int, name: str, out, hold_s: float, log, moving: bool) -> dict:
    """One level from off to off: {ma, tape, holds: {pose: stats}, motions: [...], fault (holds), dyn_fault (chirps)}; `moving`: run the chirps."""

    res: dict = {"ma": ma, "tape": None, "holds": {}, "motions": [], "fault": None, "dyn_fault": None}
    set_current(c, [ma] * 6, log)
    try:
        enable(c)
        recdrive.go(c, pose_of("home"))
        _static(c, ma, name, out, hold_s, log, res)
        if res["fault"] is None and moving:
            _dynamic(c, ma, name, log, res)
    except Exception as e:  # noqa: BLE001 what stopped the level is its fault: a sag trips the drives or refuses the next command
        res["fault"] = f"{type(e).__name__}: {e}"
    finally:
        _leave(c, res, log)
    return res


def sweep(c, a: argparse.Namespace, levels: list[int], d: Path, log) -> str:
    """The levels, highest first, until one's holds sag or fault; then BISECT halvings between it and the last that held -> how it ended."""
    base, held, broke, moving_above = (
        None,
        0,
        None,
        0,
    )  # (moving_above: chirps run only above the highest current one faulted them at)
    todo, halvings = list(levels), BISECT
    with (d / "samples.jsonl").open("a") as out, (d / "levels.jsonl").open("a") as lv:
        while todo:
            ma = todo.pop(0)
            res = level(c, ma, f"cur-{a.name}", out, a.hold, log, ma > moving_above)
            out.flush()
            if base is None:
                if res["fault"] is not None or not res["holds"]:
                    lv.write(json.dumps(res) + "\n")
                    return f"stopped: the baseline level {ma} mA failed: {res['fault']}"
                base = res
            verdict(res, base)
            lv.write(json.dumps(res) + "\n")
            lv.flush()
            log({"ma": ma, "sag": res["sag"], "fault": res["fault"], "dyn_fault": res["dyn_fault"]})
            if res["dyn_fault"]:
                moving_above = max(moving_above, ma)
            if res["fault"] or res["sag"]:
                broke, todo = res, []
            else:
                held = ma
            if broke is not None and not todo and halvings:
                mid = round((held + broke["ma"]) / 2 / 10) * 10
                if broke["ma"] < mid < held:
                    todo, halvings = [mid], halvings - 1
    if broke is None:
        return "done: every level held"
    what = (
        f"fault at {broke['ma']} mA: {broke['fault']}"
        if broke["fault"]
        else f"sag at {broke['ma']} mA: {', '.join(broke['sag'])}"
    )
    return f"{what}; holds at {held} mA"


def parse_levels(text: str | None) -> list[int]:
    """`--levels`, strictly descending (the first is the baseline the others are judged against) within the drives' range."""
    from host.link.wire import CURRENT_MAX, CURRENT_MIN  # lazy: defers the link

    levels = [int(x) for x in text.split(",")] if text else list(LEVELS)
    if any(a <= b for a, b in zip(levels, levels[1:], strict=False)) or not all(
        CURRENT_MIN <= x <= CURRENT_MAX for x in levels
    ):
        raise SystemExit(f"--levels {text}: mA, strictly descending, each {CURRENT_MIN}-{CURRENT_MAX}")
    return levels


def connect(hub: str):
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    c = Client(hub_url(hub), who="currentsweep")
    c.claim()
    return c


def run(a: argparse.Namespace) -> None:
    levels = parse_levels(a.levels)
    plan = {
        "levels": levels,
        "poses": {n: pose_of(n) for n, _ in POSES},
        "motions": MOTIONS,
        "criterion": CRITERION,
        "hold_s": a.hold,
    }
    if a.plan:
        json.dump(plan, sys.stdout, indent=1)
        return
    a.name = runname.settle(
        a.name,
        "sweep",
        lambda n: paths.out_dir("current", n),
        lambda n: [tag_of(f"cur-{n}", ma, kind) for ma in levels for kind in ("static", *(m for m, _ in MOTIONS))],
        overwrite=a.overwrite,
    )
    d = paths.out_dir("current", a.name)
    signal.signal(
        signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt())
    )  # (a killed job still ends the trial)
    c = connect(a.hub)
    before = current_of(c)
    d.mkdir(parents=True)
    sensed = c.ask({"type": "sense"})  # (the load is the plate's own, plus a ball if one lies on it: the record says)
    seen = sensed.get("ball") if isinstance(sensed, dict) else None
    header = {
        "name": a.name,
        "hub": a.hub,
        **plan,
        "ball": seen,
        "current_before": before,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (d / "header.json").write_text(json.dumps(header, indent=1))

    def log(row: dict) -> None:
        print(json.dumps(row), flush=True)

    ended, left = "stopped: did not start", None
    try:
        ended = sweep(c, a, levels, d, log)
    except BaseException as e:
        ended = f"stopped: {type(e).__name__}: {e}"
        raise
    finally:
        left = restore(c, lambda: connect(a.hub), before, log)
        if left is not None:
            ended += f"; the trial NOT ended, the drives may not be on {before}: {left}"
        (d / "link.json").write_text(json.dumps({"ended": ended}, indent=1))
        log({"ended": ended, "dir": str(d)})
    if left is not None:
        raise SystemExit(
            f"{ended}. The hub ends the trial once this client is gone and the machine is off: check `cal status` current_live_ma"
        )


def static_row(lv: dict) -> dict:
    """A level's holds as one line: the largest leg and plate errors, what is left between reaching home from below and from above."""
    holds, judged = lv["holds"], lv.get("judged") or {}
    up, down = holds.get("home_up"), holds.get("home_down")
    return {
        "ma": lv["ma"],
        "sag": lv.get("sag", []),
        "leg_err_deg": max((float(np.abs(s["leg_err_deg"]).max()) for s in holds.values()), default=None),
        "friction_deg": float(np.abs(np.subtract(up["q_deg"], down["q_deg"])).max()) if up and down else None,
        **{k: max((j[k] for j in judged.values()), default=None) for k in ("err_mm", "drift_mm", "leg_deg")},
    }


def dynamic_rows(levels: list[dict], criterion: dict, bands: dict) -> list[dict]:
    """Each level's chirps against the first level's: where it stops following, and the torque the chirp needs there."""
    from .currentfrf import analyse, limit, torque_at, torque_model  # lazy: MuJoCo, scipy

    model = torque_model(home_pose())
    base = {m["name"]: analyse(runbundle.tape_file(m["tag"])) for m in levels[0]["motions"]}
    rows = []
    for lv in levels:
        for m in lv["motions"]:
            if m["name"] not in base:
                continue
            res = analyse(runbundle.tape_file(m["tag"]))
            got = limit(res, base[m["name"]], criterion["track_deg"], bands[m["name"]])
            torque = None if got["first_f"] is None else torque_at(res, model, got["first_f"])
            rows.append({"ma": lv["ma"], "motion": m["name"], "fault": m["fault"], **res, **got, "torque_mNm": torque})
    return rows


def report(a: argparse.Namespace) -> None:
    from .currentplot import figures  # lazy: matplotlib

    d = paths.out_dir("current", a.name)
    header = json.loads((d / "header.json").read_text())
    levels = [json.loads(x) for x in (d / "levels.jsonl").read_text().splitlines()]
    bands = {name: (p["f0"], p["f1"]) for name, p in header["motions"]}
    out = {
        "criterion": header["criterion"],
        "ball": header.get("ball"),
        "ended": json.loads((d / "link.json").read_text())["ended"],
        "static": sorted((static_row(lv) for lv in levels), key=lambda r: -r["ma"]),
        "bands": bands,
        "dynamic": dynamic_rows(levels, header["criterion"], bands),
        "faults": [
            {"ma": lv["ma"], "static": lv["fault"], "moving": lv["dyn_fault"]}
            for lv in levels
            if lv["fault"] or lv["dyn_fault"]
        ],
    }
    (d / "report.json").write_text(json.dumps(out, indent=1))
    follow = [{k: r[k] for k in ("ma", "motion", "first_f", "torque_mNm")} for r in out["dynamic"]]
    print(json.dumps({"ended": out["ended"], "static": out["static"], "follow": follow, "faults": out["faults"]}))
    print(json.dumps({"figures": [str(p) for p in figures(out, d)]}))


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.currentsweep")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    runname.add_arguments(r)
    r.add_argument("--hub", default="dev")
    r.add_argument("--levels", default=None, help="mA, highest first")
    r.add_argument("--hold", type=float, default=3.0)
    r.add_argument("--plan", action="store_true")
    sub.add_parser("report").add_argument("name")
    a = ap.parse_args()
    {"run": run, "report": report}[a.cmd](a)


if __name__ == "__main__":
    main()
