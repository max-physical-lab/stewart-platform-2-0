"""host/continuity.py: the whole-turn check and the last-pose file (pure; the wiring and the emu scenarios are P0.8's, not here)."""

import json
import math
import os
from typing import Any

import pytest

from host import continuity as c

TURN = 2 * math.pi / 16
FRAME = {"sign": [1] * 6, "turns": [0, -1, -1, -1, 0, -1], "cal_rev": 3}
GOOD: dict[str, Any] = dict(linked=True, state="off", qok=0x3F, q=[0.1] * 6, age_s=0.05)


def kinds(delta_turns, n=1):
    last = [0.5] * n
    return [v.kind for v in c.classify(last, [0.5 + delta_turns * TURN] * n, TURN)]


@pytest.mark.parametrize("d,kind,k", [
    (0, "ok", 0), (0.2, "ok", 0), (-0.2, "ok", 0), (0.24, "ok", 0),
    (1, "flipped", 1), (-1, "flipped", -1), (1.2, "flipped", 1), (-1.2, "flipped", -1), (2, "flipped", 2), (-2, "flipped", -2),
    (0.3, "ambiguous", 0), (-0.3, "ambiguous", 0), (0.5, "ambiguous", 0), (1.4, "ambiguous", 0), (-1.5, "ambiguous", 0),
])
def test_classify_table(d, kind, k):
    (v,) = c.classify([0.5], [0.5 + d * TURN], TURN)
    assert (v.kind, v.k) == (kind, k)
    assert v.holds == (kind != "ok")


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
    assert c.read_last_pose(str(p), {**FRAME, "turns": [0, -1, -1, -1, 0, 0]}) is None  # turns edited out of band
    assert c.read_last_pose(str(p), {**FRAME, "sign": [1, 1, 1, 1, 1, -1]}) is None
    assert c.read_last_pose(str(p), {**FRAME, "cal_rev": 99}) is not None  # a new revision of the same sign/turns is still the same frame
    assert c.read_last_pose(str(p)) is not None  # no frame given: parse only


@pytest.mark.parametrize("bad", [
    dict(linked=False), dict(state="fault"), dict(qok=0x37), dict(qok=0), dict(age_s=0.26), dict(q=[0.1, math.nan, 0, 0, 0, 0]),
    dict(q=[math.inf] + [0.0] * 5),
])
def test_write_discipline_conditions(bad: dict[str, Any]):
    assert c.may_write(**GOOD)
    assert not c.may_write(**{**GOOD, **bad})


def test_write_discipline_pacer_is_at_most_half_a_hertz():
    p, q, now, writes = c.Pacer(), [0.0] * 6, 0.0, []
    assert p.due(now, q)  # the first one
    p.wrote(now, q)
    for i in range(1, 2001):  # 100 s at 20 Hz, a leg creeping 0.1 deg per tick: always moved enough, rate-limited by the period alone
        now, q = i * 0.05, [i * math.radians(0.1)] + [0.0] * 5
        if p.due(now, q):
            p.wrote(now, q)
            writes.append(now)
    assert all(b - a >= c.MIN_PERIOD_S - 1e-9 for a, b in zip(writes, writes[1:]))
    assert len(writes) <= 100 / c.MIN_PERIOD_S + 1


def test_pacer_needs_motion_and_force_skips_both():
    p, q = c.Pacer(), [0.0] * 6
    p.wrote(0.0, q)
    assert not p.due(10.0, q)  # time passed, nothing moved
    assert not p.due(10.0, [math.radians(0.04)] + [0.0] * 5)  # under 0.05 deg
    assert p.due(10.0, [math.radians(0.06)] + [0.0] * 5)
    assert not p.due(1.0, [1.0] * 6)  # moved, but < 2 s
    assert p.due(0.1, q, force=True)  # a stop / a rezero commit
