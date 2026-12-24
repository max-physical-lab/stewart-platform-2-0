"""Review harness (not for main): where a trial's end leaves the plate. ending.py OUT.jsonl N [STALL_MS]: N trials as in tests/test_real_modes_emu.py
(an estimate that says the ball rests 60 mm off), the hold's setpoint against the base read 1 s after the hold; STALL_MS: the host's tick is held up
that long just before the law says it is level."""

import json
import os
import pathlib
import sys
import tempfile
import time

os.environ.setdefault("SP2_NO_JOBDESK", "cloud session: no jobdesk")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from control.balancer import Balancer  # noqa: E402
from control.estimator import BallKF  # noqa: E402
from host.session import modes  # noqa: E402
from host.session.modes import Balance  # noqa: E402

modes.END_S = 0.3
ARM = {"ms": 0.0, "done": True, "v": 0.0}


def off_ball() -> None:
    est = BallKF(0.4)
    est.predict(0.1, np.zeros(2))
    est.correct(0.0, np.array([60.0, 0.0]))
    off = est.state()
    BallKF.state = lambda self: off  # type: ignore[method-assign]


rests0 = Balancer.rests


def rests(self, est):
    got = rests0(self, est)
    if not ARM["done"] and ARM["ms"] > 0 and np.linalg.norm(self.a - self._rest(est)) <= 9806.65 / (1 + self.k) * np.radians(0.05):  # 0.05 deg from rest: once
        ARM["done"] = True
        t0, w0 = ARM["now"](), time.monotonic()  # (link time: the emulator runs slower than the wall)
        while ARM["now"]() - t0 < ARM["ms"] * 1e-3 and time.monotonic() - w0 < 5.0:
            time.sleep(0.0005)
        ARM["held"] = (ARM["now"]() - t0) * 1e3
    return got


Balancer.rests = rests  # type: ignore[method-assign]


def main() -> None:
    out, n = pathlib.Path(sys.argv[1]), int(sys.argv[2])
    stall = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
    os.environ["SP2_STATE_DIR"] = tempfile.mkdtemp(prefix="ending-state-")
    from host import client as hc
    from tests import built
    from tests.realws import emu_server, run
    from tests.test_real_client import client_url, off_loop

    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from life import Bench, wait  # noqa: PLC0415

    built.ball_lag_path()
    off_ball()

    def drive(live, url) -> None:
        def connect():
            cl = hc.Client(url)
            cl.claim(30.0)
            return cl

        live.stage_max = "S2"
        b = Bench(live, connect)
        assert wait(lambda: live.session.report()["camera"]["state"] == "live", 60)
        with out.open("a") as f:
            for k in range(n):
                b.ready()
                b.taps.clear()
                log0 = {x: len(b.s.machine.log.events(x)) for x in ("watchdog_hold", "rt_stream_expired", "put_down")}
                mode = b.start(secs=1.0)
                b.at_base(mode)
                ARM.update(ms=stall, done=stall <= 0, now=b.s.clock.now, held=0.0)
                over = b.balance_over(60)
                t_hold = b.now()
                e0 = np.abs(np.asarray(b.s.host.setpoint, float) - np.asarray(mode.base, float))
                b.rest_link(1.0)
                e = np.abs(np.asarray(b.s.host.setpoint, float) - np.asarray(mode.base, float))
                ages = [x[4] for x in list(b.taps.tape) if x[4] is not None and x[0] > t_hold - 0.5]
                gaps = np.diff([t for t, _ in b.taps.sent if t > t_hold - 0.5])
                row = {
                    "k": k, "over": over, "held_ms": round(ARM["held"], 1), "off": round(float(e.max()), 4), "axis": int(e.argmax()), "off_at_hold": round(float(e0.max()), 4), "tilt_off": round(float(e[3:].max()), 4),
                    "base": [round(float(x), 2) for x in mode.base],
                    "omega": round(mode.policy.omega, 2), "levelled": mode.levelled, "level_a": round(float(np.linalg.norm(mode.policy.a - mode.policy._rest({"ok": False, "bias": mode.lean}))), 3),
                    "age_max_ms": round(max(ages), 1) if ages else None, "sent_gap_ms": round(float(gaps.max() * 1e3), 1) if len(gaps) else None,
                    "log": {x: len(b.s.machine.log.events(x)) - v for x, v in log0.items()},
                    "why": [x["why"] for x in b.s.machine.log.events("watchdog_hold")][log0["watchdog_hold"]:],
                    "said": [m.get("ended") for _, m in list(b.taps.said) if m.get("type") == "trial"], "state": b.s.status().state, "mode": type(b.s.host.mode).__name__,
                }  # fmt: skip
                f.write(json.dumps(row) + "\n")
                f.flush()
        b.cl.close()

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _hub, live):
            await off_loop(drive, live, client_url(c))

    run(go(), 1000)


if __name__ == "__main__":
    main()
