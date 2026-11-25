"""Bring the G474 and its six unloaded drives to a known state for a bench run.

    PYTHONPATH=. uv run python -m bench.recover [--port P] [--deg 8]

`flash` (after a reflash STATUS says qok 0, or the drives came up enabled): Release (asked twice: the second confirms),
POWER reboot each leg (its crank angle is taken from the landing), then `reposition`: the runner stopped, the host's own 800 Hz
send loop walks the six cranks to --deg at 5 deg/s (the host's FK needs a pose; nothing here uses it).
A leg whose crank angle is already known (qok 1) refuses a reboot: that is not an error, the leg is kept.
"""
from __future__ import annotations

import argparse
import glob
import time

import numpy as np

from host import machsel
from host.realsession import Session

RATE = np.radians(5.0)  # rad/s


def default_port() -> str:
    ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    if not ports:
        raise SystemExit("no /dev/cu.usbmodem*: the G474 is not on USB (in DFU? then flash it)")
    return ports[0]


def open_session(port: str, log: str) -> Session:
    s = Session.open(machsel.parse(f"real:{port}"), 1.0, log_path=log)
    time.sleep(8)  # the first STATUS and the clock fit
    return s


def release_and_reboot(s: Session) -> None:
    m = s.machine
    for _ in range(2):
        try:
            m.power("release", None)
            break
        except ValueError as e:
            print("release:", str(e)[:90], flush=True)
            time.sleep(0.5)
    time.sleep(1.0)
    for leg in range(6):
        try:
            m.power("reboot", leg)
            time.sleep(0.8)
        except ValueError as e:
            print("reboot", leg, str(e)[:100], flush=True)
    time.sleep(2.0)
    print("qok", getattr(m, "qok", None), s.status().state, np.degrees(s.status().q).round(1), flush=True)


def reposition(s: Session, deg: float) -> None:
    s.runner.stop()  # the host's own loop would command the FK pose of cranks that are not where it thinks
    m = s.machine
    m.power("enable")
    t0 = time.time()
    while s.status().state != "on" and time.time() - t0 < 5:
        time.sleep(0.01)
    q0 = np.array(s.status().q, float)
    tgt = np.radians(deg)
    span = float(np.abs(tgt - q0).max() / RATE) + 0.5
    total = span + 4.5  # (then it holds at the target a few seconds)
    t_start = s.clock.now()
    while (tau := s.clock.now() - t_start) <= total:
        m.send(q0 + (tgt - q0) * min(tau / span, 1.0), s.clock.now())
        s.clock.sleep(1 / 800)
    time.sleep(0.3)
    m.power("release")
    time.sleep(1.0)
    print("final", s.status().state, np.degrees(s.status().q).round(1), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None)
    ap.add_argument("--deg", type=float, default=8.0, help="crank angle to bring the six legs to")
    ap.add_argument("--log", default="/tmp/recover.jsonl")
    a = ap.parse_args()
    s = open_session(a.port or default_port(), a.log)
    try:
        release_and_reboot(s)
        reposition(s, a.deg)
    finally:
        s.close(stop=False)


if __name__ == "__main__":
    main()
