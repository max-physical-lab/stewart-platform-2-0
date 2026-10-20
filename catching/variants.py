"""What the host is in a frontier run (catching/frontier.py): today's planner, the improved ones,
and the ablations that relax one limit each (to find what binds the frontier).

A variant is built in each trial's process (a factory): an ablation patches the planner's limits
there (every trial of a run is the same variant, so the patch holds for the process's life). An
ablation relaxes what the host plans with, not the machine: the plant's drives, walls and camera
stay as they are, so a gain shows the limit binds the planner (speed: V(z) at the host's full F5
cap instead of SPEED_SHARE of it; acc: A_PLAN doubled; walls: the plans' z range opened to the
6-D extents' z; camera: latency 1 ms, noise 0.05 px, which is the sensor itself). The sensing ladder
(ext3 … ext3_listed: the plate-rim cameras, docs/hardware/extcam.md; oracle: the release told) runs with
catching/frontier.py --level-scale 0 for its "level known" rung.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from typing import Callable

from balance.sensor import CameraSpec
from host.catch import Catch, CatchSpec
from host.flight import FlightSpec


@dataclass(frozen=True)
class Variant:
    spec: CatchSpec = field(default_factory=CatchSpec)
    flight: FlightSpec = field(default_factory=FlightSpec)
    camera: Callable[[CameraSpec], CameraSpec] = lambda c: c  # the drawn camera -> the trial's
    catch: type = Catch  # the host's Catch mode
    ext: object = None  # balance/exttrack.py ExtOpt: the plate-rim cameras feed the flight filter (None: the camera alone)
    told: bool | str = False  # the oracle: the host is told the release state (catching/trial.py run)
    belief: str = "command"  # the host's plate-pose belief (host/host.py BELIEFS: "lagged" = where the plate is)


def today() -> Variant:
    return Variant()


class BlendCatch(Catch):
    """Today's Catch with Balance's first pose blended in at the hand-off (host/catch.py BLEND), not a step."""

    def _hand_off(self, t: float, host, est: dict) -> None:
        super()._hand_off(t, host, est)
        self.blend = (t, host.setpoint.copy())


def today_blend() -> Variant:
    return Variant(catch=BlendCatch)


def intercept() -> Variant:
    from .intercept import InterceptCatch
    return Variant(catch=InterceptCatch)


def speed() -> Variant:
    from host.machine import RPM_MAX

    from . import oracle, plan
    from .machine import heave_table
    full = partial(heave_table, RPM_MAX)
    oracle.heave_table = plan.heave_table = full
    return Variant()


def acc() -> Variant:
    from . import oracle, plan
    oracle.A_PLAN = plan.A_PLAN = 60000.0  # twice catching/oracle.py's (set, not scaled: once per trial)
    return Variant()


def acc_half() -> Variant:
    from . import oracle, plan
    oracle.A_PLAN = plan.A_PLAN = 15000.0  # half of catching/oracle.py's: gentler plans, less for the drives to saturate on
    return Variant()


def acc_quarter() -> Variant:
    from . import oracle, plan
    oracle.A_PLAN = plan.A_PLAN = 7500.0  # a quarter of catching/oracle.py's: does gentler still pay under steer?
    return Variant()


def speed_low() -> Variant:
    from host.machine import RPM_MAX

    from . import oracle, plan
    from .machine import heave_table
    oracle.heave_table = plan.heave_table = partial(heave_table, 0.6 * RPM_MAX)  # SPEED_SHARE 0.8 → 0.6
    return Variant()


def walls() -> Variant:
    from . import oracle, plan
    from .machine import extent
    lo, hi = extent("z")
    oracle.z_range = plan.z_range = lambda: (lo, hi)
    return Variant()


def camera() -> Variant:
    return Variant(camera=lambda c: CameraSpec(fps=c.fps, latency=1e-3, noise_px=0.05, noise_d_px=0.05))


def sensing(rig: str) -> Callable[[], Variant]:
    """Today's planner fed by the plate-rim cameras (docs/hardware/extcam.md presets) as well as its own."""
    def make() -> Variant:
        from balance.exttrack import ExtOpt
        return Variant(ext=ExtOpt(rig=rig))
    return make


def oracle_() -> Variant:
    return Variant(told=True)  # the release's exact state at once (Catch.expect), the cameras still correcting it


def gentle(base: str, patch: Callable[[], Variant]) -> Callable[[], Variant]:
    """A variant with an ablation's planner limits patched in first (acc_half, speed_low: less to saturate on)."""
    def make() -> Variant:
        patch()
        return VARIANTS[base]()
    return make


def lagged(base: str) -> Callable[[], Variant]:
    """A variant with the host believing the lagged plate pose (host/host.py pose_at "lagged")."""
    def make() -> Variant:
        return replace(VARIANTS[base](), belief="lagged")
    return make


def waiting(z: float, kind: str) -> Callable[[], Variant]:
    """Today's planner waiting at pose z (the lateral reach and V(z) grow below 85: catching/lateral.py):
    as it is ("wait"), with the intercept slide, or with the slide and the steering tilt."""
    def make() -> Variant:
        if kind == "steer":
            from .steer import SteerCatch
            return Variant(spec=CatchSpec(z_wait=z), catch=SteerCatch)
        return Variant(spec=CatchSpec(z_wait=z), catch=(intercept() if kind == "intercept" else today()).catch)
    return make


VARIANTS: dict[str, Callable[[], Variant]] = {"today": today, "today_blend": today_blend, "intercept": intercept, "speed": speed,
                                               "acc": acc, "acc_half": acc_half, "acc_quarter": acc_quarter, "speed_low": speed_low, "walls": walls, "camera": camera,
                                               **{r: sensing(r) for r in ("ext3", "ext3_fast", "ext3_ideal", "ext3_best",
                                                                          "ext3_listed", "ext3_fish160", "ext3_fish180")}, "oracle": oracle_,
                                               **{f"{b}_{g.__name__}": gentle(b, g) for b in ("steer25", "today_blend")
                                                  for g in (acc_half, acc_quarter, speed_low)},
                                               **{f"{b}_lagged": lagged(b) for b in ("today", "steer25_acc_half")},
                                               **{f"{k}{z}": waiting(float(z), k) for z in (10, 25, 40, 60)
                                                  for k in ("wait", "intercept", "steer")}}
