"""host/session/holdtap.py: a level hold's per-tick record (ident/step_level.py's file) from the host's tick, and calrecord's level recorder
asks the balance trial with its record name and length. Pure: a fake host, no simulator."""

import hashlib
import tracemalloc
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calrecord
from host.session import holdtap
from host.session.modes import Balance
from core import paths
from host.cal.levelhold import BALL, START, WINDOW
from tests.livestub import runner_stub, session_stub


def balance_with(est_x):
    """A Balance whose estimate is `est_x` (holdtap reads the estimate only from a Balance, the only mode that has one)."""
    b = Balance.__new__(Balance)  # (no camera or filter: only the estimate is read here)
    b.est = SimpleNamespace(x=est_x)  # pyright: ignore[reportAttributeAccessIssue] (a stand-in: holdtap reads only its .x)
    return b


class Host:
    def __init__(self, est_x=None):
        self.setpoint = np.zeros(6)
        self.mode = balance_with(est_x)
        self.n = 0

    def tick(self, t, status):
        self.n += 1
        self.setpoint = np.full(6, float(t))
        return np.zeros(6)


def _unused(*_a):
    raise AssertionError("the served hub is not used by this recording")


def test_the_hold_file_has_what_ident_reads_and_counts_from_the_release(tmp_path):
    h = Host(est_x=np.array([[1.0, 2.0, 0.0], [3.0, 4.0, 0.0]]))  # (2 axes, pos vel bias)
    tap = holdtap.HoldTap().attach(h)
    for t in (10.0, 10.005, 10.01):
        h.tick(t, None)
    tap.detach()
    out = tap.save(tmp_path / "runs" / "hold_level_0.npz", t0=10.0, trim=None)
    d = np.load(out)
    assert np.allclose(d["t"], [0.0, 0.005, 0.01]) and d["cmd"].shape == (3, 6)
    assert np.allclose(d["est_pos"], [1.0, 3.0]) and np.allclose(d["est_vel"], [2.0, 4.0])
    assert np.allclose(d["trim"], 0.0)


def test_no_estimate_yet_is_nan_not_a_guess(tmp_path):
    h = Host(est_x=None)
    tap = holdtap.HoldTap().attach(h)
    h.tick(1.0, None)
    tap.detach()
    d = np.load(tap.save(tmp_path / "h.npz", t0=1.0, trim=np.ones(6)))
    assert np.isnan(d["est_pos"]).all() and np.allclose(d["trim"], 1.0)


def test_nothing_recorded_is_refused(tmp_path):
    tap = holdtap.HoldTap().attach(Host(est_x=np.zeros((2, 3))))
    tap.detach()
    with pytest.raises(ValueError, match="no tick"):
        tap.save(tmp_path / "h.npz", t0=0.0, trim=None)


def test_the_level_recorder_asks_a_balance_trial_of_the_recipes_length(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    asked = {}

    def start(live, page, msg):
        asked.update(msg)

    hub = calrecord.Hub(script=_unused, mode=start, tape_path=_unused, collect=_unused)
    live = SimpleNamespace(session=session_stub(runner=runner_stub(sensor=object())), opening=SimpleNamespace(ball=BALL))
    out = calrecord.start(live, "page-1", {"step": "level"}, hub)
    assert asked == {"mode": "balance", "secs": START + WINDOW + 0.2, "record": "hold_level_0"}
    assert isinstance(out, dict) and out["record"] == "hold_level_0"
    calrecord.start(live, "page-1", {"step": "level-final"}, hub)
    assert asked["record"] == "hold_final_0"
    asked.clear()
    live.opening.ball = "tennis"  # rests on a 2° tilt: the hold would be accepted and store it in the zeros
    with pytest.raises(ValueError, match="needs a golf ball"):
        calrecord.start(live, "page-1", {"step": "level"}, hub)
    assert not asked


def test_a_plan_base_other_than_home_is_refused_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    with pytest.raises(ValueError, match="only home"):
        calrecord.start(SimpleNamespace(session=session_stub(runner=runner_stub(sensor=object()))), "p", {"step": "level", "k": 3})


def test_the_release_is_proposed_at_the_first_settled_tick_and_the_file_counts_from_it(tmp_path):
    h = Host(est_x=None)
    tap = holdtap.HoldTap().attach(h)
    speeds = [40.0, 30.0, 10.0, 5.0]  # mm/s: the ball still fast, then settling below 20 mm/s at the third tick
    for k, vx in enumerate(speeds):
        h.mode = balance_with(np.array([[1.0 + k, vx, 0.0], [0.0, 0.0, 0.0]]))
        h.tick(1.0 + 0.005 * k, None)
    tap.detach()
    t_rel = tap.release_time()
    assert t_rel is not None and t_rel == pytest.approx(1.01)
    d = np.load(tap.save(tmp_path / "h.npz", t0=t_rel, trim=None))
    assert d["t"][0] == pytest.approx(-0.01) and len(d["t"]) == 4


def test_no_settled_tick_means_no_release_proposal():
    h = Host(est_x=np.array([[0.0, 500.0, 0.0], [0.0, 0.0, 0.0]]))  # 500 mm/s: never settled
    tap = holdtap.HoldTap().attach(h)
    h.tick(2.0, None)
    tap.detach()
    assert tap.release_time() is None


TAP_BYTES_PER_TICK = 150  # a tick costs the tap ~91 B as columns (#503, tracemalloc); the tuple per tick it replaced cost ~519 B
N_HOLD = 1760  # the ticks of a level hold: 2.2 s at 800 Hz (calrecord's secs; host/base/rate.py HOST_HZ)


def test_a_hold_tick_costs_the_tap_bytes_not_objects():
    h = Host(est_x=np.zeros((2, 3)))
    tap = holdtap.HoldTap().attach(h)
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for i in range(N_HOLD):
            h.tick(i * 1.25e-3, None)
        per = (tracemalloc.get_traced_memory()[0] - before) / N_HOLD
    finally:
        tracemalloc.stop()
    tap.detach()
    assert per <= TAP_BYTES_PER_TICK, f"the hold tap keeps {per:.0f} B a tick (budget {TAP_BYTES_PER_TICK})"


# The file of a fixed run, pinned to the bytes the list-of-tuples tap wrote before #503: sha256 of each member's .npy bytes (dtype, shape,
# values, order). The run uses only IEEE basic arithmetic (no libm function), so the bytes do not depend on the platform.
GOLDEN_MEMBERS = {
    "t.npy": "789a5db58337e31c5aae88f6e6459a14a16491d22b2c4f2db18c28f63eb44de7",
    "cmd.npy": "5443b5445815baf6f00eba351c1af6cb202838100ddacccb4323426f9110272b",
    "est_pos.npy": "e5afb897e833662b1a77a1fee8527d8e9cb4e5f9ba8629910319f041de69ea51",
    "est_vel.npy": "6f3acefbe775955f88a1f48dd2cb00d46043978025627dd24f464870aa289370",
    "trim.npy": "774e3679cf192fdfb4b58adb88d7748afbfc58f6b8cc02c36ad47ecb667fbcad",
}


class _Stream:
    """A host whose k-th tick carries the setpoint and the estimate of the fixed run: 60 ticks, no estimate at k = 0, 1, 30; fast (not
    settled) before k = 40, settled after it (the release is the tick at k = 40)."""

    def __init__(self):
        self.k = 0
        self.setpoint = np.zeros(6)
        self.mode = None

    def tick(self, t, status):
        k = self.k
        self.k += 1
        self.setpoint = np.array([(k + j) * 0.25 for j in range(6)])
        if k in (0, 1, 30):
            est = None
        else:
            pos = np.array([(k - 30 + i) * 0.5 for i in range(2)])
            vel = np.array([(50.0 if k < 40 else 0.5) * (i + 1) for i in range(2)])
            est = np.stack([pos, vel, np.zeros(2)], axis=1)  # (2 axes, pos vel bias)
        self.mode = balance_with(est)
        return np.zeros(6)


def _member_digests(path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {m: hashlib.sha256(z.read(m)).hexdigest() for m in z.namelist()}


def test_the_hold_file_has_the_bytes_the_list_of_tuples_tap_wrote(tmp_path):
    """The tap's storage (columns, #503) does not change the file: each member equals the digest the pre-#503 tap wrote for this run."""
    h = _Stream()
    tap = holdtap.HoldTap().attach(h)
    for k in range(60):
        h.tick(10.0 + k * 0.00125, None)
    tap.detach()
    t_rel = tap.release_time()
    assert t_rel is not None and t_rel == pytest.approx(10.05)
    out = tap.save(tmp_path / "hold_level_0.npz", t0=t_rel, trim=np.arange(6) * 0.25)
    got = _member_digests(out)
    assert list(got) == list(GOLDEN_MEMBERS) and got == GOLDEN_MEMBERS
