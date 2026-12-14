"""host/safety/supplywant.py: what was last asked of the motor supply, and when an ON is owed (#912)."""

from __future__ import annotations

from host.machine import mpwr
from host.safety.supplywant import RESTORES_MAX, WINDOW_S, SupplyWant


def _owed(want: SupplyWant, t: float) -> bool:
    """The supply read off from `t` through the off-dwell: is an ON owed at its end?"""
    want.due("off", t)
    return want.due("off", t + mpwr.DWELL_S)


def test_an_on_is_owed_only_after_the_dwell_and_only_while_on_was_asked_last(tmp_path):
    want = SupplyWant(tmp_path / "motor_supply.json")
    assert not _owed(want, 0.0)  # nothing was asked
    want.ask("on")
    assert not want.due("off", 10.0) and not want.due("off", 10.0 + mpwr.DWELL_S - 0.01) and want.due("off", 10.0 + mpwr.DWELL_S)
    assert not want.due("on", 20.0) and not want.due(None, 21.0)
    want.ask("off")
    assert not _owed(want, 30.0)


def test_what_was_asked_outlives_the_hub(tmp_path):
    path = tmp_path / "motor_supply.json"
    SupplyWant(path).ask("on")
    assert _owed(SupplyWant(path), 0.0)
    path.write_text("half a file")
    assert not _owed(SupplyWant(path), 0.0)


def test_a_machine_never_asked_is_fed_only_where_its_session_says_so_and_a_deliberate_off_still_wins(tmp_path):
    path = tmp_path / "motor_supply.emu.json"
    assert _owed(SupplyWant(path, unasked="on"), 0.0)  # (an emulated machine, new at each hub start)
    SupplyWant(path).ask("off")
    assert not _owed(SupplyWant(path, unasked="on"), 0.0)


def test_a_supply_that_keeps_going_off_is_left_off_until_asked_again(tmp_path):
    want = SupplyWant(tmp_path / "motor_supply.json")
    want.ask("on")
    step = 2 * mpwr.DWELL_S
    assert [_owed(want, step * i) for i in range(RESTORES_MAX + 2)] == [True] * RESTORES_MAX + [False, False]
    want.ask("on")
    assert _owed(want, step * (RESTORES_MAX + 3))
    assert [_owed(want, 1000.0 + (WINDOW_S + 1) * i) for i in range(RESTORES_MAX + 2)] == [True] * (RESTORES_MAX + 2)  # (slow ones are not a loop)
