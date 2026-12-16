"""The emulator's marker rows (host/emu/markwire.py) read by host/emu/emumarkcam.py on a pipe of hand-written rows (no emulator):
the fixed id set in, the seen corners out (ids, marks, the first px), plant times on the host's clock, an empty frame, a closed pipe."""

import math
import os
import time

import numpy as np
import pytest

from host.emu.markwire import MARK_ROW, pack_row
from host.emu.emumarkcam import EmuMarkCam
from host.sense.marker import N_IDS


def cam_on(rows: list[bytes], *, theta=0.5, now=10.0, close=True):
    r, w = os.pipe()
    os.write(w, b"".join(rows))
    if close:
        os.close(w)
    return EmuMarkCam(r, None, lambda: theta, lambda: now), w


def frames(c, n: int) -> list:
    out, end = [], time.monotonic() + 5
    while len(out) < n and time.monotonic() < end:
        out += c.update()
        time.sleep(0.005)
    return out


def full(seen: dict[int, tuple[float, float]]) -> np.ndarray:
    px = np.full((N_IDS, 2), math.nan)
    for i, (u, v) in seen.items():
        px[i] = (u, v)
    return px


def test_a_row_has_the_fixed_id_set_and_comes_back_with_the_seen_corners():
    c, _ = cam_on(
        [pack_row(2.0, 2.02, full({0: (640.0, 480.0), 17: (100.0, 50.0)})), pack_row(2.01, 2.03, full({}))], now=1.525
    )
    f = frames(c, 2)
    assert len(f) == 2
    assert f[0].t == pytest.approx(1.5) and f[0].ready == pytest.approx(1.52)
    assert list(f[0].ids) == [0, 17]
    np.testing.assert_array_equal(f[0].marks, [[640.0, 480.0], [100.0, 50.0]])
    np.testing.assert_array_equal(f[0].px, [640.0, 480.0])
    assert f[1].marks is None and f[1].ids is None and f[1].ready == 1.525  # no corner seen; clamped to the host's now


def test_the_row_is_the_fixed_width_and_the_ids_are_the_board_corners():
    assert MARK_ROW.size == 16 + 16 * N_IDS
    row = pack_row(1.0, 1.0, full({N_IDS - 1: (5.0, 6.0)}))
    c, _ = cam_on([row], now=9.0)
    (f,) = frames(c, 1)
    assert list(f.ids) == [N_IDS - 1] and c.report()["rows"] == 1


def test_a_closed_pipe_is_an_error_at_the_next_update():
    c, _ = cam_on([], close=True)
    with pytest.raises(RuntimeError, match="camera stopped"):
        for _ in range(200):
            c.update()
            time.sleep(0.01)
