"""A start the daemon refuses, or does not answer in time (#1416): whoever asked is told, with the daemon's words, it is said once in the log, and the machine
holds. Nothing sends it again. Each of the three things a start asks of the daemon (hwc/serve/machine/orders.py): the end of its hold, the path, the start."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from hwc.motor.linkvocab import LinkError
from hwc.motor.conn import RtError, RtRpcRefused
from host.served import realmove, realstart
from hwc.serve.machine.modes import Hold
from tests.machinestub import Answer
from tests.test_real_stop_epoch import make_live, plan_stub

NO = RtRpcRefused("trajectory refused: the machine is not on")
SILENT = RtError("timed out before its reply")


@pytest.fixture
def live(monkeypatch):
    live, _said = make_live(monkeypatch, lambda live_: None)
    monkeypatch.setattr(realstart.zerogate, "drive_gate", lambda *a, **k: None)
    return live


@pytest.mark.parametrize("error", [NO, SILENT], ids=["refused", "unanswered"])
@pytest.mark.parametrize(
    ("asked", "sent"),
    [
        ("resume_motion", []),
        ("load_trajectory", ["load_trajectory"]),
        ("start_trajectory", ["load_trajectory", "start_trajectory", "hold"]),
        ("start_recovery", ["load_trajectory", "start_recovery", "hold"]),
    ],
)
def test_a_start_the_daemon_does_not_take_is_told_to_who_asked_said_once_and_leaves_a_hold(live, asked, sent, error):
    s, rows, go = live.session, [], realmove.Go(plan_stub())
    s.runner.log = SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields)))
    # (a move home on the camera's whole-turn proof, host/cal/zerogate.py arm_home_recovery)
    if asked == "start_recovery":
        s.machine = s.runner.machine
        s.runner.machine.turns_proof.proven = True
        go.recovery_epoch, go.recovery_check = s.runner.machine.turns_proof.epoch, lambda: None
        go.recovery_deadline = lambda: time.monotonic() + 60.0
    if asked == "resume_motion":

        def resume(cone=None):
            raise error

        s.runner.machine.resume_motion = resume
    else:
        s.runner.machine.client.answers[asked] = [Answer(error)]
    with pytest.raises(ValueError if error is NO else LinkError, match=str(error)):
        live.drive(1, go)
    for _ in range(5):
        s.runner.orders.step()
    assert s.runner.machine.client.sent == sent and isinstance(s.host.mode, Hold)
    what = "motion" if asked == "resume_motion" else "trajectory"
    assert [r for r in rows if r[0] != "hold"] == [
        (f"{what}_{'refused' if error is NO else 'unanswered'}", {"why": str(error)})
    ]
    if asked == "start_recovery":  # (whether the daemon played it is not known: the proof is used up)
        assert s.runner.machine.turns_proof.proven is False
    if asked.startswith("start_"):  # (it had gone in: it ended, and not where a move stops short, #1525)
        verdict = realmove.ended(s, go)
        assert verdict["outcome"] == "dropped" and str(error) in verdict["why"]


def test_a_stream_names_the_cone_it_is_certified_for_once_and_one_without_names_none(live):
    cones: list = []
    live.session.runner.machine.resume_motion = cones.append
    cone = object()
    for mode in (SimpleNamespace(label="balance", cone=cone), SimpleNamespace(label="stream")):
        mode.pose = lambda t, host: np.zeros(6)
        live.drive(1, mode)
        for _ in range(3):
            live.session.runner.orders.step()
    assert cones == [cone, None]
