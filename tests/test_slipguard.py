"""host/calrun/slipguard.py (#374): K rows in a row that put the same leg SAFE_DEG off its read (pixels fitted, beyond the row's σ) hold the
host, refuse Enable (the machine's flag) and mark the file's zeros unsafe, so the zero check (zerocheck.run) must pass again. One bad row,
a row whose pixels do not fit, a fast row within its own σ, or the legs taking turns do not trip it (12-05: leg 2 slipped 9-62° unseen)."""

from types import SimpleNamespace

import pytest

from host.cal.calstore import CalStore
from host.calrun import slipguard as SG
from host.calrun import zerocheck
from tests.calfixtures import GOOD

SLIP = [0.1, 0.0, 36.0, 0.2, -0.1, 0.0]


def _row(e, rms_px=0.8, sigma=0.0, ok=True):
    return {"ok": ok, "e_deg": list(e), "rms_px": rms_px, "sigma_deg": sigma, "at": 1.0}


@pytest.fixture
def live(tmp_path):
    path = tmp_path / "calibration.json"
    CalStore(path, fullsync=False).update("host:save", "seed", lambda d: d.update(GOOD), create=True)
    CalStore(path, fullsync=False).update(zerocheck.ACTOR, "re-zeroed", lambda d: d.update({"zeros": {"rev": 5, "safe": True, "checked": False}}))
    held = []
    session = SimpleNamespace(machine=SimpleNamespace(zeros_unverified=None), calib_path=str(path), geom=None)
    return SimpleNamespace(session=session, hold=held.append, held=held, path=path)


def test_k_rows_of_one_leg_hold_refuse_and_mark_the_file(live):
    g = SG.SlipGuard(live)
    for _ in range(SG.K - 1):
        g.consume(_row(SLIP))
    assert live.held == [] and live.session.machine.zeros_unverified is None
    g.consume(_row(SLIP))
    assert len(live.held) == 1 and "legs [2] slipped" in live.held[0]
    assert live.session.machine.zeros_unverified == live.held[0]
    z = CalStore(live.path).read()["zeros"]
    assert (z["rev"], z["safe"], z["checked"]) == (5, False, False) and zerocheck.flags(z)[0] is not None  # (a restart refuses Enable too)
    g.consume(_row(SLIP))
    assert len(live.held) == 1  # (already refused: held once)


@pytest.mark.parametrize(
    "rows",
    [
        [_row(SLIP), _row(SLIP), _row([0.0] * 6), _row(SLIP), _row(SLIP)],  # a good row between: the count starts again
        [_row(SLIP, rms_px=5.0)] * 5,  # the board's pixels do not fit: the row says nothing
        [_row(SLIP, sigma=9.0)] * 5,  # moving fast: 36° is within 3σ of the 11.25° bound
        [_row(SLIP, ok=False)] * 5,  # not judged
        [_row([0, 0, 0, 0, 12.0, 0]), _row([0, 0, 12.0, 0, 0, 0])] * 3,  # the legs take turns: no one leg K in a row
    ],
)
def test_rows_that_do_not_show_one_slipped_leg_do_not_trip(live, rows):
    g = SG.SlipGuard(live)
    for r in rows:
        g.consume(r)
    assert live.held == [] and live.session.machine.zeros_unverified is None


def test_no_session_no_trip(live):
    live.session = None
    g = SG.SlipGuard(live)
    for _ in range(SG.K):
        g.consume(_row(SLIP))
    assert live.held == []
