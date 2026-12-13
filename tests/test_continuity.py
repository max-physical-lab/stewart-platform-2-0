"""host/safety/continuity.py: the whole-turn check and the last-pose file (pure; the wiring and the emu scenarios are tested elsewhere)."""

from itertools import pairwise
import json
import math
import os
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from core import durable
from host.safety import continuity as c
from host.safety.lastpose import HOUSEKEEP, Keeper, Pacer

from host.calrun.rezero import TURN  # one crank turn (the single definition, host/calrun/rezero.py)

FRAME: c.Frame = {"sign": [1] * 6, "turns": [0, -1, -1, -1, 0, -1], "cal_rev": 3}
GOOD: dict[str, Any] = dict(linked=True, state="off", qok=0x3F, q=[0.1] * 6, age_s=0.05, reference_ok=True)


def kinds(delta_turns, n=1):
    last = [0.5] * n
    return [v.kind for v in c.classify(last, [0.5 + delta_turns * TURN] * n, TURN)]


@pytest.mark.parametrize(
    "d,kind,k",
    [
        (0, "ok", 0),
        (0.2, "ok", 0),
        (-0.2, "ok", 0),
        (0.24, "ok", 0),
        (1, "flipped", 1),
        (-1, "flipped", -1),
        (1.2, "flipped", 1),
        (-1.2, "flipped", -1),
        (2, "flipped", 2),
        (-2, "flipped", -2),
        (0.3, "ambiguous", 0),
        (-0.3, "ambiguous", 0),
        (0.5, "ambiguous", 0),
        (1.4, "ambiguous", 0),
        (-1.5, "ambiguous", 0),
        (math.nan, "no_data", 0),
    ],
)
def test_classify_table(d, kind, k):
    (v,) = c.classify([0.5], [0.5 + d * TURN], TURN)
    assert (v.kind, v.k) == (kind, k)
    assert v.holds == (kind != "ok")


def test_whole_turn_is_the_nearest_turn_and_the_offset_it_leaves():
    """The one whole-turn rule (classify, the recovery's pick and the re-zero share it): k nearest to (angle - ref), the offset within half a turn."""
    assert c.whole_turn(0.0, 0.3 * TURN, TURN) == (0, pytest.approx(0.3 * TURN))
    k, off = c.whole_turn(0.0, 1.3 * TURN, TURN)
    assert k == 1 and off == pytest.approx(0.3 * TURN)
    k, off = c.whole_turn(0.0, -0.7 * TURN, TURN)
    assert k == -1 and off == pytest.approx(0.3 * TURN)
    for frac in (-2.4, -0.49, -0.26, 0.26, 0.49, 2.6):  # off the ties: the offset is always within half a turn, and the angle is k turns + offset
        k, off = c.whole_turn(0.7, 0.7 + frac * TURN, TURN)
        assert abs(off) <= TURN / 2 and off == pytest.approx(frac * TURN - k * TURN)


def test_classify_nan_and_per_leg():
    vs = c.classify([0.5, math.nan, 0.5, 0.5], [0.5, 0.5, math.inf, 0.5 - TURN], TURN)
    assert [v.kind for v in vs] == ["ok", "no_data", "no_data", "flipped"]
    assert vs[3].k == -1 and vs[3].truth == pytest.approx(0.5)  # the pose continuity says: back where last_q was
    with pytest.raises(ValueError):
        c.classify([0.0], [0.0, 0.0], TURN)


def test_ambiguous_holds_without_suggestion():
    for d in (0.4, 1.4, -0.4, -1.4):
        (v,) = c.classify([0.0], [d * TURN], TURN)
        assert v.kind == "ambiguous" and v.holds and v.truth is None and v.k == 0


def test_the_bench_case_leg3_reads_a_turn_low():  # 2026-11-28: q should be +1.4 deg, the CONFIG window made it -21.1
    deg = math.radians
    (v,) = c.classify([deg(1.4)], [deg(1.4) - TURN], TURN)
    assert v.kind == "flipped" and v.k == -1 and v.truth == pytest.approx(deg(1.4))


def test_write_then_read_round_trips(tmp_path):
    p = str(tmp_path / "last_pose.json")
    q = [0.1, -0.2, 0.3, 1.4, -0.5, 0.0]
    c.write_last_pose(p, q, FRAME, 7, 1.7e9)
    lp = c.read_last_pose(p, FRAME)
    assert lp and lp.q == tuple(q) and lp.seq == 7 and lp.t == 1.7e9 and lp.frame == FRAME
    assert os.listdir(tmp_path) == ["last_pose.json"]  # no tmp left behind


def test_the_last_pose_is_written_through_the_durable_writer(tmp_path, monkeypatch):
    seen = []
    real = durable.replace_file
    monkeypatch.setattr(durable, "replace_file", lambda path, data, **kw: (seen.append(str(path)), real(path, data, **kw)))
    p = str(tmp_path / "last_pose.json")
    c.write_last_pose(p, [0.1] * 6, FRAME, 3, 1.0)
    lp = c.read_last_pose(p, FRAME)
    assert seen == [p] and lp is not None and lp.seq == 3


def test_crash_before_replace_leaves_the_old_file_readable(tmp_path, monkeypatch):
    p = str(tmp_path / "last_pose.json")
    c.write_last_pose(p, [0.1] * 6, FRAME, 1, 1.0)

    def boom(*_):
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        c.write_last_pose(p, [0.9] * 6, FRAME, 2, 2.0)
    monkeypatch.undo()
    lp = c.read_last_pose(p, FRAME)
    assert lp and lp.seq == 1 and lp.q == (0.1,) * 6
    assert os.listdir(tmp_path) == ["last_pose.json"]  # the tmp is removed too


def test_no_last_q_is_unknown(tmp_path):
    p = tmp_path / "last_pose.json"
    assert c.read_last_pose(str(p), FRAME) is None  # missing
    p.write_text("{not json")
    assert c.read_last_pose(str(p), FRAME) is None  # unparseable
    p.write_text(json.dumps({"v": 2, "t": 0, "seq": 0, "frame": FRAME, "q_rad": [0.0] * 6}))
    assert c.read_last_pose(str(p), FRAME) is None  # another version
    p.write_text(json.dumps({"v": 1, "t": 0, "seq": 0, "frame": FRAME, "q_rad": [0.0, None]}))
    assert c.read_last_pose(str(p), FRAME) is None  # malformed q
    p.write_text(json.dumps({"v": 1, "t": 0, "seq": 0, "frame": FRAME, "q_rad": [0.0, "nan"]}))
    assert c.read_last_pose(str(p), FRAME) is None  # not finite
    c.write_last_pose(str(p), [0.1] * 6, FRAME, 1, 1.0)
    assert c.read_last_pose(str(p), FRAME) is not None
    assert c.read_last_pose(str(p), c.Frame(sign=FRAME["sign"], turns=[0, -1, -1, -1, 0, 0], cal_rev=FRAME["cal_rev"])) is None  # turns edited out of band
    assert c.read_last_pose(str(p), c.Frame(sign=[1, 1, 1, 1, 1, -1], turns=FRAME["turns"], cal_rev=FRAME["cal_rev"])) is None
    assert (
        c.read_last_pose(str(p), c.Frame(sign=FRAME["sign"], turns=FRAME["turns"], cal_rev=99)) is not None
    )  # a new revision of the same sign/turns is still the same frame
    assert c.read_last_pose(str(p)) is not None  # no frame given: parse only


@pytest.mark.parametrize(
    "bad",
    [
        dict(linked=False),
        dict(state="fault"),
        dict(qok=0x37),
        dict(qok=0),
        dict(age_s=0.26),
        dict(q=[0.1, math.nan, 0, 0, 0, 0]),
        dict(q=[math.inf] + [0.0] * 5),
        dict(reference_ok=False),
    ],
)
def test_write_discipline_conditions(bad: dict[str, Any]):
    assert c.may_write(**GOOD)
    assert not c.may_write(**{**GOOD, **bad})


def test_write_discipline_pacer_is_at_most_half_a_hertz():
    p, q, now, writes = Pacer(), [0.0] * 6, 0.0, []
    assert p.due(now, q)  # the first one
    p.wrote(now, q)
    for i in range(1, 2001):  # 100 s at 20 Hz, a leg creeping 0.1 deg per tick: always moved enough, rate-limited by the period alone
        now, q = i * 0.05, [i * math.radians(0.1)] + [0.0] * 5
        if p.due(now, q):
            p.wrote(now, q)
            writes.append(now)
    assert all(b - a >= c.MIN_PERIOD_S - 1e-9 for a, b in pairwise(writes))
    assert len(writes) <= 100 / c.MIN_PERIOD_S + 1


def test_pacer_needs_motion_and_force_skips_both():
    p, q = Pacer(), [0.0] * 6
    p.wrote(0.0, q)
    assert not p.due(10.0, q)  # time passed, nothing moved
    assert not p.due(10.0, [math.radians(0.04)] + [0.0] * 5)  # under 0.05 deg
    assert p.due(10.0, [math.radians(0.06)] + [0.0] * 5)
    assert not p.due(1.0, [1.0] * 6)  # moved, but < 2 s
    assert p.due(0.1, q, force=True)  # a stop / a rezero commit


def test_the_periodic_path_never_writes_over_a_bad_reference_nor_seeds_a_missing_one(tmp_path):
    p, q = str(tmp_path / "last_pose.json"), [0.1, -0.2, 0.3, 0.02, -0.5, 0.0]
    assert not c.reference_ok(c.read_last_pose(p, FRAME), q, TURN, hold_pending=False)  # missing: never auto-seeded
    assert not c.may_write(**{**GOOD, "reference_ok": c.reference_ok(None, q, TURN, hold_pending=False)})
    assert not os.path.exists(p)
    c.seed_last_pose(p, q, FRAME, 1, 1.0, qok=0x3F)  # the rezero commit is the only seed
    last = c.read_last_pose(p, FRAME)
    assert c.reference_ok(last, q, TURN, hold_pending=False)
    flipped = [q[0], q[1], q[2], q[3] - TURN, q[4], q[5]]  # leg 3 relabelled a whole turn low (the bench, 2026-11-28)
    assert not c.reference_ok(last, flipped, TURN, hold_pending=True) and not c.reference_ok(last, flipped, TURN, hold_pending=False)
    assert not c.reference_ok(last, q, TURN, hold_pending=True)  # a hold not yet resolved: nothing written even where q agrees
    assert not c.reference_ok(last, [q[0], q[1], q[2], q[3] + 0.3 * TURN, q[4], q[5]], TURN, hold_pending=False)  # ambiguous
    assert not c.reference_ok(
        c.read_last_pose(p, c.Frame(sign=FRAME["sign"], turns=[0] * 6, cal_rev=FRAME["cal_rev"])), q, TURN, hold_pending=False
    )  # another frame
    again = c.read_last_pose(p, FRAME)
    assert again is not None and again.q == tuple(q)  # nothing replaced it


def test_seed_needs_every_angle_known_and_finite(tmp_path):
    p = str(tmp_path / "last_pose.json")
    for qok, q in ((0x37, [0.1] * 6), (0x3F, [0.1] * 5 + [math.nan])):
        with pytest.raises(ValueError):
            c.seed_last_pose(p, q, FRAME, 1, 1.0, qok=qok)
    assert os.listdir(tmp_path) == []


def test_write_refuses_a_non_finite_value_before_any_file(tmp_path):
    p = str(tmp_path / "last_pose.json")
    for q, t in (([0.1] * 5 + [math.nan], 1.0), ([math.inf] + [0.1] * 5, 1.0), ([0.1] * 6, math.nan)):
        with pytest.raises(ValueError):
            c.write_last_pose(p, q, FRAME, 1, t)
    assert os.listdir(tmp_path) == []  # no tmp made, nothing replaced


@pytest.mark.parametrize(
    "body",
    [
        {"v": 1, "t": 0, "seq": 1e400, "frame": FRAME, "q_rad": [0.0] * 6},  # json reads 1e400 as inf: int(inf) is an OverflowError
        {"v": 1, "t": 0, "seq": 0, "frame": FRAME, "q_rad": [0.0] * 5},  # fewer q than sign / turns
        {"v": 1, "t": 0, "seq": 0, "frame": {**FRAME, "sign": [1] * 5}, "q_rad": [0.0] * 6},
        {"v": 1, "t": 0, "seq": 0, "frame": {**FRAME, "turns": [0] * 7}, "q_rad": [0.0] * 6},
        {"v": 1, "t": 0, "seq": 0, "frame": None, "q_rad": [0.0] * 6},  # not a mapping: fail closed, never an AttributeError
        {"v": 1, "t": 0, "seq": 0, "frame": 5, "q_rad": [0.0] * 6},
        {"v": 1, "t": 0, "seq": 0, "frame": "abc", "q_rad": [0.0] * 6},
        {"v": 1, "t": 0, "seq": 0, "frame": [["sign", [1] * 6], ["turns", [0] * 6]], "q_rad": [0.0] * 6},  # a list of pairs is never written
    ],
)
def test_a_malformed_file_is_unknown(tmp_path, body):
    p = tmp_path / "last_pose.json"
    p.write_text(json.dumps(body))
    assert c.read_last_pose(str(p)) is None and c.read_last_pose(str(p), body["frame"]) is None


def test_a_file_of_another_leg_count_reads_only_against_its_own_frame(tmp_path):
    p, fr = tmp_path / "last_pose.json", c.Frame(sign=[1] * 3, turns=[0] * 3, cal_rev=None)
    p.write_text(json.dumps({"v": 1, "t": 0, "seq": 0, "frame": fr, "q_rad": [0.0] * 3}))
    assert c.read_last_pose(str(p)) is None and c.read_last_pose(str(p), fr) is not None


def test_failed_writes_count_for_the_period(tmp_path):
    p, q, attempts = Pacer(), [0.0] * 6, []
    for i in range(2001):  # 100 s at 20 Hz, the disk full: every attempt raises
        now, q = i * 0.05, [i * math.radians(0.1)] + [0.0] * 5
        if p.due(now, q):
            attempts.append(now)
            p.failed(now)
    assert p.failures == len(attempts) and len(attempts) <= 100 / c.MIN_PERIOD_S + 1
    assert all(b - a >= c.MIN_PERIOD_S - 1e-9 for a, b in pairwise(attempts))
    assert p.q is None and p.due(1e3, q)  # still nothing written: the next attempt is due once the period passed


def test_write_discipline(tmp_path, monkeypatch):
    """The spec's rows in one place: no write from a bad read; a crash before the replace leaves the old file; at most 0.5 Hz."""
    p = str(tmp_path / "last_pose.json")
    c.write_last_pose(p, [0.1] * 6, FRAME, 1, 1.0)
    for bad in (dict(qok=0x37), dict(q=[math.nan] + [0.0] * 5), dict(age_s=0.26), dict(state="fault")):
        assert not c.may_write(**{**GOOD, **bad})

    def power_cut(*_):
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", power_cut)
    with pytest.raises(OSError):
        c.write_last_pose(p, [0.9] * 6, FRAME, 2, 2.0)
    monkeypatch.undo()
    assert (lp := c.read_last_pose(p, FRAME)) is not None and lp.seq == 1
    pacer, writes = Pacer(), []
    for i in range(2001):  # 100 s at 20 Hz, a leg creeping: the period alone limits the writes
        now, q = i * 0.05, [i * math.radians(0.1)] + [0.0] * 5
        if pacer.due(now, q):
            pacer.wrote(now, q)
            writes.append(now)
    assert len(writes) <= 100 / c.MIN_PERIOD_S + 1


class _Clock:
    t = 0.0

    def now(self) -> float:
        return self.t


def _stub(clock):
    """The machine a Keeper reads: its clock, the link up, a STATUS whose q the test sets."""
    m = SimpleNamespace(
        clock=clock, q=[0.0] * 6, state="on", qok=0x3F, lost=None, rx=0.0, hold_enable=None, jumps=0, calib=SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0)
    )
    m.driven_jumps = (0,) * 6
    m.status = lambda: SimpleNamespace(state=m.state, q=list(m.q))
    return cast(Any, m)  # a test double: the Keeper's machine, duck-typed


def test_a_steady_crank_keeps_its_reference_current(tmp_path):
    """A crank at 3 deg/s moves 6 deg per write period, more than the 5.6 deg a file-judged write may follow: the file used to freeze there,
    and the stop's write was then refused, so Enable held. Judged against the last sample it follows the crank; the stop writes it."""
    clock = _Clock()
    m = _stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    rate = math.radians(3.0)
    for i in range(1, 301):  # 30 s of housekeeping passes at 10 Hz
        clock.t = m.rx = i * HOUSEKEEP
        m.q = [rate * clock.t] + [0.0] * 5
        k.housekeep()
    assert abs(_file_q(p, k)[0] - m.q[0]) < math.radians(6.5)  # within one period of the crank
    m.state = "stopped"
    clock.t = m.rx = 30.1
    k.housekeep()  # the forced write at the stop
    assert abs(_file_q(p, k)[0] - m.q[0]) < math.radians(0.05)
    k.check()
    assert k.held is None


def _file_q(p, k):
    lp = c.read_last_pose(p, k.frame())
    assert lp is not None
    return lp.q


def test_a_stop_write_is_owed_until_the_reads_are_good_again(tmp_path):
    """The stop's write is not forfeited by a pass whose qok is not ALL: it is made at the first good pass the period allows."""
    clock = _Clock()
    m = _stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()  # on: the continuity trail starts
    m.state, m.qok, m.q = "stopped", 0x37, [0.05] + [0.0] * 5  # the stop, with leg 0's angle unknown
    clock.t = m.rx = 0.2
    k.housekeep()
    assert _file_q(p, k)[0] == 0.0
    m.qok = 0x3F
    clock.t = m.rx = 2.5
    k.housekeep()
    assert _file_q(p, k)[0] == pytest.approx(0.05)


def test_a_fast_crank_keeps_its_reference_and_a_relabel_stops_it(tmp_path):
    """A Stream at 2 Hz moved a crank past half a turn between two housekeeping passes (the bench, 2026-11-30): judged sample to sample the
    reference stopped there for the session and the next Enable was held. The link judges every STATUS (`jumps`); the reference follows
    any speed while no relabel came, and stops at the first one."""
    clock = _Clock()
    m = _stub(clock)
    m.jumps = 0
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    for i in range(1, 41):  # 4 s, a leg swinging 0.8 turn between passes
        clock.t = m.rx = i * HOUSEKEEP
        m.q = [0.8 * TURN * (i % 2)] + [0.0] * 5
        k.housekeep()
    m.state = "stopped"
    clock.t = m.rx = 4.1
    k.housekeep()  # the stop's write
    assert _file_q(p, k)[0] == pytest.approx(m.q[0])
    k.check()
    assert k.held is None
    m.state, m.jumps, m.q = "on", 1, [TURN] + [0.0] * 5  # a relabel: the reference stays where it was
    clock.t = m.rx = 6.5
    k.housekeep()
    m.state = "stopped"
    clock.t = m.rx = 9.0
    k.housekeep()
    assert _file_q(p, k)[0] == pytest.approx(0.0)


def _slow_writes(monkeypatch):
    """Holds every durable write at its start until `release` is set; `in_write` says one is in progress."""
    in_write, release = threading.Event(), threading.Event()
    real = durable.replace_file

    def slow(path, data, **kw):
        in_write.set()
        assert release.wait(5)
        real(path, data, **kw)

    monkeypatch.setattr(durable, "replace_file", slow)
    return in_write, release


def test_enable_is_not_held_behind_a_slow_reference_write(tmp_path, monkeypatch):
    """The reference's fsync can take hundreds of ms (F_FULLFSYNC's tail): Enable's check takes only the state lock, so it returns while a write is in progress."""
    clock = _Clock()
    m = _stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()  # the trail starts
    m.q = [0.02] + [0.0] * 5  # (a small move: the check judges the file, which is still the old reference while the write runs)
    clock.t = m.rx = 2.5  # a period later, a leg moved: a write is due
    in_write, release = _slow_writes(monkeypatch)
    writer = threading.Thread(target=k.housekeep)
    writer.start()
    try:
        assert in_write.wait(5)
        enabled = threading.Event()
        threading.Thread(target=lambda: (k.check(), enabled.set()), daemon=True).start()
        assert enabled.wait(2), "Enable's check waited for the durable write"
    finally:
        release.set()
        writer.join(5)
    assert _file_q(p, k)[0] == pytest.approx(0.02) and k.held is None


def test_a_seed_never_lands_inside_a_pass_write(tmp_path, monkeypatch):
    """A rezero seed waits for a pass's write in flight, so the pass cannot overwrite the seeded reference with its older sample."""
    clock = _Clock()
    m = _stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()
    m.q = [0.5] + [0.0] * 5
    clock.t = m.rx = 2.5
    in_write, release = _slow_writes(monkeypatch)
    writer = threading.Thread(target=k.housekeep)
    writer.start()
    seeded = threading.Event()
    try:
        assert in_write.wait(5)
        m.q = [1.0] + [0.0] * 5
        threading.Thread(target=lambda: (k.seed(m.calib, 9), seeded.set()), daemon=True).start()
        assert not seeded.wait(0.3), "the seed ran while a pass's write was in flight"
    finally:
        release.set()
        writer.join(5)
    assert seeded.wait(5)
    assert _file_q(p, k)[0] == pytest.approx(1.0)


class _Core:
    """The link's turn tracking (host/link/turnjump.py) as host/link/linkcore.py uses it: a relabelling STATUS counts one jump."""

    def __init__(self) -> None:
        from host.link import wire
        from host.link.turnjump import TurnJumps

        self.turns, self.jumps = TurnJumps(wire.N), 0

    def track(self, m: Any) -> None:
        self.jumps += bool(self.turns.judge(m.qok, m.status.q, m.status.t))


def _core() -> _Core:
    return _Core()


def _status(q, t, qok=0x3F) -> Any:
    return SimpleNamespace(qok=qok, status=SimpleNamespace(q=list(q), t=[t] * 6))


def test_the_link_counts_a_step_of_half_a_turn_between_two_status_and_nothing_less():
    from host.link import wire

    core, q, t = _core(), [0.0] * 6, 0.0
    for _ in range(100):  # 1.25 ms apart at the F5 field's top speed: 1.4 deg a STATUS
        q, t = [q[0] + math.radians(1.4)] + [0.0] * 5, t + 1.25e-3
        core.track(_status(q, t))
    assert core.jumps == 0
    core.track(_status([q[0] + TURN] + [0.0] * 5, t + 1.25e-3))  # a whole turn in one STATUS: no crank moves that fast
    assert core.jumps == 1
    assert wire.QOK_ALL == 0x3F


def test_a_leg_unknown_in_between_or_a_reset_is_judged_by_the_step_alone():
    core = _core()
    core.track(_status([0.0] * 6, 1.0))
    core.track(_status([0.0] * 6, 1.1, qok=0x3E))  # leg 0 unknown (a silent drive: the firmware may re-origin it)
    core.track(_status([TURN] + [0.0] * 5, 5.0))  # 4 s later a whole turn: a relabel, however long it took
    assert core.jumps == 1
    core.track(_status([TURN, 0.6 * TURN, 0, 0, 0, 0], 0.5))  # the stamps went back (a G474 reset) and leg 1 stepped 0.6 turn
    assert core.jumps == 2


def test_a_move_across_a_stretch_the_host_did_not_judge_is_motion_not_a_relabel():
    """#334, the bench 2026-12-04: a move of 16 deg in 0.44 s on leg 0 while the host judged no STATUS of it (lost, or another leg's angle
    unknown) was counted a relabel: the continuity reference froze for the session, and after a fault Enable was held for a rezero."""
    core, step = _core(), math.radians(15.9)
    core.track(_status([0.0] * 6, 8.0))  # (the leg's first read: it is unsettled for turnjump.SETTLE, and the bench's was long past that)
    core.track(_status([0.0] * 6, 10.0))
    core.track(_status([0.0] * 5 + [9.0], 10.1, qok=0x1F))  # leg 5 unknown: leg 0 still has a read (the others' stretch)
    core.track(_status([step] + [0.0] * 5, 10.44))
    assert core.jumps == 0
    core.track(_status([2 * step] + [0.0] * 5, 10.88))  # STATUS lost for 0.44 s (the stamps say so): the same
    assert core.jumps == 0
