"""The twin build's code version, its term in the provenance record (source/provenance.py "build", twin/build.py).

The build's inputs (the STEPs, materials) are content-hashed, but the code that turns them into the MJCF is not: a judge that compared
the code hash would throw the build away on every comment. VERSION is that code's term instead, as SEARCH is the motion space's
(space/space.py) and host/machine/timing.py VERSION is the delivery's: tests/test_build_version.py pins (VERSION, the fingerprint of
twin/build.py's import closure), so an edit there fails until its author bumps VERSION (the built model changes: rebuild) or re-pins
it (it does not). Issue #336: a proxy rule change (4bdd40a5) changed the built model and the assets still read fresh.

Imports nothing heavy: the real hub's judge reads it (source/assetsfresh.py).
"""

from __future__ import annotations

VERSION = 2  # 2: the rig JSON's `imu` section (twin/imu.py), read by the emulated IMU (host/emu/espwire.py): older builds lack it


def build_terms() -> dict[str, int]:
    """The build's terms now: its code version."""
    return {"version": VERSION}
