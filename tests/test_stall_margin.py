"""0x9D's stall threshold against the host's motor-speed cap (stage 2 audit, A13).

With F5 acc = 0 the reference jumps to the target every host tick and the shaft follows at the speed loop's
bandwidth: at a steady motor speed ω it trails by ω/KP, plus half a host step (the reference moves ω/rate
per tick, the shaft sits mid-band). The drive trips (disables, the platform falls) when that stays past
STALL_ERR for STALL_TIME. The rule (servo42d-model §6, L6): STALL_ERR ≥ 3× the normal largest lag."""

import math

import pytest

from balance.servo import RPM, load
from host.delivery import RATE
from host.fwboot import STALL_ERR
from host.machine import RPM_MAX


def steady_lag(rpm: float) -> float:
    """rad: the shaft's lag behind the reference at a steady motor speed, acc 0, the host at RATE."""
    return rpm * RPM * (1 / load()[0]["kp"] + 1 / (2 * RATE))


@pytest.mark.xfail(strict=True, reason="A13: STALL_ERR (23°) is inside the lag at the 2500 RPM cap (43°, 128° "
                   "wanted): derive STALL_ERR from the cap or lower the cap — the user's decision; flip this "
                   "to a plain test then")
def test_the_stall_threshold_is_three_times_the_largest_lag_at_the_speed_cap():
    assert 3 * steady_lag(RPM_MAX) <= STALL_ERR, math.degrees(3 * steady_lag(RPM_MAX))
