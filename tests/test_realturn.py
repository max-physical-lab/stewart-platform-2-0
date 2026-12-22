"""host/served/realturn.py: the whole-turn recovery's bookkeeping, with stand-ins for the session (no link, no camera). The decision is
host/safety/turnres.py's (tests/test_turnres.py); this checks what the session writes, when it asks again, what it says, and when the keeper is
seeded (only after a relabel the camera verified, and only when every other leg agrees with the last-pose file)."""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from host.link.calmodel import TURN
from host.base.linkvocab import LinkError, Status
from space.scene import home_pose
from tests.livestub import resting_machine
from host.safety import continuity as c
from host.safety.turnres import RETRY_S, Pick
from host.served import realturn
from host.served.realturn import Turns

NAN = float("nan")


def _log():
    seen: list = []
    return SimpleNamespace(add=lambda kind, **kw: seen.append((kind, kw))), seen


def _session(q_seen=None, fresh=True, machine=None, keeper=None, age=None):
    """A stand-in with the camera's crank on every leg (`q_seen`, model frame) and the keeper's last-pose file (none unless `keeper`)."""
    log, seen = _log()
    pose = home_pose() if fresh else None
    q_cam = np.zeros(6) if q_seen is None else np.asarray(q_seen, float)
    host = SimpleNamespace(
        t=0.0,
        camera=SimpleNamespace(fresh=lambda t: pose, age=lambda t: age),
        ik=SimpleNamespace(reach=lambda p: (q_cam, np.ones(6, bool))),
    )
    s = SimpleNamespace(
        host=host,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        machine=machine
        or SimpleNamespace(
            health=lambda: [],
            current_health=lambda: None,
            config_ref=lambda q_ref: None,
            status=lambda: SimpleNamespace(q=np.zeros(6)),
        ),
        keeper=keeper,
        log=log,
        emulator=None,
    )
    return s, seen


def test_settle_verifies_a_relabelled_leg_that_agrees_with_its_camera():
    t = Turns()
    t.applied, t.expect, t.attempts = {2: 0.5}, {2: 0.5}, {2: 1.0}
    realturn.settle(None, t, SimpleNamespace(q=[NAN, NAN, 0.5 + math.radians(0.3), 0.0, 0.0, 0.0]))
    assert t.verified == {2} and not t.applied and not t.expect and 2 not in t.attempts and not t.bad


def test_settle_verifies_a_relabel_two_degrees_off_the_camera_as_the_same_turn():
    """Only the whole turn is judged: a 2° gap is the camera's own error (the fraction is not judged), not another turn."""
    t = Turns()
    t.applied, t.expect = {2: 0.5}, {2: 0.5}
    realturn.settle(None, t, SimpleNamespace(q=[0.0, 0.0, 0.5 + math.radians(2.0), 0.0, 0.0, 0.0]))
    assert t.verified == {2} and not t.bad


def test_settle_refuses_a_relabel_a_whole_turn_off_the_camera_and_says_the_camera_apply_relabels_it():
    t = Turns()
    t.applied, t.expect = {2: 0.5}, {2: 0.5}
    realturn.settle(None, t, SimpleNamespace(q=[0.0, 0.0, 0.5 + TURN, 0.0, 0.0, 0.0]))
    assert not t.verified and 2 in t.bad and "cal vision-apply relabels it from the camera" in t.bad[2]
    assert f"{math.degrees(TURN):+.2f}°" in t.bad[2]  # the disagreement, in degrees, as the session says it


def test_a_whole_turn_refusal_is_confirmed_by_the_camera_apply_and_nothing_else_clears_it():
    t = Turns()
    t.bad[2] = (
        "leg 2: reads 0.0°, -22.50° from the camera's (a whole turn off): cal vision-apply relabels it from the camera"
    )
    assert t.confirm([2]) == [2] and t.verified == {2} and not t.bad


def test_settle_leaves_a_leg_still_silent_as_it_was():
    t = Turns()
    t.applied, t.expect = {1: 0.5}, {1: 0.5}
    realturn.settle(None, t, SimpleNamespace(q=[0.0, NAN, 0.0, 0.0, 0.0, 0.0]))
    assert t.applied == {1: 0.5} and t.expect == {1: 0.5} and not t.verified


def _st(q=(0.0,) * 6, fault=None, back=None):
    """A Status stand-in for the look: its angles (NaN: no read), the fault text, the drives that answer (Status.back)."""
    return SimpleNamespace(q=np.asarray(q, float), fault=fault, back=back)


def _refusals(seen):
    return [kw["why"] for k, kw in seen if k == "turn_refused"]


def test_said_is_logged_once_per_distinct_reason():
    s, seen = _session()
    t = Turns()
    t.refused = {1: "leg 1: no fresh trusted camera pose"}
    assert realturn.said(s, t, _st(q=(0, NAN, 0, 0, 0, 0))) == ["leg 1: no fresh trusted camera pose"]
    assert realturn.said(s, t, _st(q=(0, NAN, 0, 0, 0, 0))) == [
        "leg 1: no fresh trusted camera pose"
    ]  # the same look again: nothing new to say
    assert len(_refusals(seen)) == 1
    t.bad = {3: "leg 3: relabelled, not trusted"}
    realturn.said(s, t, _st())
    assert len(_refusals(seen)) == 2


def test_said_with_nothing_refused_says_nothing_and_logs_only_a_change():
    s, seen = _session()
    assert realturn.said(s, Turns(), _st()) == []
    assert _refusals(seen) == []  # the empty set is the initial one: nothing to log


def test_every_leg_has_exactly_one_state_and_the_first_that_holds_wins():
    t = Turns()
    t.refused = {0: "leg 0: no fresh trusted camera pose", 3: "leg 3: no reference angle"}
    t.applied = {4: 0.1}
    t.verified = {2}
    t.bad = {5: "leg 5: relabelled, not trusted"}
    st = _st(q=(NAN, NAN, 0.2, NAN, NAN, 0.3), back=(0, 4))
    named: dict[int, float | None] = {
        0: math.radians(9.0),
        1: math.radians(-9.0),
        4: math.radians(8.0),
    }  # the G474's structured field (HEALTH tail), not its text
    got = realturn.states(t, st, named)
    assert got[0] == (realturn.Leg.REFUSED, "leg 0: no fresh trusted camera pose")  # refused beats named
    assert got[1][0] is realturn.Leg.AMBIGUOUS and got[1][1].startswith(
        "named ambiguous"
    )  # named, not refused: the host is picking
    assert got[2] == (realturn.Leg.RESOLVED, "verified against the camera")
    assert got[3] == (realturn.Leg.REFUSED, "leg 3: no reference angle")
    assert got[4] == (realturn.Leg.AMBIGUOUS, "q_ref sent, the reboot is due")  # named, applied: beats back
    assert got[5] == (
        realturn.Leg.REFUSED,
        "leg 5: relabelled, not trusted",
    )  # a read leg that disagrees with its camera
    assert realturn.states(Turns(), _st(q=(NAN,) * 6, back=(1,)), {})[1] == (realturn.Leg.BACK, "")
    assert realturn.states(Turns(), _st(q=(NAN,) * 6), {})[1] == (realturn.Leg.SILENT, "")


class _Health:
    """A machine whose HEALTH frames are the given ones (host/base/linkvocab.HealthMsg, the last one is the newest)."""

    def __init__(self, *msgs):
        self._h = [(float(i), m) for i, m in enumerate(msgs)]

    def health(self):
        return list(self._h)

    def current_health(self):
        return self._h[-1] if self._h else None  # (the stub's frames are fresh: it has no clock to age them on)


def _msg(ambiguous=None):
    return SimpleNamespace(ambiguous=ambiguous)


def test_the_named_legs_come_from_the_health_field_whatever_the_fault_text_holds():
    """#513: a leg the G474 refused as ambiguous is named by its structured field. The fault text (192 bytes, cut, or none at all) is not read:
    a leg named nowhere in the text but in the field is named, and a leg whose text says so is not named when the field does not."""
    d = math.radians(9.0)
    assert realturn.named_legs(_Health(_msg((None, d, None, None, None, None)))) == {1: d}
    assert realturn.named_legs(_Health(_msg((None,) * 6))) == {}
    assert realturn.named_legs(_Health()) == {}  # no HEALTH yet: nothing is named
    assert (
        realturn.named_legs(_Health(_msg(None))) == {}
    )  # a G474 layout without the field: nothing is named from its text
    # the newest HEALTH decides: a leg taken since (its field cleared) is no longer named
    assert realturn.named_legs(_Health(_msg((None, d, None, None, None, None)), _msg((None,) * 6))) == {}


def test_a_three_leg_refusal_with_a_cut_fault_text_still_names_all_three():
    """#513 (the bench's 192-byte case): the text cannot hold three messages, so it is cut or empty; the field names every leg."""
    t = Turns()
    d = {0: math.radians(9.0), 1: math.radians(-9.0), 4: math.radians(8.0)}
    field = tuple(d.get(i) for i in range(6))
    named = realturn.named_legs(_Health(_msg(field)))
    assert sorted(named) == [0, 1, 4]
    for text in (None, "leg 0 ambiguous: Δ+9.0 de", ""):  # what the 192 bytes left, or nothing
        st = _st(q=(NAN, NAN, 0.2, NAN, NAN, 0.3), fault=text, back=(0, 4))
        got = realturn.states(t, st, named)
        assert all(got[leg][0] is realturn.Leg.AMBIGUOUS for leg in (0, 1, 4)), text


def test_a_state_change_is_logged_once_not_per_look():
    s, seen = _session()
    st = _st(q=(NAN, 0, 0, 0, 0, 0), back=(0,))
    t = Turns()  # one session's book: the same look twice (a fresh book each time would be a new state each time)
    realturn.said(s, t, st)
    realturn.said(s, t, st)
    assert [kw["legs"] for k, kw in seen if k == "turn_states"] == [
        [
            [0, "back", ""],
            [1, "resolved", ""],
            [2, "resolved", ""],
            [3, "resolved", ""],
            [4, "resolved", ""],
            [5, "resolved", ""],
        ]
    ]


def test_a_leg_silent_in_the_wait_that_reads_again_a_whole_turn_from_the_camera_is_refused():
    """The G474 can take a wrong whole turn silently (a displacement of k turns plus a residue inside its window reads as a small move): the read
    is checked against the camera's whole turn, and a whole turn apart is not trusted."""
    s, _ = _session(q_seen=[0, 0, 0, 0.2, 0, 0])  # the camera: leg 3 at 0.2 rad
    t = Turns()
    t.gone = {3}
    realturn.settle(s, t, _st(q=(0, 0, 0, 0.2 - TURN, 0, 0)))  # the G474 reads it one whole turn below the camera
    assert 3 in t.bad and "cal vision-apply relabels it from the camera" in t.bad[3] and 3 not in t.verified


def test_a_leg_that_reads_again_within_the_same_turn_of_the_camera_is_verified():
    s, _ = _session(q_seen=[0, 0, 0, 0.2, 0, 0])
    t = Turns()
    t.gone = {3}
    realturn.settle(s, t, _st(q=(0, 0, 0, 0.2 + math.radians(0.3), 0, 0)))
    assert t.verified == {3} and not t.bad


def test_a_leg_that_reads_again_with_no_fresh_camera_pose_is_unconfirmed_and_said():
    """#514: a silent leg that reads again is not confirmed by the keeper alone (the G474 takes a wrong whole turn silently): with no camera angle
    it is unconfirmed, and the wait says which leg and what would confirm it."""
    s, _ = _session(fresh=False)
    t = Turns()
    t.gone = {1}
    st = _st(q=(0, 0.1, 0, 0, 0, 0))
    realturn.settle(s, t, st)
    assert 1 not in t.verified and 1 not in t.bad and 1 not in t.refused
    assert realturn.states(t, st, {})[1][0] is realturn.Leg.UNCONFIRMED
    said = realturn.said(s, t, st)
    assert len(said) == 1 and said[0].startswith("leg 1: no fresh camera pose to confirm its whole turn"), said
    assert "the camera has given no pose in this session" in said[0]


@pytest.mark.parametrize(
    ("age", "words"),
    [(2.0, "older than the freshness limit"), (-0.1, "newer than the host's last tick")],
)
def test_the_wait_says_why_a_camera_that_has_a_pose_gives_no_angle(age, words):
    """#577: a plate away from home sat unconfirmed for minutes with the camera streaming; the wait now says whether the camera has no pose, a
    stale one, one ahead of the host's tick, or one that does not close the leg."""
    s, _ = _session(fresh=False, age=age)
    t = Turns()
    t.gone = {1}
    realturn.settle(s, t, _st(q=(0, 0.1, 0, 0, 0, 0)))
    assert words in t.unconfirmed[1]


def test_the_wait_says_when_the_camera_pose_does_not_close_the_leg():
    s, _ = _session(fresh=True)
    s.host.ik = SimpleNamespace(reach=lambda p: (np.zeros(6), np.array([True, False, True, True, True, True])))
    t = Turns()
    t.gone = {1}
    realturn.settle(s, t, _st(q=(0, 0.1, 0, 0, 0, 0)))
    assert "the camera's pose does not close leg 1" in t.unconfirmed[1]


def test_a_leg_that_never_went_silent_needs_no_camera_pose():
    """The control: a read leg of this wait that was never silent is resolved as before, with nothing said."""
    s, _ = _session(fresh=False)
    t = Turns()
    st = _st(q=(0, 0.1, 0, 0, 0, 0))
    realturn.settle(s, t, st)
    assert realturn.states(t, st, {})[1][0] is realturn.Leg.RESOLVED
    assert realturn.said(s, t, st) == []


def test_a_fresh_camera_pose_verifies_a_leg_unconfirmed_with_no_camera():
    s, _ = _session(fresh=False)
    t = Turns()
    t.gone = {1}
    st = _st(q=(0, 0.1, 0, 0, 0, 0))
    realturn.settle(s, t, st)
    s, _ = _session(q_seen=(0, 0.1, 0, 0, 0, 0), fresh=True)
    realturn.settle(s, t, st)
    assert 1 in t.verified and realturn.said(s, t, st) == []


def test_matching_last_pose_and_imu_never_confirm_without_camera(monkeypatch):
    from host.calrun import restwindow

    monkeypatch.setattr(c, "read_last_pose", lambda *a: SimpleNamespace(q=np.zeros(6), doubt=()))
    monkeypatch.setattr(restwindow, "rest_tilt", lambda s: pytest.fail("IMU must not authorize a turn"))
    s, _ = _session(fresh=False, keeper=SimpleNamespace(path="/x", frame=lambda: None))
    turns = Turns()
    turns.gone = set(range(6))
    for _ in range(3):
        realturn.settle(s, turns, _st())
        assert set(turns.unconfirmed) == set(range(6)) and not turns.verified
    s, _ = _session(fresh=True)
    realturn.settle(s, turns, _st())
    assert not turns.unconfirmed and turns.verified == set(range(6))


def test_camera_rezero_publish_confirms_an_unconfirmed_leg_and_the_wait_ends():
    """The camera re-zero publish confirms previously unconfirmed legs."""
    s, _ = _session(fresh=False)
    t = Turns()
    t.gone = {1}
    st = _st(q=(0, 0.1, 0, 0, 0, 0))
    realturn.settle(s, t, st)
    assert realturn.said(s, t, st)
    assert t.confirm([1]) == [1]
    assert realturn.states(t, st, {})[1][0] is realturn.Leg.RESOLVED and realturn.said(s, t, st) == []
    assert t.confirm([1]) == []  # confirmed once: nothing left to confirm


def test_send_records_the_accepted_q_refs_and_refuses_the_rest():
    sent: list = []
    s, _ = _session(
        machine=SimpleNamespace(
            health=lambda: [], current_health=lambda: None, config_ref=lambda q_ref: sent.append(q_ref)
        )
    )
    t = Turns()
    took = realturn.send(s, t, [Pick(0, 0.1), Pick(3, None, "leg 3: no fresh trusted camera pose")], now=5.0)
    assert took == [0] and sent == [{0: 0.1}]
    assert t.applied == {0: 0.1} and t.expect == {0: 0.1}
    assert t.attempts == {0: 5.0, 3: 5.0}
    assert t.refused == {3: "leg 3: no fresh trusted camera pose"}


def test_a_g474_refusal_of_the_config_refuses_its_picks_and_paces_them():
    def refuse(q_ref):
        raise ValueError("config refused: not while the drives run")

    s, _ = _session(machine=SimpleNamespace(health=lambda: [], current_health=lambda: None, config_ref=refuse))
    t = Turns()
    took = realturn.send(s, t, [Pick(0, 0.1), Pick(1, 0.2)], now=7.0)
    assert took == [] and not t.applied and not t.expect
    assert set(t.refused) == {0, 1} and "the G474 refused its q_ref" in t.refused[0]
    assert t.attempts == {0: 7.0, 1: 7.0}


def test_no_answer_to_the_config_is_refused_too_and_the_leg_is_asked_again_later():
    def silent(q_ref):
        raise LinkError("no answer")

    s, _ = _session(machine=SimpleNamespace(health=lambda: [], current_health=lambda: None, config_ref=silent))
    t = Turns()
    assert realturn.send(s, t, [Pick(4, 0.3)], now=2.0) == []
    assert "no answer" in t.refused[4]
    assert t.attempts[4] == 2.0


def test_no_accepted_pick_makes_no_write():
    calls: list = []
    s, _ = _session(
        machine=SimpleNamespace(
            health=lambda: [], current_health=lambda: None, config_ref=lambda q_ref: calls.append(q_ref)
        )
    )
    realturn.send(s, Turns(), [Pick(0, None, "why")], now=1.0)
    assert calls == []


def test_a_later_accept_clears_the_refusal():
    s, _ = _session()
    t = Turns()
    t.refused = {0: "leg 0: old refusal"}
    realturn.send(s, t, [Pick(0, 0.4)], now=3.0)
    assert 0 not in t.refused and t.applied == {0: 0.4}


def test_decide_asks_each_leg_once_per_retry_period():
    s, _ = _session(q_seen=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    t = Turns()
    t.attempts = {1: 10.0}
    picks = realturn.decide(s, t, delta={0: 0.0, 1: 0.0}, legs=[0, 1], now=10.0 + RETRY_S / 2)
    assert [p.leg for p in picks] == [0]  # leg 1 was asked less than a retry period ago
    picks = realturn.decide(s, t, delta={0: 0.0, 1: 0.0}, legs=[0, 1], now=10.0 + RETRY_S)
    assert sorted(p.leg for p in picks) == [0, 1]


def test_decide_with_no_fresh_pose_refuses_each_named_leg_saying_so():
    s, _ = _session(fresh=False)
    t = Turns()
    t.applied = {2: 0.2}  # a reference the G474 holds: the refusal is the camera's, not the basis's
    picks = realturn.decide(s, t, delta={2: 0.1}, legs=[2], now=0.0)
    assert len(picks) == 1 and not picks[0].accepted and "no fresh trusted camera pose" in picks[0].why


def test_the_basis_is_the_applied_q_ref_then_the_last_pose_file(monkeypatch):
    keeper = SimpleNamespace(path="/x", frame=lambda: None)
    monkeypatch.setattr(
        c,
        "read_last_pose",
        lambda path, frame=None: c.LastPose(
            q=(0.7, 0.8, 0.9, 0.0, 0.0, 0.0), frame=c.Frame(sign=[1] * 6, turns=[0] * 6, cal_rev=1), seq=1, t=0.0
        ),
    )
    s, _ = _session(keeper=keeper)
    t = Turns()
    assert realturn.basis(s, t, 2) == pytest.approx(0.9)  # no CONFIG sent: the pre-silence angle from the file
    t.applied = {2: 0.5}
    assert realturn.basis(s, t, 2) == 0.5  # a CONFIG the host made is the G474's reference now
    s_nokeeper, _ = _session(keeper=None)
    assert realturn.basis(s_nokeeper, Turns(), 2) is None


def test_prune_forgets_a_refusal_of_a_leg_that_is_no_longer_silent():
    t = Turns()
    t.refused = {0: "a", 2: "b"}
    realturn.prune(t, silent=[2])
    assert t.refused == {2: "b"}


def test_seed_only_after_a_camera_verified_relabel_and_agreeing_legs(monkeypatch):
    last = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    monkeypatch.setattr(c, "read_last_pose", lambda path, frame=None: SimpleNamespace(q=last, doubt=()))
    seeded: list = []
    keeper = SimpleNamespace(
        path="/x", frame=lambda: None, seed=lambda calib, rev, angles=None, proved=(): seeded.append(angles)
    )
    reads = last.copy()
    reads[2] = last[2] + TURN  # leg 2 relabelled by a whole turn (flipped), the others unchanged
    s, seen = _session(
        keeper=keeper,
        machine=SimpleNamespace(
            health=lambda: [], current_health=lambda: None, status=lambda: SimpleNamespace(q=reads)
        ),
    )
    t = Turns()
    t.verified = {2}
    assert realturn.seed_recovered(s, t) is True
    assert seeded and np.allclose(seeded[0], reads) and seen[-1][0] == "turn_seeded"


def test_no_seed_when_another_leg_disagrees_with_the_file(monkeypatch):
    last = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    monkeypatch.setattr(c, "read_last_pose", lambda path, frame=None: SimpleNamespace(q=last, doubt=()))
    seeded: list = []
    keeper = SimpleNamespace(
        path="/x", frame=lambda: None, seed=lambda calib, rev, angles=None, proved=(): seeded.append(angles)
    )
    reads = last.copy()
    reads[2] = last[2] + TURN
    reads[4] = last[4] + TURN  # not verified, and not the same turn as the file: a doubt the keeper keeps
    s, _ = _session(
        keeper=keeper,
        machine=SimpleNamespace(
            health=lambda: [], current_health=lambda: None, status=lambda: SimpleNamespace(q=reads)
        ),
    )
    t = Turns()
    t.verified = {2}
    assert realturn.seed_recovered(s, t) is False and seeded == []


@pytest.mark.parametrize(
    "make", [lambda t: None, lambda t: t.refused.update({1: "x"}), lambda t: t.bad.update({1: "x"})]
)
def test_no_seed_without_a_clean_verified_recovery(make):
    keeper = SimpleNamespace(
        path="/x", frame=lambda: None, seed=lambda *a, **k: pytest.fail("seeded without a verified recovery")
    )
    s, _ = _session(keeper=keeper)
    t = Turns()
    make(t)
    assert realturn.seed_recovered(s, t) is False


def test_no_seed_when_a_verified_leg_has_no_valid_read(monkeypatch):
    """A verified leg whose read is NaN (its qok bit clear: no valid position, #1303) is not a reading: the keeper is never seeded
    with NaN, and seed_recovered is False (its own docstring: every leg reads)."""
    last = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    monkeypatch.setattr(c, "read_last_pose", lambda path, frame=None: SimpleNamespace(q=last, doubt=()))
    seeded: list = []
    keeper = SimpleNamespace(
        path="/x", frame=lambda: None, seed=lambda calib, rev, angles=None, proved=(): seeded.append(angles)
    )
    reads = last.copy()
    reads[2] = np.nan  # the verified leg has no valid read
    s, _ = _session(
        keeper=keeper,
        machine=resting_machine(
            health=lambda: [], current_health=lambda: None, status=lambda: Status(np.zeros(6), reads)
        ),
    )
    t = Turns()
    t.verified = {2}
    assert realturn.seed_recovered(s, t) is False and seeded == []
