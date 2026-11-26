"""Enable/stream/release runs on the six unloaded drives, for the silent F5 hang (docs/hardware/controller-g474.md §6).

    PYTHONPATH=. uv run python -m bench.hang_hunt cycles <log> <cycles>          # Enable, 2.5 s excitation, Release; counts follow faults
    PYTHONPATH=. uv run python -m bench.hang_hunt long   <log> <budget_s> [cap]  # one Enable per segment, stream until a fault or `cap` s
    PYTHONPATH=. uv run python -m bench.hang_hunt record <log> <seconds> [tries] # one recorded run + JSON of sent vs read per leg

A hang is the firmware's own `leg N: drive does not follow F5 ...` fault (core/fw_reads.c follow_check), not a threshold here.
The stream is ident.servo.excite (scale --scale, 2.5 s period) tapered back to the starting crank angles at the end of every
period, so unloaded cranks do not random-walk between periods. After a fault the run is saved, the drives released, the hunt goes on.
Output: <log>.jsonl (+ .raw.N link log), <log>_fault<N>.npz per fault, one line per cycle / segment, a SUMMARY line.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time

import numpy as np

from host import machsel
from host.host import Follow, Hold
from host.realsession import Session
from ident import servo
from ident.calibrate import HOME
from ident.log import Recorder

from .recover import default_port

PERIOD = 2.5  # s of one excitation
TAPER = 0.4  # s at the end of a period spent returning to the start


class Hunt:
    def __init__(self, log: str, scale: float, port: str | None):
        self.scale, self.log = scale, log
        self.s = Session.open(machsel.parse(f"real:{port or default_port()}"), 1.0, log_path=log + ".jsonl")
        time.sleep(8)
        self.h, self.rec = self.s.host, None
        self.rec = Recorder().attach(self.h, self.s.machine)
        if self.s.status().state in ("fault", "stopped", "on"):
            self.s.power("release", force=True)
            self.s.wait(("off",), 10)

    def enable(self) -> bool:
        self.s.power("enable")
        if not self.s.wait("on", 4):
            print("not on:", self.s.status().state, flush=True)
            return False
        time.sleep(0.15)
        return True

    def stream(self, secs: float) -> tuple[float, object | None]:
        """Follow the excitation (repeated) for up to `secs`; (time run, the STATUS that ended it early or None)."""
        h = self.h
        with self.s.runner.lock:
            q0 = h.q.copy()
            qh, _ = h.ik.reach(HOME, h.q)
        last = [HOME.copy()]

        def f(tau, q0=q0, qh=qh):
            tp = tau % PERIOD
            q, _ = h.ik.reach(servo.excite(tp, self.scale), qh)
            k = 1.0 if tp < PERIOD - TAPER else max(0.0, (PERIOD - tp) / TAPER)
            last[0] = h.ik.forward(q0 + k * (q - qh), last[0])
            return last[0]

        self.rec.tick.clear()
        t0 = time.time()
        with self.s.runner.lock:
            h.mode = Follow(f, secs)
        ended = None
        while time.time() - t0 < secs + 0.1:
            st = self.s.status()
            if st.state != "on":
                ended = st
                break
            time.sleep(0.04)
        return time.time() - t0, ended

    def release(self) -> None:
        with self.s.runner.lock:
            self.h.mode = Hold(self.h.setpoint)
        for _ in range(6):  # (refused for ~0.1 s while a leg's last read is old)
            try:
                self.s.power("release", force=True)
                break
            except ValueError:
                time.sleep(0.2)
        self.s.wait(("off", "fault"), 5)
        time.sleep(0.25)

    def close(self) -> None:
        self.s.close(stop=False)


def cmd_cycles(a) -> None:
    hunt, faults = Hunt(a.log, a.scale, a.port), 0
    for n in range(1, a.arg + 1):
        if not hunt.enable():
            break
        dur, ended = hunt.stream(PERIOD)
        if ended is not None:
            faults += 1
            hunt.rec.run(scale=a.scale).save(f"{a.log}_fault{n}.npz")
            print("FAULT", n, f"{dur:.2f} s", ended.fault, flush=True)
        else:
            print(n, "ok", flush=True)
        hunt.release()
    print("SUMMARY cycles", n, "faults", faults, flush=True)
    hunt.close()


def cmd_long(a) -> None:
    hunt, total, n, faults = Hunt(a.log, a.scale, a.port), 0.0, 0, 0
    cap = a.cap
    while total < a.arg:
        n += 1
        if not hunt.enable():
            break
        dur, ended = hunt.stream(cap)
        total += dur
        faults += ended is not None
        print("SEG", n, f"FAULT at {dur:.2f} s: {ended.fault[:110]}" if ended is not None else f"ran {dur:.1f} s, no fault", flush=True)
        if ended is not None:
            hunt.rec.run(scale=a.scale).save(f"{a.log}_fault{n}.npz")
        hunt.release()
    print("SUMMARY enables", n, "faults", faults, "running_s", round(total, 1), "faults_per_enable", round(faults / max(n, 1), 3),
          "faults_per_min", round(faults / max(total / 60, 1e-9), 2), flush=True)
    hunt.close()


def export_json(hunt: Hunt, run, t_start: float, path: str, meta: dict) -> None:
    sel = run.tick_t >= t_start
    legs = []
    for i in range(6):
        tr, q = run.reads(i)
        m = tr >= t_start
        legs.append({"leg": i, "sent_deg": np.degrees(run.sent[sel, i]).round(4).tolist(), "t_read": (tr[m] - t_start).tolist(),
                     "read_deg": np.degrees(q[m]).round(4).tolist(), "motor_axis_factor": 16})
    json.dump({"meta": meta, "t_sent": (run.tick_t[sel] - t_start).tolist(), "legs": legs}, open(path, "w"))


def cmd_record(a) -> None:
    hunt = Hunt(a.log, a.scale, a.port)
    git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    for attempt in range(1, a.tries + 1):
        if not hunt.enable():
            break
        t_start = hunt.s.runner.clock.now()
        dur, ended = hunt.stream(a.arg)
        hunt.release()  # first: building and exporting the run holds the GIL for seconds, and a host write that waits for it past WRITE_TIMEOUT is a lost link
        run = hunt.rec.run(scale=a.scale)
        tag = f"{a.log}_a{attempt}"
        run.save(tag + ".npz")
        meta = {"git_head": git, "scale": a.scale, "excitation_period_s": PERIOD, "duration_s": round(dur, 2), "attempt": attempt,
                "fault": ended.fault if ended is not None else None, "units": "degrees, s since the stream start"}
        export_json(hunt, run, t_start, tag + ".json", meta)
        print("ATTEMPT", attempt, f"{dur:.1f} s", meta["fault"] or "clean", flush=True)
        if ended is None:
            break
    hunt.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("cycles", "long", "record"))
    ap.add_argument("log")
    ap.add_argument("arg", type=float, help="cycles | running-seconds budget | seconds to record")
    ap.add_argument("extra", nargs="?", type=float, default=None, help="long: cap per Enable (180); record: tries (3)")
    ap.add_argument("--scale", type=float, default=0.6)
    ap.add_argument("--port", default=None)
    a = ap.parse_args()
    a.cap, a.tries = (a.extra or 180.0), int(a.extra or 3)
    if a.mode == "cycles":
        a.arg = int(a.arg)
    {"cycles": cmd_cycles, "long": cmd_long, "record": cmd_record}[a.mode](a)


if __name__ == "__main__":
    main()
