"""The twin build's code version, its term in the provenance record (source/provenance.py "build", twin/build.py).

The build's inputs (the STEPs, materials) are content-hashed, but the code that turns them into the MJCF is not: a judge that compared
the code hash would throw the build away on every comment. VERSION is that code's term instead, as SEARCH is the motion space's
(space/space.py) and host/machine/timing.py VERSION is the delivery's: tests/test_build_version.py pins (VERSION, the fingerprint of
twin/build.py's import closure), so an edit there fails until its author bumps VERSION (the built model changes: rebuild) or re-pins
it (it does not). Issue #336: a proxy rule change (4bdd40a5) changed the built model and the assets still read fresh.

Imports nothing heavy: the real hub's judge reads it (assets/assetsfresh.py).
"""

from __future__ import annotations

VERSION = 6  # 2: the rig JSON's `imu` section (twin/imu.py), read by the emulated IMU (host/emu/espwire.py): older builds lack it.
# 3: model GLB's normals are normalized int8 (twin/glb.py quantize_normals, 12-07 21:45): a GLB written before it is a stale product that
# the build record of VERSION 2 still read as fresh (#488). The display GLB (twin/display.py) is made from this one.
# 4: the rig JSON's platform zero placement is `platform.zero_placement` (was `home`, #696; #795): assets built before it lack the key.
# 5: the rig JSON no longer carries the old `platform.home` (#696 step 2): assets built at 4 carry both keys, and zero_placement_of refuses a
# rig with only `home`; the judge must call the 4-built assets stale too.
# 6: the rig JSON's legs[i].motor_id is i + 1 (ADR-0009, #906): assets built at 5 carry null, which the bench's wiring check never read.


def build_terms() -> dict[str, int]:
    """The build's terms now: its code version."""
    return {"version": VERSION}
