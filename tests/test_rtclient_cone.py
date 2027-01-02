"""The certified tilt cone a new motion names (#1888), from the host's TiltCone through the real sp2-daemon: a cone is taken, what is none refused."""

from __future__ import annotations

import numpy as np
import pytest

from core.rig import rig_of
from host.link.calmodel import IDENTITY
from hwc.motor.conn import RtRpcRefused
from host.rtclient.machine import RtMachine
from host.rtclient.machine import resume_params
from kin.crank import CrankIK
from kin.tilt import TiltCone
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until
from hwc.motor.linkvocab import config_crc
from host.base.machines import QOK_ALL


def test_the_cone_is_told_as_it_is_certified() -> None:
    at = [1.0, 2.0, 30.0]
    cone = TiltCone(np.array([*at, 0, 0, 0]), np.array([3.0, 4.0, 94.925]), 21.2)
    told = {"home": at, "pivot": [3.0, 4.0, 94.925], "cap_deg": 21.2}
    assert resume_params(cone) == {"cone": told} and resume_params(None) is None


def test_the_daemon_takes_a_new_motion_s_cone_and_refuses_what_is_none() -> None:
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3
        ).open()
        try:
            assert wait_until(lambda: machine.qok == QOK_ALL, 3.0), "no STATUS from the board"
            pivot = np.array([0.0, 0.0, 95.0])
            machine.resume_motion(TiltCone(np.zeros(6), pivot, 20.0))
            machine.resume_motion()
            with pytest.raises(RtRpcRefused, match="cone"):
                machine.resume_motion(TiltCone(np.zeros(6), pivot, 95.0))
        finally:
            machine.close()
    finally:
        board.close()
