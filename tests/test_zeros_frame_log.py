"""The zeros state reaches the page (frame.host.zeros) and the link log (the origin event names who asked a re-zero)."""

from typing import Any, cast

import numpy as np

from host.session import machsel
from host.calrun import rezero
from host.cal.calstore import origin_of
from host.calrun.rezero import TURN
from host.rules import zeros
from host.served import realframe, reallive
from tests.calfixtures import seed_cal
from tests.emufix import crude_session


def test_frame_host_carries_the_zeros_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        s.clock.sleep(5.0)
        live = reallive.RealLive(cast(Any, s), machsel.parse("emu"), {}, lambda m: None, None, 1.0)
        s.machine.zeros_unverified = "zeros rev 3 unverified: a still is needed"
        unconfirmed = {
            "stage": "unconfirmed",
            "next": "cal vision-apply",
            "unverified": True,
            "reason": "zeros rev 3 unverified: a still is needed",
            "injected": False,
        }
        assert realframe.frame(live)["host"]["zeros"] == unconfirmed
        zeros.prove_turns_unless_ended(s.machine, True, zeros.turns_epoch(s.machine))
        assert realframe.frame(live)["host"]["zeros"] == {
            **unconfirmed,
            "stage": "whole_turns",
            "next": "enable, move --target home, stop, then cal vision-apply",
        }
        s.machine.zeros_unverified = None
        assert realframe.frame(live)["host"]["zeros"] == {
            "stage": "home_verified",
            "next": None,
            "unverified": False,
            "reason": None,
            "injected": False,
        }
    finally:
        s.close()


def test_the_link_logs_the_origin_with_its_source_who_and_client(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        s.clock.sleep(5.0)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        asked = origin_of("vision", verb="calrun.vision.apply", who="alice", client="page #2")
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0], origin=asked)
        ev = s.machine.log.events("origin")
        assert ev, "the ORIGIN is in the link log"
        assert ev[-1]["source"] == "vision" and ev[-1]["verb"] == "calrun.vision.apply"
        assert ev[-1]["who"] == "alice" and ev[-1]["client"] == "page #2"
    finally:
        s.close()
