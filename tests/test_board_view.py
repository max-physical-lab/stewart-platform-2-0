"""cal.status's `board` (host/camera/visioncal.py board_view): whether the camera sees the board now, read off the vision stream's latest detection.
Pure: the live and its stream are stand-ins, no camera is opened (agentbench round 2: no verb said whether the board is placed)."""

import time
from types import SimpleNamespace

from host.camera import visioncal
from host.cal.stills import MIN_IDS


def live_with(sighting) -> SimpleNamespace:
    stream = SimpleNamespace(sighting=sighting)
    return SimpleNamespace(vision=SimpleNamespace(stream=stream))


def test_no_camera_and_no_detection_say_so_and_claim_nothing() -> None:
    assert visioncal.board_view(SimpleNamespace(vision=None))["in_view"] is None
    got = visioncal.board_view(live_with(None))
    assert got["in_view"] is None and got["need"] == MIN_IDS and "no detection" in got["why"]


def test_a_fresh_detection_with_enough_corners_is_the_board_in_view() -> None:
    got = visioncal.board_view(live_with({"mono": time.monotonic(), "corners": MIN_IDS}))
    assert got["in_view"] is True and got["corners"] == MIN_IDS and got["why"] is None


def test_too_few_corners_is_not_in_view() -> None:
    got = visioncal.board_view(live_with({"mono": time.monotonic(), "corners": MIN_IDS - 1}))
    assert got["in_view"] is False and got["corners"] == MIN_IDS - 1


def test_a_stale_detection_is_not_the_board_in_view_now() -> None:
    old = time.monotonic() - (visioncal.BOARD_FRESH_S + 5.0)
    got = visioncal.board_view(live_with({"mono": old, "corners": MIN_IDS + 4}))
    assert got["in_view"] is False and got["age_s"] > visioncal.BOARD_FRESH_S and "old" in got["why"]
