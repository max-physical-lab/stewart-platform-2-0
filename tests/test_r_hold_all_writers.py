"""The platform's calibration writers hold the runner lock for bounded publication."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import numpy as np

import pytest

from host.calrun import calwrites
from host.cal.calstore import CalStore
from host.calrun import zerocheck
from host.calrun.zerocheck import pending
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank writers use)
from tests.test_zero_lock_hold import (
    FakeVC,
    make_live,
    platform_trim,
    core_rezero,
    rezero_direct,
    vision_apply,
    emu,  # noqa: F401 (emu: the fixture)
)

from tests.rhold_box import measure, report


def _noop(s, live) -> None:
    pass


def _camera_zero(s, live):
    return calwrites.zero_from_truth(
        s,
        [0],
        np.degrees(s.machine.status().q + s.calib.zero_error).tolist(),
        s.calib.rev,
        10.0,
        None,
        stops=live.stops,
        epoch=live.stops.epoch,
        camera=True,
        keep_fraction=False,
    )


def _check_setup(s, live) -> None:
    """A zero to check: a platform zero that changes the stored zero makes one unverified (one that writes it back unchanged keeps the verdict); the
    check must find it pending (else the measure proves nothing)."""
    CalStore(Path(os.environ["SP2_CALIBRATION"])).update(
        "host:rezero",
        "a stored zero off by a little",
        lambda d: d["zero"].__setitem__(0, d["zero"][0] + 1e-3),
        create=True,
    )
    s.calib = replace(
        s.calib, rev=CalStore(Path(os.environ["SP2_CALIBRATION"])).rev()
    )  # (the session is the writer that loaded this file: one calibration, session and machine)
    core_rezero(s, live)
    assert pending(CalStore(Path(os.environ["SP2_CALIBRATION"])).read()) is not None, "no zero pending its check"


def _zero_check(s, live):
    return zerocheck.run(FakeVC(live, 0.0))


PLATFORM = {
    "core_rezero": (_noop, core_rezero),
    "camera_zero": (_noop, _camera_zero),
    "vision_apply": (_noop, vision_apply),
    "platform_trim": (_noop, platform_trim),
    "rezero_direct": (_noop, rezero_direct),
    "zero_check": (_check_setup, _zero_check),
}


@pytest.mark.parametrize("name", sorted(PLATFORM))
def test_platform_writer_holds_r_for_its_o1_part(emu, name):  # noqa: F811 (emu: the fixture)
    s = emu
    live = make_live(s)
    setup, run = PLATFORM[name]
    setup(s, live)

    def lock(new):
        if new is None:
            return s.runner.lock
        s.runner.lock = new
        return new

    longest, p99, n, takes, _out = measure(lock, lambda: run(s, live))
    report(name, longest, p99, n, takes)
