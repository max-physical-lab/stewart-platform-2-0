"""The F5 speed ceiling is one number shared with rtcore: tests/fixtures/f5_limits.json. The host's F5_RPM_MAX is pinned
to it here, and sp2-core's V_MAX_RAD_S is pinned to it in safety/turnjump.rs."""

import json
from pathlib import Path

from hwc.motor.emu.servo import F5_RPM_MAX

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "f5_limits.json"


def test_f5_rpm_max_is_the_shared_fixture_value():
    assert F5_RPM_MAX == json.loads(FIXTURE.read_text())["f5_rpm_max"]
