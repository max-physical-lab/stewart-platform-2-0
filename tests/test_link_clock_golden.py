"""The host's link clock and the daemon's reader agree on rtcore/testdata/link_clock_golden.json (#1278).

Python is the reference: the expected values are what host/link/linkio.py `Clock.now` returns for each case, and this test keeps them
so. The Rust test (rtcore/crates/sp2-daemon/tests/link_clock_golden.rs) checks the daemon's reader against the same file, so a change
on either side that breaks the agreement fails one of the two. The base test pins CPython's
`time.monotonic()` to CLOCK_UPTIME_RAW on macOS and CLOCK_MONOTONIC elsewhere; the Rust test `the_monotonic_base_is_the_clock_cpython_reads` pins the daemon's `monotonic_s` to the same clock.
"""

from __future__ import annotations

import json
import struct
import sys
import time
from pathlib import Path

import pytest

from host.link.linkio import AHEAD, EMU_HANG, HOLD_MAX, Clock

GOLDEN = Path(__file__).resolve().parents[1] / "rtcore" / "testdata" / "link_clock_golden.json"
if sys.platform == "darwin":
    DAEMON_CLOCK = time.CLOCK_UPTIME_RAW
else:
    DAEMON_CLOCK = time.CLOCK_MONOTONIC


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_the_rule_constants_are_the_golden_ones() -> None:
    assert _golden()["constants"] == {"AHEAD": AHEAD, "EMU_HANG": EMU_HANG, "HOLD_MAX": HOLD_MAX}


@pytest.mark.parametrize("case", _golden()["cases"], ids=lambda c: c["name"])
def test_clock_now_reproduces_the_golden_values(case: dict, tmp_path: Path) -> None:
    path = tmp_path / "clock.bin"
    path.write_bytes(struct.pack("<12d", *case["floats"]))
    box = [0.0]
    clock = Clock(1.0, str(path), mono=lambda: box[0])
    for step in case["steps"]:
        box[0] = step["m"]
        assert clock.now() == pytest.approx(step["now"], abs=1e-12)


def test_the_host_monotonic_is_the_clock_the_daemon_reads() -> None:
    before = time.monotonic()
    daemon = time.clock_gettime(DAEMON_CLOCK)
    after = time.monotonic()
    assert before - 1e-3 <= daemon <= after + 1e-3
