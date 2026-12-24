"""Balance trials on the served machine: does this checkout bring the ball back from where the REAL trials of 2026-12-24 lost it?

Every trial is a hub of its own (evals/agentbench/hub.py) driven through host.client as a person drives it: host, daemon and emulated board, the code
a deploy runs. The offline runners (evals/scenarios.py, evals/balltests.py) have no daemon in them, so what the daemon does to the law's
commands cannot be judged there.

    uv run python -m evals.servedbalance [--cases a,b] [--seeds 4] [-j N] [--truth SPEC] [--ctl k=v,…] [--scale 0.5] [--shard i/k] [-o DIR]

A case is where a REAL trial's ball lay when Balance started; a seed moves it by about a millimetre and draws the ball anew. A row a trial, then one a case:
  ok      the trial ran its time and the ball ended it at rest inside the score's tolerance
  settle  s from the start to when the ball was inside it for good (host/base/tracking.py ball_score)
  rms max mm from the target, from the first time the ball was inside the tolerance (the whole trial when it never was)
  tilt    deg, the steepest the plate was told to lean
  sway    deg the plate leans about its mean over the last SWAY_S s before the ball is put down (95th percentile), and hz how often: a held
          ball's plate stands still
  exits   the daemon's tube excursions; over: the targets its chain had no room for
  late    % of the host's ticks that ran late; marked `late` past the emulator's ceiling (host/safety/ladder.py loop_health): the computer was
          loaded, and the row says that, not what the code does. It is run again, up to TRIES times, as one that could not be run is,
          and is in no case's line
Exit code 1: no run of some trial could be judged.
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bench.ballrun import ended_at
from core import paths
from evals.agentbench.hub import Hub
from host.base.rigdata import PARK_POSE
from host.base.tracking import ball_score
from host.contract.verbtable import BALANCE_TRIAL_S
from host.safety.ladder import loop_health
from host.served.runbundle import tape_file
from host.tapes import tape
from host.tapes.runlog import RunLog
from hw.ball import BENCH
from hw.ballsample import of_run, resolve
from kin.tilt import lean
from space import shard
from space.cores import count

START_SD = 1.0  # mm: what a seed moves the start by, per axis
TRIES = 3  # runs of a seed until one is not late
SWAY_S, SWAY_DT = 8.0, 0.01  # s: how much of a trial's end its sway is read from, and the step it is read at
TRIAL_WAIT_S = (
    600.0  # wall s a trial's command may take (its way down certified, 20 s at half speed, the recording written)
)


@dataclass(frozen=True)
class Start:
    xy: tuple[float, float]  # mm, plate frame
    tape: str  # the REAL run whose first sighting this is


CASES = {
    "a": Start((-12.7, -3.1), "bal-tennis-1224a"),
    "b": Start((12.0, -124.0), "bal-tennis-1224b"),
    "c": Start((-59.6, -109.1), "bal-tennis-1224c"),
    "d": Start((-32.0, 44.4), "bal-tennis-1224d"),
    "e": Start((0.5, 0.7), "bal-tennis-1224e"),
}


@dataclass(frozen=True)
class Job:
    case: str
    seed: int
    truth: str
    ctl: str | None
    scale: float
    secs: float
    out: Path | None

    @property
    def name(self) -> str:
        return f"served-{self.case}{self.seed}"

    @property
    def xy(self) -> tuple[float, float]:
        dx, dy = np.random.default_rng([self.seed, ord(self.case)]).normal(0.0, START_SD, 2)
        x, y = CASES[self.case].xy
        return round(x + dx, 2), round(y + dy, 2)


def build_daemon() -> None:
    """The daemon of this checkout's rtcore/, taken from the cache or built: no hub starts without it, and one of another commit is not the code
    under judgement (the script refuses an uncommitted rtcore/ for that reason)."""
    script = paths.ROOT / "deploy" / "build-rtcore.sh"
    if rc := subprocess.run(["sh", str(script)], cwd=paths.ROOT, stdout=sys.stderr).returncode:
        sys.exit(rc)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def told(hub: Hub, *args: str, timeout: float = 300.0) -> dict[str, Any]:
    """A setup command that must take effect."""
    got = hub.cli(*args, timeout=timeout)
    if not got.get("ok"):
        raise RuntimeError(f"{' '.join(args)}: {got.get('error')}")
    return got


def trial(job: Job) -> dict[str, Any]:
    """One trial on a hub of its own, from the pose a REAL trial starts at (parked), as its row; `error`: it could not be run."""
    row: dict[str, Any] = {"case": job.case, "seed": job.seed, "start": job.xy}
    try:
        with Hub(free_port(), job.scale, ("--truth-ball", job.truth)) as hub:
            told(hub, "power", "enable")
            told(hub, "move", "--target", ",".join(f"{v:g}" for v in PARK_POSE))
            told(hub, "sim", "place", f"xy={job.xy[0]:g},{job.xy[1]:g}")
            ctl = ("--ctl", job.ctl) if job.ctl else ()
            said = hub.cli(
                "mode", "balance", "--secs", f"{job.secs:g}", "--record", job.name, *ctl, timeout=TRIAL_WAIT_S
            )
            file = tape_file(job.name, hub.state_dir / "tapes")
            if not file.is_file():
                raise RuntimeError(f"no recording: {said.get('error')}")
            if job.out is not None:
                for f in file.parent.glob(f"{job.name}.*"):
                    shutil.copy(f, job.out / f.name)
            return row | read(file, job.secs)
    except (RuntimeError, TimeoutError, OSError) as e:
        return row | {"error": str(e)[:400]}


def judged(row: dict[str, Any]) -> bool:
    """The trial ran, and in time. (A hub may fail to answer in time only because this computer compiles its kernels for the first time.)"""
    return "error" not in row and not row["late"]


def attempts(job: Job) -> list[dict[str, Any]]:
    """The seed's runs, those that say nothing of the code first: the last is the one that counts, unless it is another of them."""
    rows: list[dict[str, Any]] = []
    while len(rows) < TRIES and (not rows or not judged(rows[-1])):
        rows.append(trial(job))
    return rows


def sway(t: np.ndarray, tilt: np.ndarray, end: float) -> dict[str, float]:
    """The plate's lean about its mean over the SWAY_S before `end` (s), from the roll and pitch it was told (deg) at the ticks `t` (s)."""
    at = np.arange(end - SWAY_S, end, SWAY_DT)
    x = np.column_stack([np.interp(at, t, c) for c in tilt.T])
    x -= x.mean(axis=0)
    n = 8 * len(at)  # padded: the peak read finer than 1/SWAY_S
    power = (np.abs(np.fft.rfft(x * np.hanning(len(at))[:, None], n, axis=0)) ** 2).sum(axis=1)
    return {
        "sway_deg": round(float(np.percentile(np.hypot(*x.T), 95)), 2),
        "sway_hz": round(float(np.fft.rfftfreq(n, SWAY_DT)[np.argmax(power)]), 2),
    }


def read(file: Path, secs: float) -> dict[str, Any]:
    """A trial's numbers from its recording."""
    run, doc = RunLog.read_tape(file)
    ball = tape.run_meta(doc.header)["ball"]
    whole = ball["score"]
    first = whole.get("reach_s") or 0.0
    near = ball_score(ball["off"], ball["secs"], whole["tol"]["mm"], start=first) if whole.get("samples") else {}
    ended, end = doc.end or {}, ended_at(doc.events)
    events = [e for e in doc.events if e.get("type") == "log"]
    loop = loop_health(ended.get("loop"), "emu").get("loop") or {}
    return {
        "ended": ended.get("ended"),
        "ok": ended.get("ended") == "done" and whole.get("settle_s") is not None and ball["secs"] >= 0.9 * secs,
        "settle_s": whole.get("settle_s"),
        "rms_mm": near.get("ball_mm", {}).get("rms"),
        "max_mm": near.get("ball_mm", {}).get("max"),
        "tilt_deg": round(max(lean(p) for p in run.setpoint[::8]), 1),
        **sway(np.asarray(run.tick_t), np.asarray(run.setpoint)[:, 3:5], float(run.tick_t[-1]) if end is None else end),
        "exits": sum(e["what"] == "rt_tube_exit" for e in events),
        "over": max((e["fields"]["total"] for e in events if e["what"] == "rt_tube_overflow"), default=0),
        "late_pct": round(100 * loop["overruns"] / loop["ticks"], 3) if loop else None,
        "late": not loop.get("valid", False),
    }


COLUMNS = ("settle_s", "rms_mm", "max_mm", "tilt_deg", "sway_deg", "sway_hz", "exits", "over", "late_pct")


def _cells(r: dict[str, Any]) -> str:
    return "".join(f"{'-' if r.get(k) is None else format(r[k], '.4g'):>10}" for k in COLUMNS)


def line(r: dict[str, Any]) -> str:
    head = f"{r['case']}{r['seed']:<5}"
    if "error" in r:
        return f"{head} not run: {r['error']}"
    return f"{head}{'ok' if r['ok'] else 'FAIL':>6}{_cells(r)}  {r['ended']}{'  late' if r['late'] else ''}"


def pooled(case: str, rows: list[dict[str, Any]]) -> str:
    """A case's line: how many ended well of those that ran in time, and each column's median over them."""
    ran = [r for r in rows if r["case"] == case and judged(r)]
    med = {k: float(np.median(v)) for k in COLUMNS if (v := [r[k] for r in ran if r[k] is not None])}
    late = sum(bool(r.get("late")) for r in rows if r["case"] == case)
    return f"{case} med {sum(r['ok'] for r in ran):>3}/{len(ran)}{_cells(med)}{f'  ({late} late runs left out)' if late else ''}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="evals.servedbalance", description="Balance on the served machine from REAL starts."
    )
    ap.add_argument("--cases", default=",".join(CASES), help=f"of {','.join(CASES)}")
    ap.add_argument("--seeds", type=count, default=4, help="trials a case")
    ap.add_argument(
        "--truth",
        default=BENCH,
        help="the emulator's ball (hw/ballsample.py spec, of_run: a draw a seed); default: the bench ball",
    )
    ap.add_argument("--ctl", default=None, help="the trial's law, as `mode balance --ctl`")
    ap.add_argument("--secs", type=float, default=BALANCE_TRIAL_S)
    ap.add_argument("--scale", type=float, default=0.5, help="link s per wall s (REAL is 1: it needs a quiet computer)")
    ap.add_argument("-j", "--jobs", type=count, default=1, help="hubs at once (each takes 2 to 3 cores)")
    ap.add_argument("-o", "--out", type=Path, help="keep the tapes and rows.json here")
    shard.add(ap)
    a = ap.parse_args(argv)
    cases = a.cases.split(",")
    if unknown := set(cases) - set(CASES):
        ap.error(f"--cases {','.join(sorted(unknown))}: of {','.join(CASES)}")
    try:
        resolve(of_run(a.truth, 0))
    except ValueError as e:
        ap.error(str(e))
    if a.out is not None:
        a.out.mkdir(parents=True, exist_ok=True)
    jobs = [Job(c, s, of_run(a.truth, s), a.ctl, a.scale, a.secs, a.out) for s in range(a.seeds) for c in cases]
    build_daemon()
    print(f"{'':6}{'':>6}" + "".join(f"{k:>10}" for k in COLUMNS), flush=True)
    rows = []
    unjudged = 0
    with ThreadPoolExecutor(a.jobs) as pool:
        for runs in pool.map(attempts, shard.take(jobs, a.shard)):
            rows += runs
            unjudged += not judged(runs[-1])
            print(*map(line, runs), sep="\n", flush=True)
    print(*(pooled(c, rows) for c in cases), sep="\n", flush=True)
    if a.out is not None:
        (a.out / shard.name("rows", a.shard)).write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps({"truth": a.truth, "ctl": a.ctl, "rows": rows}))
    return int(unjudged > 0)


if __name__ == "__main__":
    sys.exit(main())
