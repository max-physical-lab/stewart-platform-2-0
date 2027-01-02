"""An Enable proves that every leg follows before the machine is on (#341, firmware/g474/core/fw_prove.c), over the emulated machine: a drive that
comes up with one phase only (hwc/motor/emu/drive.py `phase_off`) follows a fast move and sticks in a slow one. Without the check it is found later,
in a slow move, as a follow fault. Link seconds."""

import json
import re

import numpy as np
import pytest

from host.served import sessionopen
from core.paths import ASSETS, ROOT
from host.base.machines import const
from host.contract.verbtable import VERBS
from host.safety.boardstate import STATES
from host.session import machsel
from kin.crank import CrankIK
from tests.emufix import SCALE, powered, wait_booted

LEG = 4


@pytest.fixture
def cold():
    s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, emu=powered({"seed": 3}), prepare=False)
    wait_booted(s)
    yield s
    s.close()


def _enable(s, one_phase: int) -> tuple[np.ndarray, list[tuple[float, np.ndarray]], list[int]]:
    """Enable with LEG coming up with one phase `one_phase` times: where the cranks stood (deg), (link s since the command, cranks) to the end, and
    the legs whose drive went from on to off on the way, in order: those the board enabled again."""
    q0, track, again, was, taken = np.degrees(s.status().q), [], [], None, False
    if one_phase:
        s.emulator.command(f"fault {LEG} one_phase {one_phase}")
    t0 = s.clock.now()
    s.drive_power("enable")
    while s.clock.now() - t0 < 20.0:
        st = s.status()
        track.append((s.clock.now() - t0, np.degrees(st.q)))
        again += [i for i, d in enumerate(st.drives) if was and was[i] == "on" and d == "off"]
        was = st.drives
        taken |= st.state == "enabling"  # (a fault read before that is the last Enable's)
        if taken and st.state != "enabling":
            break
        s.clock.sleep(0.01)
    return q0, track, again


def test_a_sound_machine_moves_by_the_stroke_and_comes_back(cold):
    q0, track, again = _enable(cold, 0)
    assert cold.status().state == "on", cold.status()
    far = np.max([np.abs(q - q0) for _, q in track], axis=0)
    assert (np.abs(far - const("PROVE_DEG")) < 0.15).all(), far
    assert np.abs(track[-1][1] - q0).max() < 0.15
    assert track[-1][0] < const("PROVE_T") + 1.0 and again == []


def test_a_leg_that_comes_up_with_one_phase_is_enabled_again_and_the_machine_is_on(cold):
    q0, track, again = _enable(cold, 1)
    assert cold.status().state == "on", cold.status()
    assert np.abs(track[-1][1] - q0).max() < 0.15
    assert again == [LEG]


def test_a_leg_that_never_comes_up_right_ends_the_enable_in_a_fault_that_names_it(cold):
    tries = int(const("PROVE_TRIES"))
    _, _, again = _enable(cold, 1 + tries)
    st = cold.status()
    assert st.state == "fault" and st.fault and f"leg {LEG}: drive does not follow the check stroke" in st.fault, st
    assert f"a drive was enabled again {tries} times" in st.fault and again == [LEG] * tries
    assert set(st.drives) == {"on"}  # held, not let go
    assert "Release, then Enable" in STATES["fault"]["means"]  # (the way on when Enable alone ends here again)
    moved = 1.0
    while moved > 1e-4:  # (an Enable is refused while the platform still comes to rest)
        q = cold.status().q
        cold.clock.sleep(0.1)
        moved = np.abs(cold.status().q - q).max()
    _enable(cold, 0)  # the next Enable starts at that leg, and it comes up right
    assert cold.status().state == "on", cold.status()


def test_the_words_say_how_far_the_plate_goes():
    """The CLI's help, the state's meaning and the page's Enable name the distance in mm: the most the stroke moves the plate, at pose 0."""
    ik = CrankIK(json.loads((ASSETS / "rig.json").read_text()))
    q = np.radians(const("PROVE_DEG")) * np.array([1, -1, 1, -1, 1, -1])
    far = round(max(abs(ik.forward(way * q)[2]) for way in (1, -1)))
    said = [
        next(v.summary for v in VERBS if v.name == "power.enable"),
        STATES["enabling"]["means"],
        (ROOT / "web/control/power/rig.js").read_text(),
    ]
    assert [set(re.findall(r"(\d+) mm", x)) for x in said] == [{str(far)}] * 3, far
