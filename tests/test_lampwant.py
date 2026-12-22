"""host/safety/lampwant.py: what was last asked of the lamp (#1781), under the motor supply's record rule
(host/safety/supplywant.py): no record in an existing state dir is the default (the supply: `on`; the lamp:
1.0, the level the camera needs); a record that cannot be read is unknown, and nothing is restored -- for the
supply because it may have been a deliberate off, here because it may have been a deliberate 0."""

from __future__ import annotations

import json

import pytest

from host.safety.lampwant import LampWant


def test_a_level_is_owed_only_when_the_board_reads_another(tmp_path):
    want = LampWant(tmp_path / "lamp.json")
    want.ask(0.5)
    assert want.due(0.0) and want.due(1.0) and not want.due(0.5)
    want.ask(0.0)
    assert not want.due(0.0)  # (asked 0 stays 0: a reset board reads 0, and 0 is what was asked)
    assert want.due(0.5)


def test_what_was_asked_outlives_the_hub(tmp_path):
    path = tmp_path / "lamp.json"
    LampWant(path).ask(0.25)
    assert LampWant(path).want == 0.25
    path.write_text("half a file")
    assert LampWant(path).want is None  # (unreadable: the supply's rule -- restore nothing)


def test_a_machine_with_no_record_wants_the_level_the_camera_needs(tmp_path):
    path = tmp_path / "lamp.json"
    assert LampWant(path).want == 1.0
    assert LampWant(path).due(0.0)
    LampWant(path).ask(0.0)
    assert not LampWant(path).due(0.0)


def test_a_record_whose_directory_is_gone_is_unreadable_not_absent(tmp_path):
    """A volume not mounted hides a deliberate 0: the lamp is not sent on by itself."""
    state = tmp_path / "state"
    state.symlink_to(tmp_path / "not-mounted")
    for path in (tmp_path / "gone" / "lamp.json", state / "lamp.json"):
        assert LampWant(path).want is None and not LampWant(path).due(0.0)
    (tmp_path / "not-mounted").mkdir()
    assert LampWant(state / "lamp.json").want == 1.0  # (there, and with no record: a first start)


@pytest.mark.parametrize(
    "record",
    ['{"level": 2}', '{"level": -0.5}', '{"level": "full"}', '{"want": 0.5}', "half a file", "[0.5]"],
)
def test_a_record_that_is_not_a_level_is_unreadable(tmp_path, record):
    path = tmp_path / "lamp.json"
    path.write_text(record)
    assert LampWant(path).want is None and not LampWant(path).due(0.0)


@pytest.mark.parametrize(
    ("record", "then"),
    [
        (None, "sends light 1 again"),
        (0.5, "sends light 0.5 again"),
        (0.0, "sends light 0 again"),
        ("gone", "does not send"),
        ("half", "does not send"),
    ],
)
def test_an_ask_that_could_not_be_saved_says_what_the_next_start_does(tmp_path, record, then):
    path = tmp_path / "state" / "lamp.json"
    if record != "gone":
        path.parent.mkdir()
    if isinstance(record, float):
        path.write_text(json.dumps({"level": record}))
    elif record == "half":
        path.write_text("half a file")
    said = LampWant(path).unsaved(0.0, OSError("disk full"))
    assert "light 0 was not saved (disk full)" in said and then in said


def test_a_level_on_the_way_is_wanted_now_and_not_written(tmp_path):
    """A slider passes tens of levels a second: the restore must not pull the lamp back to the one before the drag, and the file waits for where it stops."""
    path = tmp_path / "lamp.json"
    want = LampWant(path)
    want.ask(0.5)
    want.ask(0.7, keep=False)
    assert not want.due(0.7) and want.due(0.5)
    assert LampWant(path).want == 0.5
    want.ask(0.8)
    assert LampWant(path).want == 0.8
