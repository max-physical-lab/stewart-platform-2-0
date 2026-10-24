"""What the host is in a frontier run (catching/frontier.py): the Catch the live host runs (`default`: host/automodes.py,
catching/steer.py), and the sensing ladder on it (docs/hardware/extcam.md): ext3 … ext3_fish180 the plate-rim cameras
feeding its flight filter, `oracle` the release told. The ladder's "level known" rung is catching/frontier.py
--level-scale 0.

A variant is built in each trial's process (a factory). The planners and options that lost their paired A/B were
deleted with their code; docs/catching-frontier.md lists them and their numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .steer import SteerCatch


@dataclass(frozen=True)
class Variant:
    catch: type = SteerCatch  # the host's Catch mode
    ext: object = None  # balance/exttrack.py ExtOpt: the plate-rim cameras feed the flight filter (None: the camera alone)
    told: bool | str = False  # the oracle: the host is told the release state (catching/trial.py run)


def default() -> Variant:
    """The live host's Catch: SteerCatch behind the runtime shield and the drives' feasibility filter (rl/catchfilter.py)."""
    from rl.catchfilter import filtered_catch

    return Variant(catch=filtered_catch())


def raw() -> Variant:
    """SteerCatch alone: its commands past the F5 speed field (4–5 krpm on a 2.5 krpm cap) count as lost, as before the filter."""
    return Variant()


def sensing(rig: str) -> Callable[[], Variant]:
    """The Catch fed by the plate-rim cameras (docs/hardware/extcam.md presets) as well as its own."""
    def make() -> Variant:
        from balance.exttrack import ExtOpt
        return Variant(ext=ExtOpt(rig=rig))
    return make


def oracle_() -> Variant:
    return Variant(told=True)  # the release's exact state at once (Catch.expect), the cameras still correcting it


VARIANTS: dict[str, Callable[[], Variant]] = {
    "default": default, "raw": raw, "oracle": oracle_,
    **{r: sensing(r) for r in ("ext3", "ext3_fast", "ext3_ideal", "ext3_best", "ext3_listed", "ext3_fish160", "ext3_fish180")}}
