"""host/safety/supplywant.py: what was last asked of the motor supply, and when an ON is owed (#912)."""

from __future__ import annotations

import json

import pytest

from host.machine import motorsupply
from host.safety.supplywant import RESTORES_MAX, WINDOW_S, SupplyWant


def _owed(want: SupplyWant, t: float) -> bool:
    """The supply read off from `t` through the off-dwell: is an ON owed at its end?"""
    want.due("off", t)
    return want.due("off", t + motorsupply.DWELL_S)


def test_an_on_is_owed_only_after_the_dwell_and_only_while_on_was_asked_last(tmp_path):
    want = SupplyWant(tmp_path / "motor_supply.json")
    want.ask("on")
    assert (
        not want.due("off", 10.0)
        and not want.due("off", 10.0 + motorsupply.DWELL_S - 0.01)
        and want.due("off", 10.0 + motorsupply.DWELL_S)
    )
    assert not want.due("on", 20.0) and not want.due(None, 21.0)
    want.ask("off")
    assert not _owed(want, 30.0)


def test_what_was_asked_outlives_the_hub(tmp_path):
    path = tmp_path / "motor_supply.json"
    SupplyWant(path).ask("on")
    assert _owed(SupplyWant(path), 0.0)
    path.write_text("half a file")
    assert not _owed(SupplyWant(path), 0.0)


def test_a_machine_with_no_record_is_fed_and_a_deliberate_off_still_wins(tmp_path):
    path = tmp_path / "motor_supply.json"
    assert _owed(SupplyWant(path), 0.0)
    SupplyWant(path).ask("off")
    assert not _owed(SupplyWant(path), 0.0)


def test_a_record_whose_directory_is_gone_is_unreadable_not_absent(tmp_path):
    """A volume not mounted, or a state link that points nowhere, hides a deliberate off: the drives are not fed on it."""
    state = tmp_path / "state"
    state.symlink_to(tmp_path / "not-mounted")
    for path in (tmp_path / "gone" / "motor_supply.json", state / "motor_supply.json"):
        assert not _owed(SupplyWant(path), 0.0)
    (tmp_path / "not-mounted").mkdir()
    assert _owed(SupplyWant(state / "motor_supply.json"), 0.0)  # (there, and with no record: a first start)


@pytest.mark.parametrize(
    ("record", "then"),
    [
        (None, "switches the motor supply on again"),
        ("on", "on again"),
        ("off", "does not switch"),
        ("gone", "does not"),
    ],
)
def test_an_ask_that_could_not_be_saved_says_what_the_next_start_does(tmp_path, record, then):
    path = tmp_path / "state" / "motor_supply.json"
    if record != "gone":
        path.parent.mkdir()
    if record in ("on", "off"):
        path.write_text(json.dumps({"want": record}))
    said = SupplyWant(path).unsaved("off", OSError("disk full"))
    assert "motor off was not saved (disk full)" in said and then in said


def test_a_supply_that_keeps_going_off_is_left_off_until_asked_again(tmp_path):
    want = SupplyWant(tmp_path / "motor_supply.json")
    want.ask("on")
    step = 2 * motorsupply.DWELL_S
    assert [_owed(want, step * i) for i in range(RESTORES_MAX + 2)] == [True] * RESTORES_MAX + [False, False]
    want.ask("on")
    assert _owed(want, step * (RESTORES_MAX + 3))
    assert [_owed(want, 1000.0 + (WINDOW_S + 1) * i) for i in range(RESTORES_MAX + 2)] == [True] * (
        RESTORES_MAX + 2
    )  # (slow ones are not a loop)


def test_a_dwell_waited_out_is_said_once_not_at_every_look(tmp_path, caplog):
    want = SupplyWant(tmp_path / "motor_supply.json")
    for look in range(int(motorsupply.DWELL_S * 10)):
        assert not want.due("off", look / 10)
        want.note(want.why, look / 10)
    assert len([r for r in caplog.records if "is not switched on yet" in r.getMessage()]) == 1
