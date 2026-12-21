"""The plate IMU's campaign, driven through the hub as a client (host/client): what the IMU sees against the encoders and the camera.

Two parts, each where its parameters are seen (host/cal/imudyn.py):
- holds: the plate still at poses that tilt (±12°) and turn (yaw ±15°) it both ways, each a camd still (`cal.vision.still`: the
  encoders and the board's corners at the same exposures) with the IMU's samples over it. Gravity alone: level, sensitivity, bias, and
  each still's tilt three ways (IMU, encoders, camera).
- motions: recorded scripts (tapes: each leg's reads with their G474 stamps), per-axis chirps and an all-axis wave and a brown noise
  under the IMU at its full rate. The rates: the IMU's lag, its mount (the gyro turns about every axis), the frequency response
  against the encoders; the accelerations: its place on the plate (lever arm).
All through: the IMU stream is held through the hub (`esp hold` at the start, `esp release` at the end, never a raw `imu <rate>`),
its lines read back from the hub (`esp lines`, the hub keeps AUX_KEEP of them) with their
arrival on this process's monotonic clock (felix: camd's too), and the hub's link time against it (each frame's host.t), so the
analysis (host/analysis/imuana.py) maps every sample to the encoders' clock.

Out: <state>/imu/<name>/: header (JSON: the store, the plan, the IMU's range), imu.jsonl (the ESP's lines: seq, mono, text),
clock.jsonl (mono, link t), holds.jsonl (one still per line), motions.jsonl (one tape per line), link (JSON: how it ended).

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imurec record [NAME] [--hub real] [--holds 24] [--seed 1] [--plan]
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imuana NAME
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imurec calibrate [NAME] [--hub real]   # the system's own: record, identify, store, say the lean
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imurec level [NAME] [--hub real]       # ~1 min of stills: the base's level, stored (Balance reads it)

Ends holding at home; stopped early (a fault, a refusal), the drives are stopped and held."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from dataclasses import astuple
from pathlib import Path

import numpy as np

from core import paths
from host.calrun.calreads import store
from host.served import runbundle
from host.sense import imumount as IM
from space.scene import home_pose

from . import runname
from . import recdrive

HOLD_SPAN = np.array(
    [15, 15, 10, 12, 12, 15.0]
)  # mm, deg about home: the holds' box (the task space's ±25 mm, ±15°, yaw ±20°, kept in)
WIDE_SPAN = np.array(
    [25, 25, 15, 14, 14, 20.0]
)  # mm, deg: --wide's holds, the task space's box (a pose the space refuses is skipped)
HOME_EVERY = 6
SETTLE = 1.0  # s held before a still
HOLD_READ = 2.0  # s of the encoders read at a hold without the camera (--no-camera: the board off the plate)
STREAM_HZ = 200  # Hz: 1 kHz lines load the G474 (2026-12-04 A/B, held on: tx_refused 17-33/s -> 152-168/s, f5_deferred x1.8; 200 Hz as off)
SEQ_MOD = 1 << 16  # the hub's line seq: 16 bits (it wraps every 65536 lines: 65 s at 1 kHz)
POLL = 0.25  # s between `esp lines` reads: 50 lines a read at STREAM_HZ (250 at 1 kHz), under its 1024 and the hub's AUX_KEEP 16384
MOTIONS = (  # (script, params): each under the recorder's 2 min
    ("chirp", {"amp": [0, 0, 0, 4, 0, 0], "f0": 0.2, "f1": 5.0, "secs": 40.0}),
    ("chirp", {"amp": [0, 0, 0, 0, 4, 0], "f0": 0.2, "f1": 5.0, "secs": 40.0}),
    ("chirp", {"amp": [0, 0, 0, 0, 0, 5], "f0": 0.2, "f1": 5.0, "secs": 40.0}),
    ("chirp", {"amp": [8, 0, 0, 0, 0, 0], "f0": 0.2, "f1": 4.0, "secs": 40.0}),
    ("chirp", {"amp": [0, 8, 0, 0, 0, 0], "f0": 0.2, "f1": 4.0, "secs": 40.0}),
    ("chirp", {"amp": [0, 0, 5, 0, 0, 0], "f0": 0.2, "f1": 4.0, "secs": 40.0}),
    ("wave", {"amp": [8, 8, 5, 5, 5, 6], "hz": 1.5, "secs": 60.0, "mix": 3, "seed": 1}),
    ("brown", {"amp": [8, 8, 5, 5, 5, 6], "fc": 3.0, "secs": 60.0, "seed": 1}),
)


# --wide (user 12-05: the camera, the IMU and the encoders compared over a wide space and time, 6 pose axes x frequency): per axis three
# chirps, slow and large (the space), mid, fast and small (the time: up to the IMU's 41 Hz DLPF / 5), then all axes at once, Brownian in
# three bands and a multisine. Peak amplitudes per axis (mm, deg); a script the hub refuses is asked again at SCALE_DOWN of it.
BANDS = (  # (f0, f1 Hz, secs, peak per axis): the large ones near the task space's box, the fast ones at ~0.3 g / ~60 dps
    (0.05, 0.6, 60.0, np.array([22, 22, 14, 12, 12, 18.0])),
    (0.5, 3.0, 40.0, np.array([8, 8, 5, 5, 5, 6.0])),
    (2.0, 8.0, 30.0, np.array([1.5, 1.5, 1.0, 1.0, 1.0, 1.2])),
)
SCALE_DOWN, SCALE_TRIES = 0.7, 4  # a refused script's amplitude: x0.7 each time, at most 4 asks


def wide_motions() -> tuple:
    """The --wide campaign's motions: each axis's three chirps (BANDS), then all axes: brown at 0.3, 1.5 and 5 Hz, a 1.5 Hz multisine."""
    out = []
    for f0, f1, secs, peak in BANDS:
        for ax in range(6):
            amp = np.zeros(6)
            amp[ax] = peak[ax]
            out.append(("chirp", {"amp": amp.tolist(), "f0": f0, "f1": f1, "secs": secs}))
    big, mid, fast = (b[3] for b in BANDS)
    out += [
        ("brown", {"amp": (0.8 * big).tolist(), "fc": 0.3, "secs": 90.0, "seed": 2}),
        ("brown", {"amp": (1.5 * mid).tolist(), "fc": 1.5, "secs": 60.0, "seed": 3}),
        ("brown", {"amp": (2.0 * fast).tolist(), "fc": 5.0, "secs": 60.0, "seed": 4}),
        ("wave", {"amp": mid.tolist(), "hz": 1.5, "secs": 60.0, "mix": 3, "seed": 5}),
    ]
    return tuple(out)


def plan(n: int, seed: int = 1, span=HOLD_SPAN) -> list[dict]:
    """n holds: home every HOME_EVERY-th, the rest uniform in `span` about home (in random order: no tour)."""
    rng = np.random.default_rng(seed)
    h = home_pose()
    return [
        {
            "k": k,
            "home": k % HOME_EVERY == 0,
            "target": (h if k % HOME_EVERY == 0 else h + rng.uniform(-1, 1, 6) * span).tolist(),
        }
        for k in range(n)
    ]


LEVEL_YAW, LEVEL_TILT = (
    18.0,
    6.0,
)  # deg: `level`'s holds turn the plate both ways (a bias turns with it, the base's level does not) and tilt it


def level_rows() -> list[dict]:
    """`level`'s holds: home and ±yaw twice (the halves that must agree), then each tilt both ways, then home."""
    yaws = [(0.0, 0.0, y) for y in (0.0, LEVEL_YAW, -LEVEL_YAW)] * 2
    tilts = [(LEVEL_TILT, 0.0, 0.0), (-LEVEL_TILT, 0.0, 0.0), (0.0, LEVEL_TILT, 0.0), (0.0, -LEVEL_TILT, 0.0)]
    h = home_pose()
    return [
        {"k": k, "home": not any(o), "target": (h + np.r_[0.0, 0.0, 0.0, o]).tolist()}
        for k, o in enumerate([*yaws, *tilts, (0.0, 0.0, 0.0)])
    ]


CALIBRATE_RUNS = 3  # `calibrate`'s runs: the run-to-run check (the gate wants two) with one to spare; ~3 min of motion
HOP_MOVE, HOP_DWELL, HOP_RUN = (
    0.5,
    0.8,
    40,
)  # s: a hop's move (the routines' shortest, host/session/posehold.py MIN_MOVE) and the still after it; hops a run
# (a routine starts at home and lasts at most 120 s). A short gap between two stills keeps the gyro's bias drift small (the 12-05 holds' 4-5 s hops left 0.23 deg).


def hop_motions(n: int, seed: int = 1, pingpong: bool = False, span=HOLD_SPAN, step=HOLD_SPAN / 2) -> tuple:
    """`n` hops as waypoints motions (the motions' own path: a routine, a tape per run), HOP_RUN to a run, each run from home. A random walk
    of uniform ±`step` clipped to ±`span` about home, or (`pingpong`) home and one pose `step` away in turn: its round trips come back to the
    same encoders, so the gyro's turns around them must cancel without FK (what is left is the gyro's own error)."""
    rng = np.random.default_rng(seed)
    b = np.clip(rng.uniform(0.5, 1.0, 6) * rng.choice([-1.0, 1.0], 6) * step, -span, span)
    runs, at = [], np.zeros(6)
    for k in range(n):
        if k % HOP_RUN == 0:
            runs.append([])
            at = np.zeros(6)
        at = (b if k % 2 == 0 else np.zeros(6)) if pingpong else np.clip(at + rng.uniform(-1, 1, 6) * step, -span, span)
        runs[-1].append({**dict(zip(AXIS_NAMES, map(float, at), strict=True)), "move": HOP_MOVE, "dwell": HOP_DWELL})
    home = {**dict.fromkeys(AXIS_NAMES, 0.0), "move": HOP_MOVE, "dwell": 0.0}
    return tuple(
        ("waypoints", {"points": [*pts, home]}) for pts in runs
    )  # (a routine ends held where it is, and the next one must start at home)


def secs_of(script: str, params: dict) -> float:
    """A motion's length in s: a waypoints run's moves and dwells, else its `secs`."""
    return sum(r["move"] + r["dwell"] for r in params["points"]) if script == "waypoints" else float(params["secs"])


class Tap:
    """A thread reading the ESP's lines (each new one once, by seq) and the link time against this process's monotonic clock."""

    def __init__(self, c, d: Path):
        self.c, self.stop, self.err = c, threading.Event(), None
        self.imu, self.clock = (d / "imu.jsonl").open("a"), (d / "clock.jsonl").open("a")
        self.last, self.n = -1, 0
        self.t0 = (
            time.monotonic()
        )  # (reset at __enter__) a line read before it is the hub's backlog, not this record's (#420)
        self.th = threading.Thread(target=self._run, daemon=True)

    def read_once(self) -> None:
        got = self.c.ask({"type": "esp", "action": "lines", "n": 1024}, timeout=5.0)
        mono = time.monotonic()  # (after the reply: its ages are against the hub's now at the reply, a few ms before)
        for ln in (got or {}).get("lines", []):
            if (
                self.last < 0 or 0 < (ln["seq"] - self.last) % SEQ_MOD < SEQ_MOD // 2
            ):  # (a 16-bit count: newer is ahead by under half its range)
                self.last, at = ln["seq"], mono - ln["age"]
                if (
                    at < self.t0
                ):  # the hub's AUX backlog from before this record (#420: an earlier stream's samples under another
                    continue  # range, read at this record's scale, and its gaps in the record's clock): seen, not written
                self.imu.write(json.dumps({"seq": ln["seq"], "mono": round(at, 6), "text": ln["text"]}) + "\n")
                self.n += 1
        f = self.c.frame(fresh=True, timeout=2.0)
        self.clock.write(json.dumps({"mono": round(time.monotonic(), 6), "t": f.get("host", {}).get("t")}) + "\n")

    def _run(self) -> None:
        while not self.stop.is_set():
            t0 = time.monotonic()
            try:
                self.read_once()
            except Exception as e:  # noqa: BLE001 kept for the record's end; the campaign goes on (the lines are kept 16 s)
                self.err = f"{type(e).__name__}: {e}"
            self.stop.wait(max(0.0, POLL - (time.monotonic() - t0)))

    def __enter__(self) -> Tap:
        self.t0 = time.monotonic()
        self.th.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        self.th.join(5.0)
        self.imu.close()
        self.clock.close()


def esp(c, text: str) -> list[str]:
    """`text` to the ESP; the texts of its lines within 0.5 s (host/machine/espaux.py send)."""
    got = c.ask({"type": "esp", "action": "send", "text": text, "wait": 0.5}, timeout=5.0) or {}
    return [ln["text"] for ln in got.get("lines", [])]


def stream_hold(c, action: str) -> dict:
    """`esp hold|release`: this campaign's share of the IMU stream (the hub's one owner, host/served/recimu.py), taken at the
    campaign's start and given back at its end; the hub gives it back when this connection ends, so a crashed campaign cannot
    leave it on."""
    return c.ask({"type": "esp", "action": action}, timeout=10.0) or {}


def read_still(c, secs: float = HOLD_READ) -> dict:
    """A still without the camera: the encoders' reads (the frames' host.q, the read theta) over `secs`, their mean and spread."""
    q, end = [], time.monotonic() + secs
    while time.monotonic() < end:
        q.append(c.frame(fresh=True, timeout=2.0)["host"]["q"])
    a = np.array(q, float)
    return {
        "q": np.nanmean(a, axis=0).tolist(),
        "q_sd": np.nanstd(a, axis=0).tolist(),
        "frames": len(q),
        "source": "encoders",
    }


def holds(c, rows: list[dict], out: Path, log=print, camera: bool = True, speed: float | None = None) -> str:
    with out.open("a") as fh:
        for r in rows:
            try:
                recdrive.go(c, r["target"], speed)
            except Exception as e:  # noqa: BLE001 a pose the space does not certify is skipped; anything else ends the record
                if recdrive.space_refusal(e) and not r["home"]:
                    log(json.dumps({"k": r["k"], "skip": f"{type(e).__name__}: {e}"[:200]}))
                    continue
                return f"stopped: {type(e).__name__}: {e}"
            time.sleep(SETTLE)
            m0 = time.monotonic()
            st = recdrive.still(c) if camera else read_still(c)
            m1 = time.monotonic()
            if (pw := recdrive.power_block(c)).get("state") != "on":
                return f"stopped: power {json.dumps(pw)} at hold {r['k']}"
            fh.write(
                json.dumps({**r, "mono0": m0, "mono1": m1, **(st if isinstance(st, dict) else {"no_still": st})}) + "\n"
            )
            fh.flush()
            log(json.dumps({"k": r["k"], "corners": len(st.get("ids", [])) if isinstance(st, dict) else None}))
    return "done"


def camd(c, action: str, **kw) -> dict:
    """camd's `action` (record/stop/profile) through the hub (`camd record|stop|profile`, #1212:
    control under the lease this client holds, never a direct POST beside the hub) -> camd's answer;
    a refusal as {ok: False, msg}."""
    from typing import cast

    from host.base.refused import Refused  # lazy: --wide only

    try:
        return cast(dict, c.ask({"type": "camd", "action": action, **kw}))
    except Refused as e:
        return {"ok": False, "msg": str(e)}


AXIS_NAMES = ("x", "y", "z", "roll", "pitch", "yaw")


def routine_of(script: str, params: dict) -> tuple[str, dict]:
    """(generator, params) of a motion of this campaign: a chirp is the sweep's linear law with one component per axis that has an amplitude
    (host/routines/generators/sweep.py); wave and brown are generators of their own names."""
    if script != "chirp":
        return script, params
    rows = [
        {"axis": ax, "amp": float(a), "f0": params["f0"], "f1": params["f1"], "law": "linear", "phase": 0.0}
        for ax, a in zip(AXIS_NAMES, params["amp"], strict=True)
        if a > 0
    ]
    return "sweep", {"components": rows, "secs": params["secs"]}


def run_motion(c, tag: str, script: str, params: dict, log=print) -> tuple[dict, dict]:
    """(the params run, the recording): the motion saved as a routine, then asked again at amp SCALE_DOWN of it while the hub refuses it (nothing moved), at most SCALE_TRIES."""
    gen, gp = routine_of(script, params)
    routine = c.save_routine(tag, gen, gp)
    for k in range(SCALE_TRIES):
        amp = round(SCALE_DOWN**k, 4)
        try:
            c.record(tag, "routine", routine=routine, amp=amp)
        except Exception as e:  # (only the hub's refusal is asked again smaller)
            if type(e).__name__ != "Refused" or k == SCALE_TRIES - 1:
                raise
            log(json.dumps({"motion": tag, "refused": f"{e}"[:160], "next_scale": round(SCALE_DOWN ** (k + 1), 3)}))
            continue
        if not c.wait_for(lambda f: f.get("host", {}).get("script") is None, timeout=secs_of(script, params) * 3 + 30):
            raise TimeoutError(f"{script} {tag} did not end")
        return {**params, "routine": routine, "amp_run": amp}, c.wait_recorded(tag, timeout=120.0)
    raise AssertionError("unreachable")


def tag_of(name: str, i: int) -> str:
    """The hub recording of a campaign's motion `i`."""
    return f"imu-{name}-{i}"


def motions(c, name: str, out: Path, todo: tuple = MOTIONS, camera: bool = False, log=print) -> str:
    with out.open("a") as fh:
        for i, (script, params) in enumerate(todo):
            tag = tag_of(name, i)
            m0 = time.monotonic()
            cam = (
                camd(c, "record", name=tag[-40:], mode="plate", seconds=secs_of(script, params) * 3 + 30)
                if camera
                else None
            )
            try:
                ran, rec = run_motion(c, tag, script, params, log)
            except Exception as e:  # noqa: BLE001 a script the hub refuses is skipped (the machine stays on); anything else ends the campaign
                if type(e).__name__ == "Refused" and recdrive.state(c) == "on":
                    log(json.dumps({"motion": i, "skip": f"{e}"[:200]}))
                    continue
                return f"stopped: {script} {i}: {type(e).__name__}: {e}"
            finally:
                cam_end = camd(c, "stop") if camera else None
            row = {
                "i": i,
                "script": script,
                "params": ran,
                "asked": params,
                "tag": tag,
                "rec": rec,
                "mono0": m0,
                "mono1": time.monotonic(),
            }
            row |= {"tape": str(runbundle.tape_file(tag)), "camd": cam, "camd_end": cam_end}
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            log(json.dumps({"motion": i, "script": script, "ended": rec.get("ended")}))
            if recdrive.state(c) != "on":
                return f"stopped: power {json.dumps(recdrive.power_block(c))} after motion {i}"
    return "done"


def _speed(value: str) -> float:
    try:
        speed = float(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError("speed must be a number with 0 < speed <= 1") from err
    if not 0 < speed <= 1:
        raise argparse.ArgumentTypeError("speed must be a number with 0 < speed <= 1")
    return speed


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument(
        "step",
        choices=("record", "calibrate", "level"),
        help="calibrate: record CALIBRATE_RUNS hop runs, identify the mount, store it when it passes its gate; level: stills alone (the ball may stay on "
        "the plate), the base's level and the accelerometer's bias, stored when they pass their gate",
    )
    runname.add_arguments(ap)
    ap.add_argument("--hub", default="real")
    ap.add_argument(
        "--speed",
        type=_speed,
        default=recdrive.SPEED,
        help="positioning move speed as a share of the maximum (0 < speed <= 1; default 0.5); scripts keep their own timings",
    )
    ap.add_argument("--holds", type=int, default=24)
    ap.add_argument(
        "--hops",
        type=int,
        default=0,
        help="N hops of small fast waypoints runs (stills at rest between them), instead of holds and motions",
    )
    ap.add_argument(
        "--pingpong", action="store_true", help="with --hops: home and one other pose in turn (the gyro's round trips)"
    )
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--plan", action="store_true", help="the holds and motions only (moves nothing)")
    ap.add_argument(
        "--no-camera", action="store_true", help="holds read the encoders only (no board on the plate: no camera still)"
    )
    ap.add_argument(
        "--wide",
        action="store_true",
        help="the wide campaign: holds over WIDE_SPAN, wide_motions() each under a camd recording",
    )
    return ap.parse_args()


def _campaign(c, a: argparse.Namespace, rows: list[dict], todo: tuple, d: Path) -> str:
    """The stream held, Enable, the holds, the motions, home: how it ended. Raises what the hub raised (main stops the drives)."""
    with Tap(c, d) as tap:
        stream_hold(c, "hold")
        if recdrive.state(c) != "on":
            c.power("enable", timeout=20)
            time.sleep(1.0)
        log = lambda s: print(s, flush=True)
        ended = holds(c, rows, d / "holds.jsonl", log, camera=not a.no_camera, speed=a.speed)
        if ended == "done":
            recdrive.go(c, home_pose(), a.speed)
            ended = motions(c, a.name, d / "motions.jsonl", todo, camera=a.wide and not a.no_camera, log=log)
        if ended == "done":
            recdrive.go(c, home_pose(), a.speed)  # (ends holding at home: the hub parks it once left unused)
        time.sleep(2 * POLL)
    return ended + f"; tap: {tap.n} lines" + (f", its last error {tap.err}" if tap.err else "")


def _close(c, ended: str) -> str:
    """On every way out: this campaign's share of the stream given back (the last holder out turns it off), and a campaign that
    stopped has the drives stopped and held."""
    try:
        stream_hold(c, "release")
    except Exception as e:  # noqa: BLE001 written into the record's end
        ended += f"; stream hold not given back: {type(e).__name__}: {e}"
    if ended.startswith("stopped"):
        try:
            c.power("stop", timeout=10)
        except Exception as e:  # noqa: BLE001 a stop that fails is written into the record's end
            ended += f"; the stop not confirmed: {type(e).__name__}: {e}"
    return ended


def _plan_of(a: argparse.Namespace) -> tuple[list[dict], tuple]:
    """The step's holds and motions; sets what the step fixes (`calibrate` and `level` run without the camera)."""
    if a.step == "level":
        a.no_camera = True
        return level_rows(), ()
    if (
        a.step == "calibrate"
    ):  # (the hops design, the board off the camera: host/cal/imuid.py's identification needs the runs, not the holds)
        a.hops, a.no_camera = a.hops or CALIBRATE_RUNS * HOP_RUN, True
    if a.hops:
        return [], hop_motions(a.hops, a.seed, a.pingpong)
    return plan(a.holds, a.seed, WIDE_SPAN if a.wide else HOLD_SPAN), wide_motions() if a.wide else MOTIONS


def main() -> None:
    a = _args()
    rows, todo = _plan_of(a)
    if a.plan:
        json.dump({"holds": rows, "motions": todo}, sys.stdout, indent=1)
        return
    if not os.environ.get("SP2_STATE_DIR"):
        raise SystemExit("imurec: run with the hub's state, SP2_STATE_DIR=~/sp2-state (real): its store and tapes")
    from host.cal import geomstore as GS  # lazy: defers numba/cv2
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    a.name = runname.settle(
        a.name, a.step, paths.imu_dir, lambda n: [tag_of(n, i) for i in range(len(todo))], overwrite=a.overwrite
    )
    d = paths.imu_dir(a.name)
    c = Client(hub_url(a.hub), who="imurec")
    c.claim()
    d.mkdir(parents=True)
    ok = esp(c, "imu id")
    cfg = esp(c, IM.RANGE.command)
    header = {
        "store": store().read(),
        "holds": rows,
        "motions": todo,
        "wide": a.wide,
        **(
            {} if a.no_camera or a.hops else {"target": GS.target_json(GS.tracked())}
        ),  # (the board the stills see: the store may not name it, #501)
        "range": astuple(IM.RANGE),
        "rate": STREAM_HZ,
        "speed": a.speed,
        "id": ok,
        "cfg": cfg,
        "hub": a.hub,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (d / "header.json").write_text(json.dumps(header, indent=1))
    ended = "stopped: did not start"
    try:
        ended = _campaign(c, a, rows, todo, d)
    except BaseException as e:  # (anything raised: the drives stopped and held, a person decides)
        ended = f"stopped: {type(e).__name__}: {e}"
        raise
    finally:
        ended = _close(c, ended)
        (d / "link.json").write_text(json.dumps({"ended": ended}, indent=1))
        print(json.dumps({"ended": ended, "dir": str(d)}), flush=True)
    after = {"calibrate": store_identity, "level": store_level}.get(a.step)
    if after is not None and ended.startswith("done"):
        # closed before the analysis: it runs longer than the hub waits on a silent page, and the store goes over a connection of its own (#869)
        c.close()
        raise SystemExit(after(d, lambda: Client(hub_url(a.hub), who="imurec")))


def _adopt(connect, kind: str, d: Path) -> None:
    """The hub stores the record (host/calrun/caladopt.py: it holds the calibration), asked over a connection opened now; a refusal raises."""
    c = connect()
    try:
        c.claim()
        print(c.ask({"type": "calrun", "action": "adopt", "kind": kind, "name": d.name}, timeout=30.0), flush=True)
    finally:
        c.close()


def store_level(d: Path, connect) -> int:
    """The record's stills through `imuana.level`; stored when they pass their gate. 0 stored, 1 not (the reasons are printed)."""
    from . import imuana  # lazy: the analysis pulls numba

    doc = imuana.level(d)
    (d / "level.json").write_text(json.dumps(doc, indent=1))
    print(json.dumps(doc), flush=True)
    if doc["why"]:
        return 1
    _adopt(connect, "level", d)
    return 0


def store_identity(d: Path, connect) -> int:
    """The record's runs through the identification (host/analysis/imuana.py): its words, the run's identity record, and the calibration file's `imu` section when
    its gate passes. 0 stored, 1 not (the reasons are printed)."""
    from host.cal import imuid  # lazy: scipy

    from . import imuana  # lazy: the analysis pulls numba

    doc = imuana.identity(d)
    (d / "identity.json").write_text(json.dumps(doc, indent=1))
    print("\n".join(imuid.lines(doc)), flush=True)
    if not doc["gate"]["pass"]:
        return 1
    _adopt(connect, "imu", d)
    return 0


if __name__ == "__main__":
    main()
