"""How low the drives' working current can go before the plate sags, driven through the hub as a client (host/client): each level sets the
current (`calrun.current`: the released G474 boots the drives with it, RAM only), holds poses that load the legs differently, and reads the
encoders against the command.

Per level, highest first: release, current, wait for off, Enable, home, `rec start`, each pose: move, settle, hold (frames sampled), then z
moves down and up at rising speeds (the dynamic load), home, `rec end`, release. The first level is the baseline; every other is judged against it at
the same pose.

Sag, at any pose of a level (the thresholds are written into the header before the first move):
  error  the mean plate pose's offset from the setpoint moves by more than ERR_MM (or ERR_DEG) from the baseline's, or any leg's mean
         crank error moves by more than LEG_DEG
  drift  over the hold the pose's peak-to-peak exceeds the baseline's by more than DRIFT_MM (or DRIFT_DEG)
  lag    on the moves at any speed a leg's crank error exceeds the baseline's at that speed by more than DYN_LEG_DEG
  fault  the hub faulted or tripped, the machine left `on`, or a move or Enable was refused
The first level that sags ends the sweep. On every way out the drives are released and the current goes back to what the file had.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.currentsweep run NAME [--hub real] [--levels 3000,2000,...] [--hold 3] [--plan]
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.currentsweep report NAME

Out: <state>/current/<name>/: header.json, samples.jsonl (one frame in a hold or a move per line), levels.jsonl (each level's verdict and its
tape's name), link.json (how it ended); `report` adds report.json and the two figures."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

import numpy as np

from core import paths
from space.scene import home_pose

LEVELS = (3000, 2400, 2000, 1600, 1300, 1000, 800, 650, 500, 400, 300, 200)  # mA, highest first
POSES = (  # (name, offset from home: mm and deg): the gravity load per leg differs between them
    ("home", (0, 0, 0, 0, 0, 0)),
    ("low", (0, 0, -10.5, 0, 0, 0)),
    ("high", (0, 0, 11.5, 0, 0, 0)),
    ("roll+", (0, 0, 0, 8, 0, 0)),
    ("roll-", (0, 0, 0, -8, 0, 0)),
    ("pitch+", (0, 0, 0, 0, 8, 0)),
    ("pitch-", (0, 0, 0, 0, -8, 0)),
)
DYNAMIC = ("low", "high", "home")  # moved through at each of SPEEDS, sampled on the way
SPEEDS = (0.3, 0.6, 1.0)  # the moves' share of the fastest the planner allows
SETTLE = 1.0  # s after a move, before the hold
ERR_MM, ERR_DEG, LEG_DEG = 0.5, 0.3, 0.30
DRIFT_MM, DRIFT_DEG = 0.2, 0.15
DYN_LEG_DEG = 0.5
CRITERION = {
    "err_mm": ERR_MM,
    "err_deg": ERR_DEG,
    "leg_deg": LEG_DEG,
    "drift_mm": DRIFT_MM,
    "drift_deg": DRIFT_DEG,
    "dyn_leg_deg": DYN_LEG_DEG,
    "settle_s": SETTLE,
}
BOOT_WAIT_S = 60.0  # the G474 boots the drives again after a new CONFIG
ENABLE_TRIES, ENABLE_GAP_S = 4, 3.0


def pose_of(name: str) -> list[float]:
    return [float(h + d) for h, d in zip(home_pose(), dict(POSES)[name], strict=True)]


def sample(f: dict) -> dict:
    """What one frame says of the legs and the plate: the encoders (host.q) and the command (host.qTarget), crank rad; pose and setpoint."""
    h = f["host"]
    return {"t": h["t"], "q": h.get("q"), "cmd": h.get("qTarget"), "pose": h.get("pose"), "set": h.get("setpoint"), "read_age_ms": h.get("readAge")}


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
        "pose_p2p": np.ptp(pose, axis=0).tolist(),
        "leg_p2p_deg": np.degrees(np.ptp(q, axis=0)).tolist(),
    }


def judge(stats: dict, base: dict) -> dict:
    """A hold against the baseline's at the same pose: the changes and which criteria they break."""
    d = np.array(stats["pose_err"]) - np.array(base["pose_err"])
    dp = np.array(stats["pose_p2p"]) - np.array(base["pose_p2p"])
    leg = np.array(stats["leg_err_deg"]) - np.array(base["leg_err_deg"])
    out: dict = {
        "err_mm": float(np.linalg.norm(d[:3])),
        "err_deg": float(np.linalg.norm(d[3:])),
        "leg_deg": float(np.abs(leg).max()),
        "drift_mm": float(np.abs(dp[:3]).max() if np.any(dp[:3] > 0) else 0.0),
        "drift_deg": float(np.abs(dp[3:]).max() if np.any(dp[3:] > 0) else 0.0),
    }
    limits = {"err_mm": ERR_MM, "err_deg": ERR_DEG, "leg_deg": LEG_DEG, "drift_mm": DRIFT_MM, "drift_deg": DRIFT_DEG}
    out["sag"] = [k for k, v in limits.items() if out[k] > v]
    return out


def _find_current(doc: object) -> list[int] | None:
    """The `current_ma` list in a `cal status` reply, wherever it sits."""
    if isinstance(doc, dict):
        if isinstance(doc.get("current_ma"), list):
            return [int(x) for x in doc["current_ma"]]
        doc = list(doc.values())
    if isinstance(doc, list):
        for v in doc:
            if (got := _find_current(v)) is not None:
                return got
    return None


def current_of(c) -> list[int]:
    got = _find_current(c.ask({"type": "cal", "action": "status"}, timeout=20.0))
    if got is None:
        raise RuntimeError("cal status says no current_ma")
    return got


def set_current(c, ma: list[int], log) -> None:
    """Released first, then the current, then the G474's boot of the drives waited out; the file is read back."""
    from .geomrec import _state, release  # lazy: defers numba

    if _state(c) != "off":
        release(c)
    c.calrun("current", ma=list(ma))
    time.sleep(2.0)  # (the CONFIG goes at once; the G474's boot starts within a tick)
    if not c.wait_for(lambda f: f["host"]["power"]["state"] == "off" and f["board"]["state"] == "off", BOOT_WAIT_S):
        raise TimeoutError(f"the G474 did not come back off within {BOOT_WAIT_S:g} s after the current {ma}")
    got = current_of(c)
    if got != list(ma):
        raise RuntimeError(f"the current is {got}, asked {ma}")
    log({"current": got})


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


def watch(c, until: float, out, tag: dict) -> list[dict]:
    """Frames until monotonic `until`, each written with `tag`: the rows that carry the encoders."""
    rows = []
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
    """Each pose held and sampled; `res["fault"]` set where the machine stopped driving."""
    from .geomrec import _go, _space_refusal  # lazy: defers numba

    for name, _ in POSES:
        try:
            _go(c, pose_of(name))
        except Exception as e:
            if _space_refusal(e) and name != "home":  # (a pose the space does not certify is skipped)
                log({"ma": ma, "pose": name, "skipped": str(e)[:200]})
                continue
            raise
        time.sleep(SETTLE)
        rows = watch(c, time.monotonic() + hold_s, out, {"ma": ma, "pose": name})
        if (why := healthy(c)) is not None:
            res["fault"] = f"at {name}: {why}"
            return
        res["holds"][name] = hold_stats(rows)
        log({"ma": ma, "pose": name, "leg_err_deg": [round(x, 3) for x in res["holds"][name]["leg_err_deg"]]})


def _move_lag(c, ma: int, pose: list[float], speed: float, out) -> float:
    """One sampled move -> the largest crank error on the way, deg."""
    plan = c.move(pose, speed)
    rows = watch(c, time.monotonic() + float(plan.get("T", 1.0)) + 0.3, out, {"ma": ma, "pose": "moving", "speed": speed})
    while c.frame(fresh=True, timeout=5.0)["host"].get("move") is not None:
        time.sleep(0.05)
    return max((float(np.degrees(np.abs(np.subtract(r["q"], r["cmd"])).max())) for r in rows), default=0.0)


def _dynamics(c, ma: int, out, log, res: dict) -> None:
    """The moves, slowest first, until the machine stops driving."""
    from .geomrec import _go  # lazy: defers numba

    _go(c, pose_of("home"))
    for speed in SPEEDS:
        worst = max(_move_lag(c, ma, pose_of(name), speed, out) for name in DYNAMIC)
        res["moving_leg_deg"][str(speed)] = worst
        log({"ma": ma, "speed": speed, "moving_leg_deg": round(worst, 3)})
        if (why := healthy(c)) is not None:
            res["fault"] = f"moving at speed {speed}: {why}"
            return


def _leave(c, res: dict, log) -> None:
    """The record ended, home if the level was clean, released: each step tried."""
    from .geomrec import _go, release  # lazy: defers numba

    steps = [lambda: c.command({"type": "rec", "action": "end"})]
    if res["fault"] is None:
        steps.append(lambda: _go(c, pose_of("home")))
    for step in (*steps, lambda: release(c)):
        try:
            step()
        except Exception as e:  # noqa: BLE001 each way out step is tried; the record says what failed
            log({"ma": res["ma"], "cleanup": f"{type(e).__name__}: {e}"[:300]})


def level(c, ma: int, name: str, out, hold_s: float, log) -> dict:
    """One level from off to off: {ma, tape, holds: {pose: stats}, moving_leg_deg: {speed: deg}, fault}."""
    from .geomrec import _go  # lazy: defers numba

    res: dict = {"ma": ma, "tape": f"{name}-{ma}", "holds": {}, "moving_leg_deg": {}, "fault": None}
    set_current(c, [ma] * 6, log)
    try:
        enable(c)
        _go(c, pose_of("home"))
        c.command({"type": "rec", "action": "start", "name": res["tape"]})
        _holds(c, ma, out, hold_s, log, res)
        if res["fault"] is None:
            _dynamics(c, ma, out, log, res)
    except Exception as e:  # noqa: BLE001 what stopped the level is its fault: a sag trips the drives or refuses the next command
        res["fault"] = f"{type(e).__name__}: {e}"
    finally:
        _leave(c, res, log)
    return res


def verdict(res: dict, base: dict) -> dict:
    """`res` with what it breaks against the baseline level: `judged` per pose, `lag_deg` per speed, `sag` the criteria broken."""
    res["judged"] = {p: judge(s, base["holds"][p]) for p, s in res["holds"].items() if p in base["holds"]}
    res["lag_deg"] = {s: v - base["moving_leg_deg"][s] for s, v in res["moving_leg_deg"].items() if s in base["moving_leg_deg"]}
    broken = {k for j in res["judged"].values() for k in j["sag"]}
    if any(v > DYN_LEG_DEG for v in res["lag_deg"].values()):
        broken.add("lag")
    if res["fault"]:
        broken.add("fault")
    res["sag"] = sorted(broken)
    return res


def _sweep(c, a: argparse.Namespace, levels: list[int], d: Path, log) -> str:
    """The levels, highest first, until one sags -> how it ended."""
    base = None
    with (d / "samples.jsonl").open("a") as out, (d / "levels.jsonl").open("a") as lv:
        for ma in levels:
            res = level(c, ma, f"cur-{a.name}", out, a.hold, log)
            out.flush()
            if base is None:
                if res["fault"] is not None or not res["holds"]:
                    lv.write(json.dumps(res) + "\n")
                    return f"stopped: the baseline level {ma} mA failed: {res['fault']}"
                base = res
            verdict(res, base)
            lv.write(json.dumps(res) + "\n")
            lv.flush()
            log({"ma": ma, "sag": res["sag"], "fault": res["fault"], "lag_deg": res["lag_deg"]})
            if res["sag"]:
                return f"sag at {ma} mA: {', '.join(res['sag'])}"
    return "done"


def run(a: argparse.Namespace) -> None:
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    levels = [int(x) for x in a.levels.split(",")] if a.levels else list(LEVELS)
    if a.plan:
        json.dump(
            {"levels": levels, "poses": {n: pose_of(n) for n, _ in POSES}, "speeds": SPEEDS, "criterion": CRITERION, "hold_s": a.hold}, sys.stdout, indent=1
        )
        return
    d = paths.out_dir("current", a.name)
    if d.exists():
        raise SystemExit(f"{d}: already recorded (a new name)")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))  # (a killed job still restores the current)
    c = Client(hub_url(a.hub), who="currentsweep")
    c.claim()
    before = current_of(c)
    d.mkdir(parents=True)
    header = {
        "name": a.name,
        "hub": a.hub,
        "levels": levels,
        "poses": {n: pose_of(n) for n, _ in POSES},
        "speeds": SPEEDS,
        "criterion": CRITERION,
        "hold_s": a.hold,
        "current_before": before,
    }
    header["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (d / "header.json").write_text(json.dumps(header, indent=1))

    def log(row: dict) -> None:
        print(json.dumps(row), flush=True)

    ended = "stopped: did not start"
    try:
        ended = _sweep(c, a, levels, d, log)
    except BaseException as e:
        ended = f"stopped: {type(e).__name__}: {e}"
        raise
    finally:
        try:
            set_current(c, before, log)
        except Exception as e:  # noqa: BLE001 written into the record's end
            ended += f"; the current NOT restored to {before}: {type(e).__name__}: {e}"
        (d / "link.json").write_text(json.dumps({"ended": ended}, indent=1))
        log({"ended": ended, "dir": str(d)})
        c.close()


def _row(lv: dict) -> dict:
    """A level's line of the report: the worst of its holds and moves."""
    js = lv.get("judged") or {}
    return {
        "ma": lv["ma"],
        "sag": lv.get("sag", []),
        "fault": lv["fault"],
        "static_leg_deg": max((float(np.abs(s["leg_err_deg"]).max()) for s in lv["holds"].values()), default=None),
        "lag_deg": max(lv.get("lag_deg", {}).values(), default=None),
        "moving_leg_deg": lv.get("moving_leg_deg"),
        **{k: max((j[k] for j in js.values()), default=None) for k in ("err_mm", "err_deg", "leg_deg", "drift_mm", "drift_deg")},
    }


def report(a: argparse.Namespace) -> None:
    from .currentplot import figures  # lazy: matplotlib

    d = paths.out_dir("current", a.name)
    header = json.loads((d / "header.json").read_text())
    levels = [json.loads(x) for x in (d / "levels.jsonl").read_text().splitlines()]
    rows = [_row(lv) for lv in levels]
    ok = [r["ma"] for r in rows if not r["sag"]]
    out = {"criterion": header["criterion"], "ended": json.loads((d / "link.json").read_text())["ended"], "baseline_ma": levels[0]["ma"], "levels": rows}
    out["lowest_without_sag_ma"] = min(ok) if ok else None
    (d / "report.json").write_text(json.dumps(out, indent=1))
    out["figures"] = [str(p) for p in figures(out, d)]
    print(json.dumps(out))


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.currentsweep")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--hub", default="dev")
    r.add_argument("--levels", default=None, help="mA, highest first")
    r.add_argument("--hold", type=float, default=3.0)
    r.add_argument("--plan", action="store_true")
    sub.add_parser("report").add_argument("name")
    a = ap.parse_args()
    {"run": run, "report": report}[a.cmd](a)


if __name__ == "__main__":
    main()
