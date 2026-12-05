"""The motion tier's comparison (ident/wiring_motion.py compare) on synthetic analysis values: no emulator, no camera."""

from types import SimpleNamespace

from host.cal import legmap_pose
from ident import wiring_motion as WM

LEGMAP = [1, 2, 3, 4, 5, 6]


def _values(legs, signs=(1,) * 6, margin=legmap_pose.MARGIN_MIN + 5):
    return {"leg_of_address": list(legs), "sign_of_address": list(signs), "margin": margin}


def _failed(lines):
    return {x["name"] for x in lines if not x["ok"]}


def test_the_identity_wiring_passes_every_line():
    lines = WM.compare(_values(range(6)), LEGMAP)
    assert all(x["ok"] for x in lines) and len(lines) == 7, [x["name"] for x in lines]


def test_a_swap_of_two_legs_fails_exactly_those_two_lines_and_names_both_ids():
    lines = WM.compare(_values([1, 0, 2, 3, 4, 5]), LEGMAP)
    assert _failed(lines) == {"leg 0 (ID 1)", "leg 1 (ID 2)"}
    assert "IDs 1 and 2 are swapped" in next(x["wire"] for x in lines if x["name"] == "leg 0 (ID 1)")


def test_a_sign_flip_fails_one_line_and_names_its_id():
    lines = WM.compare(_values(range(6), signs=(1, 1, -1, 1, 1, 1)), LEGMAP)
    assert _failed(lines) == {"leg 2 (ID 3)"}
    assert "ID 3 turns leg 2 the wrong way" in next(x["wire"] for x in lines if x["name"] == "leg 2 (ID 3)")


def test_a_small_margin_is_a_failed_probe_line():
    lines = WM.compare(_values(range(6), margin=0.5), LEGMAP)
    assert _failed(lines) == {"probe margin"}


def test_the_board_in_view_check_is_its_own_line():
    checks = [SimpleNamespace(name="board in view at both poses", value=1, limit="== 2", ok=False, warn=False, note="no board")]
    lines = WM.compare(_values(range(6)), LEGMAP, checks)
    assert "board in view at both poses" in _failed(lines)


def test_no_analysed_legmap_is_one_failing_line():
    lines = WM.compare({}, LEGMAP)
    assert _failed(lines) == {"probe analysed"}


def _no_motion(*failing):
    names = ["link up", "firmware hash", "CONFIG crc", "fault", "encoders still", "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives"]
    names += [f"ID {i + 1} (leg {i})" for i in range(6)] + [f"ID {i + 1} (leg {i}) at landing" for i in range(6)]
    return [{"name": n, "ok": n not in failing, "warn": False, "value": "", "expect": "", "wire": ""} for n in names]


def test_a_swaps_failing_landing_lines_carry_over_and_the_move_proceeds():
    """A swap of two IDs: their drives answer (drive lines pass), their landing lines fail, and so does encoders still. The motion tier
    resolves those: it proceeds, and carries them as warnings."""
    blocking, carried = WM.gate(_no_motion("ID 4 (leg 3) at landing", "ID 5 (leg 4) at landing", "encoders still"))
    assert blocking == []
    assert {x["name"].split(": ", 1)[1] for x in carried} == {"ID 4 (leg 3) at landing", "ID 5 (leg 4) at landing", "encoders still"}
    assert all(x["ok"] and x["warn"] for x in carried)


def test_a_silent_drive_refuses_even_though_its_landing_line_fails():
    blocking, _ = WM.gate(_no_motion("ID 5 (leg 4)", "ID 5 (leg 4) at landing"))
    assert {x["name"] for x in blocking} == {"ID 5 (leg 4)", "ID 5 (leg 4) at landing"}


def test_link_fault_crc_and_bus_lines_refuse():
    for bad in ("link up", "firmware hash", "CONFIG crc", "fault", "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives"):
        blocking, _ = WM.gate(_no_motion(bad))
        assert [x["name"] for x in blocking] == [bad], bad
