"""VERSION (host/machine/timing.py) is the delivery measurement's code version: its terms hold the model's constants and the firmware,
not the Python that measures, so an edit to that code is unseen by the judge. This pins VERSION with what one seed and phase of the
measurement reads: an edit that leaves the numbers alone needs nothing here (#742: a fingerprint of the closure's text was re-pinned
some 30 times in ten days, VERSION never moved). When they move:
  - the measurement changed (a timing, a drive or plant model, what delivery.py does): bump VERSION, remeasure (`npm run delivery`),
    then pin the new pair;
  - only its sample did (the boot ends at another instant): pin the new numbers with VERSION unchanged, and say why in the commit."""

import pytest

from host.machine.timing import DELIVERY, VERSION
from host.session import delivery
from source.closure import imports

SELECTED_BY = (
    "control/*.py",
    "core/*.py",
    "host/*.py",
    "hw/*.py",
    "kin/*.py",
    "plant/*.py",
    "source/*.py",
    "space/*.py",
    "twin/*.py",
)  # host/session/delivery.py's import closure

# (VERSION, what seed 1 at phase 0 read with it)
PIN = (1, {"max": 321.67447163378773, "p999": 308.76936662540777})
REL = 1e-8  # darwin-arm64 and linux-aarch64 read within 1e-12 of each other (2026-12-13), linux-x86_64 up to 3.5e-9 below them on the same
# commit and products (2026-12-24); a servo gain 1e-7 off moves it 1.1e-7, a drive tick 0.1 ns off 3e-3: re-pin


def test_the_delivery_measurement_is_versioned_with_what_it_reads():  # (~25 s, and not marked slow: the default tier must run it)
    got = delivery.run_one((1, 0))
    assert (VERSION, {k: got[k] for k in PIN[1]}) == (PIN[0], pytest.approx(PIN[1], rel=REL)), (
        f"what the delivery measurement reads moved: {PIN} -> ({VERSION}, {got}). If what it measures changed, bump VERSION "
        "(host/machine/timing.py) and run `npm run delivery`; either way, pin the pair in tests/test_delivery_version.py PIN"
    )


def test_the_closure_holds_the_measuring_machine():
    """The measurement's cache signature covers the measuring machine and this machine's emulated plant (by its imports); the board and drive models are hwc's, and the
    numbers above move when a pin changes it."""
    assert {"host/emu/cmachine.py", "host/emu/corebuild.py"} <= imports([DELIVERY])
