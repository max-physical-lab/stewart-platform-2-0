"""The platform's argument types beside the shared ones (hwc.client.argtypes): a pose, a value for each leg."""

from __future__ import annotations

from typing import Any

from hwc.client import argtypes as shared
from hwc.client.argtypes import floats, per_axis

ma6 = per_axis(6, int, "leg")


def pose_target(text: str) -> list[float] | str:
    """The hub supplies the pose for the named home target."""
    return text if text == "home" else floats(6)(text)


TYPES: dict[str, Any] = {**shared.TYPES, "pose": floats(6), "deg6": floats(6), "ma6": ma6, "xy": floats(2)}
