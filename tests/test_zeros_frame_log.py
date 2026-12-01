"""The zeros state reaches the page (frame.host.zeros) and the link log (the origin event names who asked a re-zero)."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.session import machsel
from host.calrun import rezero
from host.cal.calstore import origin_of
from host.calrun.rezero import TURN
from host.served import realframe, reallive
from host.served.realsession import Session
from tests.calfixtures import seed_cal


def _session():
    return Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)


def test_frame_host_carries_the_zeros_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = _session()
    try:
        s.clock.sleep(5.0)
        live = reallive.RealLive(cast(Any, s), cast(Any, SimpleNamespace(kind="emu")), {}, lambda m: None, None, 1.0)
        s.machine.zeros_unverified = "zeros rev 3 unverified: a still is needed"
        assert realframe.frame(live)["host"]["zeros"] == {"unverified": True, "reason": "zeros rev 3 unverified: a still is needed"}
        s.machine.zeros_unverified = None
        assert realframe.frame(live)["host"]["zeros"] == {"unverified": False, "reason": None}
    finally:
        s.close()


def test_the_link_logs_the_origin_with_its_source_who_and_client(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = _session()
    try:
        s.clock.sleep(5.0)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        asked = origin_of("manual", verb="calrun.zero.apply", who="alice", client="page #2")
        rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0], origin=asked)
        ev = s.machine.log.events("origin")
        assert ev, "the ORIGIN is in the link log"
        assert ev[-1]["source"] == "manual" and ev[-1]["verb"] == "calrun.zero.apply"
        assert ev[-1]["who"] == "alice" and ev[-1]["client"] == "page #2"
    finally:
        s.close()
