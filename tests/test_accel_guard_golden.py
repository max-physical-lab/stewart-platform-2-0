"""host/safety/accel.py AccelGuard against the shared golden vectors (tests/fixtures/accel_guard_vectors.json), which
rtcore/crates/sp2-core/tests/accel_golden.rs drives through the Rust guard: the two implementations must read every
sequence the same way (ok, or the same leg tripping at the same acceleration)."""

import json
from pathlib import Path

import numpy as np
import pytest

from host.safety.accel import AccelGuard, GuardTrip

GOLD = json.loads((Path(__file__).parent / "fixtures" / "accel_guard_vectors.json").read_text())


@pytest.mark.parametrize("case", GOLD["cases"], ids=lambda c: c["name"])
def test_accel_guard_matches_the_shared_vectors(case):
    guard = AccelGuard()
    assert len(case["pushes"]) == len(case["expect"])
    for (t, q_deg), want in zip(case["pushes"], case["expect"], strict=True):
        if want == "ok":
            guard.push(t, np.radians(np.array(q_deg, float)))  # no GuardTrip
        else:
            with pytest.raises(GuardTrip):
                guard.push(t, np.radians(np.array(q_deg, float)))
            trip = want["trip"]
            assert guard.a is not None
            assert int(np.argmax(guard.a)) == trip["leg"]
            assert guard.a[trip["leg"]] == pytest.approx(trip["accel_deg_s2"], rel=1e-9)
