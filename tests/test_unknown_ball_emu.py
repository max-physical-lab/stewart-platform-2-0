"""An unknown ball reaches the emulated hub's physics (hw/ballsample.py spec, `--truth-ball`, `sim kind`): two extreme balls on the booted
emulator differ in what they are and in how they behave, and the host keeps believing its own ball."""

import os
import threading
import time

import pytest

from host.emu import emureset
from host.emu.camwire import TRUTH
from host.emu.process import launch
from host.rules.opening import Opening
from host.session import machsel
from types import SimpleNamespace
from tests.livestub import live_stub

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # plant s per wall s: slow, as the flick is sent in wall time
SLICK = "tennis:radius=0.02,roll=1e-5,roll_s=1e-5"  # a small ball that nothing holds
STICKY = "tennis:roll=6e-3,roll_s=6e-3"  # a tennis ball that a flick moves a hand's width only


def _coast_mm(spec: str) -> tuple[float, float]:
    """(the world's radius in mm, mm the ball travels in the 0.35 plant s after a flick (the slick ball leaves the plate a little later: it ends in the world's `gone`)) on a booted emulator with this ball."""
    r, w = os.pipe()
    emu = launch(ball=spec, booted=True, seed=3, timescale=SCALE, camera_fd=w, camera_truth=True)
    os.close(w)
    rows, stop = [], threading.Event()

    def drain():
        buf = b""
        while not stop.is_set() and (b := os.read(r, 4096)):
            buf += b
            n = len(buf) // TRUTH.size
            rows.extend(TRUTH.unpack(buf[i * TRUTH.size : (i + 1) * TRUTH.size]) for i in range(n))
            buf = buf[n * TRUTH.size :]

    threading.Thread(target=drain, daemon=True).start()
    try:

        def after(t, timeout=90.0):
            end = time.monotonic() + timeout
            while not rows or rows[-1][0] < t:
                assert time.monotonic() < end, f"no camera row at plant {t:.3f} s"
                time.sleep(0.01)
            return next(x for x in rows if x[0] >= t)

        emu.ball("drop", xy=[0, 0], height=0, v=[0, 0])  # (set down at rest)
        t0 = after(0.0)[0] + 0.5
        at = after(t0)[5:7]
        assert emu.ball("flick") is None
        end = after(after(t0)[0] + 0.35)[5:7]
        assert emu.world is not None
        return float(emu.world["radius"]), float(((end[0] - at[0]) ** 2 + (end[1] - at[1]) ** 2) ** 0.5)
    finally:
        stop.set()
        emu.close()
        os.close(r)


def test_two_extreme_balls_are_two_different_balls_on_the_hub():
    r_slick, d_slick = _coast_mm(SLICK)
    r_sticky, d_sticky = _coast_mm(STICKY)
    assert r_slick == pytest.approx(20.0) and r_sticky == pytest.approx(33.5)
    assert d_slick > 70 and d_sticky < 50 and d_slick > 1.5 * d_sticky, (
        d_slick,
        d_sticky,
    )  # (rolling resistance 1e-5 against 3e-3: the flick coasts on, or stops)


def test_the_truth_flag_changes_the_physics_and_leaves_the_hosts_belief():
    port, _, _, o = machsel.server_cli(["0", "--machine", "emu", "--ball", "golf", "--truth-ball", "rand:5"])
    assert (o.ball, o.truth) == ("golf", "rand:5") and port == 0
    with pytest.raises(SystemExit):
        machsel.server_cli(["0", "--machine", "emu", "--truth-ball", "bowling"])
    with pytest.raises(SystemExit):
        machsel.server_cli(["0", "--machine", "real:/dev/null", "--truth-ball", "rand:5"])


def test_sim_kind_takes_a_name_as_the_hosts_ball_and_any_other_spec_as_only_the_physics():
    live = live_stub(
        opening=Opening(0.25, None, "golf", False, "emu"),
        throw=None,
        session=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), clock=SimpleNamespace(k=0.5), machine=None),
        demote=lambda *a, **k: None,
    )
    emureset.reopen(live, 1, {"type": "sim", "action": "kind", "kind": "rand:9"})
    assert (live.opening.ball, live.opening.truth) == ("golf", "rand:9")
    emureset.reopen(live, 1, {"type": "sim", "action": "kind", "kind": "pingpong"})
    assert (live.opening.ball, live.opening.truth) == ("pingpong", None)
