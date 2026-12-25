"""host/safety/accel.py guard_readings against the shared golden vectors (tests/fixtures/accel_guard_vectors.json), which
rtcore/crates/sp2-core/tests/accel_golden.rs drives through the daemon's guard: both must read every sequence the same way
(within the cap, or the same leg over it at the same acceleration)."""

import json
from pathlib import Path

import numpy as np
import pytest

from host.safety.accel import A_LIM, guard_readings

GOLD = json.loads((Path(__file__).parent / "fixtures" / "accel_guard_vectors.json").read_text())


@pytest.mark.parametrize("case", GOLD["cases"], ids=lambda c: c["name"])
def test_accel_guard_matches_the_shared_vectors(case):
    pushes, want = case["pushes"], case["expect"][-1]
    assert len(pushes) == len(case["expect"]) and set(map(str, case["expect"][:-1])) == {"ok"}
    rows = [
        p for k, p in enumerate(pushes) if k == 0 or p[0] > pushes[k - 1][0]
    ]  # (no reading where time does not advance)
    _, a = guard_readings([t for t, _ in rows], np.radians([q for _, q in rows]))
    assert (a if want == "ok" else a[:-1]).max(initial=0.0) <= A_LIM
    if want != "ok":
        trip = want["trip"]
        assert a[-1].max() > A_LIM and int(np.argmax(a[-1])) == trip["leg"]
        assert a[-1][trip["leg"]] == pytest.approx(trip["accel_deg_s2"], rel=1e-9)
