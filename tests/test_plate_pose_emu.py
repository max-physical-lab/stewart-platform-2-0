"""#1936 through the real hub, daemon and camera on the emulator: the plate's pose a Balance reads a frame on, against the setpoint the tape holds for that time."""

from __future__ import annotations

import numpy as np
import pytest

from host.session.host import LAG, Host

from tests import built
from tests.realws import run, until
from tests.test_balance_ending_emu import balancing
from tests.test_real_client import off_loop
from tests.test_stop_rests import setpoints

TICK = 1 / 800


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


def test_a_balance_reads_each_frame_on_the_setpoint_the_tape_holds_for_its_time(monkeypatch):
    asked: list[tuple[float, tuple[np.ndarray, float] | None]] = []
    pose_at = Host.pose_at

    def heard(self: Host, t: float) -> tuple[np.ndarray, float] | None:
        asked.append((t, pose_at(self, t)))
        return asked[-1][1]

    async def go():
        async with balancing(30.0) as (live, a, _b, _mode):
            with setpoints(live.session.runner) as tape:
                await until(lambda: tape.past(live.session.clock.now() - 0.05) and len(tape.t) > 200, 60)
                asked.clear()
                monkeypatch.setattr(Host, "pose_at", heard)
                for x in (60.0, -60.0):
                    await off_loop(a.command, {"type": "target", "x": x, "y": 0.0})
                    n = len(asked)
                    await until(lambda n=n: len(asked) > n + 120, 120)
                monkeypatch.setattr(Host, "pose_at", pose_at)
                await until(lambda: tape.past(asked[-1][0]), 60)
            return tape.arrays(), live.session.host

    (t, pose, _q), host = run(go(), 500)
    at = np.array([s for s, x in asked if x is not None])
    got = np.array([x[0] for _, x in asked if x is not None])[:, 3:5]
    before = pose[np.searchsorted(t, at - LAG, "right") - 1, 3:5]
    turned = np.hypot(*(pose[:, 3:5] - pose[0, 3:5]).T).max()
    off = np.hypot(*(got - before).T)
    print(
        f"{len(at)} frames, plate {turned:.1f} deg; off p50 {np.median(off):.4f} p95 {np.percentile(off, 95):.4f} max {off.max():.4f} deg"
    )
    assert turned > 2.0 and len(at) > 200
    assert (
        np.percentile(off, 95) < 1e-6
    )  # (the tape's own row; a loaded computer can stall the tape: there the telemetry's line)
    assert off.max() < 0.2
    assert host.unposed <= 0.02 * len(asked)
