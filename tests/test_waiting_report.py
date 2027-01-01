"""What a waiting session says for an agent (#654): its legs' states, why it waits and the commands that lead out of it, in the frame's `power.waiting` and
Session.report's `waiting`, so `host.client status` is enough to act on. A session whose legs 1, 2, 3, 5 the G474 named ambiguous showed `next: []` and a
text about booting; the reason lived only in the session's own `waiting`."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.served import sessionopen
from host.client import digest
from host.served import realturn
from host.served.realreprobe import Waiting
from tests.livestub import LeaseStub, resting_machine, session_stub

CAM = "cal vision-measure"


def _session(*, named=(), unconfirmed=None, refused=None, camera_age=None, stale_health=False):
    turns = realturn.Turns()
    turns.unconfirmed.update(unconfirmed or {})
    turns.refused.update(refused or {})
    amb = [0.3 if i in named else None for i in range(6)]
    health = [(0.0, SimpleNamespace(ambiguous=amb))]
    q = np.array([0.1 if i not in named and i not in (refused or {}) else np.nan for i in range(6)])
    st = SimpleNamespace(q=q, back=None)
    # (an RtMachine's own double: realturn.named_legs reads health() at any age and current_health() for whether it is fresh, #1434; stale_health:
    # the G474 named the legs in a HEALTH that is no longer current, so the legs are held with no Δ rather than dropped)
    machine = resting_machine(
        status=lambda: st, health=lambda: health, current_health=lambda: None if stale_health else health[-1]
    )
    pose = None if camera_age is None else SimpleNamespace(q=np.zeros(6))
    host = SimpleNamespace(
        t=0.0,
        finder=SimpleNamespace(camera=SimpleNamespace(fresh=lambda t: pose, age=lambda t: camera_age)),
        ik=SimpleNamespace(reach=lambda p: (np.zeros(6), np.ones(6, bool))),
    )
    s = session_stub(machine=machine, host=host, turns=turns, calib=SimpleNamespace(zero_error=np.zeros(6)))
    s.waiting = Waiting([1, 2, 3, 5], "legs [1, 2, 3, 5] (no valid encoder read: is the motor power on?)", (), True)
    return s


def test_ambiguous_legs_with_no_camera_say_the_reason_and_the_command_that_gives_the_host_its_evidence():
    w = realturn.waiting_view(_session(named=(1, 2, 3, 5)))
    assert w is not None and w["legs"] == [1, 2, 3, 5] and "no valid encoder read" in w["why"]
    assert {k: v.split(":")[0] for k, v in w["turns"].items()} == {
        "1": "ambiguous",
        "2": "ambiguous",
        "3": "ambiguous",
        "5": "ambiguous",
    }
    assert w["next"] == [CAM]  # no fresh pose: the camera is what picks a whole turn


def test_a_leg_waiting_on_the_camera_is_named_with_the_way_out_and_a_waiting_leg_with_a_pose_needs_no_command():
    w = realturn.waiting_view(_session(unconfirmed={2: "leg 2: no fresh camera pose to confirm its whole turn"}))
    assert w is not None and w["turns"]["2"].startswith("unconfirmed") and w["next"] == [CAM]
    w = realturn.waiting_view(_session(named=(1,), camera_age=0.0))
    assert (
        w is not None and w["turns"]["1"].startswith("ambiguous") and w["next"] == []
    )  # the host is picking the turn from the pose it has


def test_legs_named_in_a_health_that_is_no_longer_current_are_still_ambiguous_with_no_delta():
    """#1434: the G474's ambiguity persists until a clean pick or a CONFIG q_ref takes it off, so a stale HEALTH still names the leg (fail closed: held, never
    dropped); only a fresh HEALTH gives it a Δ."""
    s = _session(named=(1, 2), stale_health=True)
    assert realturn.named_legs(s.machine) == {1: None, 2: None}
    w = realturn.waiting_view(s)
    assert w is not None and w["turns"]["1"].startswith("ambiguous") and w["turns"]["2"].startswith("ambiguous")
    assert realturn.named_legs(_session(named=(1, 2)).machine) == {1: 0.3, 2: 0.3}  # (fresh: the Δ the G474 gave)


def test_a_session_that_waits_for_nothing_says_nothing():
    s = _session()
    s.waiting = None
    assert realturn.waiting_view(s) is None


def test_the_agents_status_carries_the_waiting_block_and_its_commands():
    w = realturn.waiting_view(_session(named=(1, 2, 3, 5)))
    assert w is not None
    frame = {
        "t": 1.0,
        "host": {
            "mode": "idle",
            "pose": [0] * 6,
            "power": {"state": "fault", "drives": ["off"] * 6, "fault": "x", "next": w["next"], "waiting": w},
        },
    }
    out = digest.digest(frame)
    assert out["waiting"]["legs"] == [1, 2, 3, 5] and out["next"] == [CAM]


def test_an_emulated_session_with_no_motor_power_says_it_waits_in_its_report_and_its_frame(tmp_path, monkeypatch):
    """The served path end to end on the emulated G474 (dark: every drive silent): the report and the frame carry `waiting`, and the agent's digest shows it."""
    from host.served import realframe, reallive
    from host.served.realtwin import Twin
    from host.session import machsel
    from tests.emufix import SCALE

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    twin = Twin("golf")
    s = sessionopen.open_session(
        machsel.parse("emu"),
        scale=SCALE,
        emu={"plant": "crude", "seed": 3, "unpowered": True},
        prepare=False,
        twin=twin,
        unpowered_ok=True,
        ready_timeout=2.0,
        continuity=True,
        boot_truth=True,
    )
    try:
        r = s.report()
        assert (
            r["waiting"] is not None
            and r["waiting"]["legs"] == [0, 1, 2, 3, 4, 5]
            and "no valid encoder read" in r["waiting"]["why"]
        )
        live = reallive.RealLive(cast(Any, s), machsel.parse("emu"), {}, lambda m: None, LeaseStub(), 1.0)
        f = realframe.frame(live)
        assert f["host"]["power"]["waiting"]["legs"] == [0, 1, 2, 3, 4, 5]
        assert digest.digest(f)["waiting"]["why"] == f["host"]["power"]["waiting"]["why"]
        # (every power verb but Stop is refused while waiting; the supply's switch is not one of them, and here it is off: the dark start)
        assert s.report()["next"] == f["host"]["power"]["next"] == ["power motor on"]
        # the commands out of the wait are listed in both (no leg of a dark emulator needs the camera, so the view is given one)
        real_view = realturn.waiting_view
        monkeypatch.setattr(realturn, "waiting_view", lambda sess: {**cast(dict, real_view(sess)), "next": [CAM]})
        assert s.report()["next"] == realframe.frame(live)["host"]["power"]["next"] == ["power motor on", CAM]
    finally:
        s.close()
        twin.close()


def test_a_reason_the_wait_already_says_is_not_said_again_per_leg():
    reason = "no fresh trusted camera pose"
    s = _session(refused={1: f"leg 1: {reason}", 2: f"leg 2: {reason}"})
    s.waiting = Waiting([1, 2], f"legs 1, 2: {reason}", (), True)
    w = realturn.waiting_view(s)
    assert w is not None and w["turns"] == {"1": "refused: see why", "2": "refused: see why"}
    assert realturn.said(s, s.turns, s.machine.status()) == [f"legs 1, 2: {reason}"]


def test_the_waits_way_out_leads_a_reboot_that_would_be_refused_again():
    """#1131 (REAL drill 12-14): `next[0]` was `power reboot 2` of a leg named ambiguous; it came back the same three times, `cal vision-apply` mended it."""
    steps = ["power motor on", "power reboot 2"]
    assert realturn.next_commands(steps, {"next": ["cal vision-apply"]}, (2,)) == [
        "power motor on",
        "cal vision-apply",
        "power reboot 2",
    ]


def test_a_rezero_from_the_camera_is_named_only_while_the_camera_has_a_pose():
    blind, seeing = _session(), _session(camera_age=0.0)
    for s in (blind, seeing):
        s.turns.bad.update({2: "leg 2: a whole turn off the camera"})
    assert cast(dict, realturn.waiting_view(blind))["next"] == [CAM]
    assert cast(dict, realturn.waiting_view(seeing))["next"] == ["cal vision-apply"]
