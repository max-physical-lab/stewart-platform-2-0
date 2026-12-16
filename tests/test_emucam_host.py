"""host/emu/emucam.py on a pipe of hand-written rows (no emulator): plant times mapped to the host's (t − theta), ready clamped
to the host's now, an unseen ball None, a closed pipe an error at update(), a host that stops polling losing the oldest."""

import math
import os
import time

import numpy as np
import pytest

from host.emu.camwire import ROW, TRUTH
from host.emu.emucam import QUEUE, EmuCam


def cam_on(rows: list[bytes], *, theta=0.5, now=10.0, truth=False, close=True):
    r, w = os.pipe()
    os.write(w, b"".join(rows))
    if close:
        os.close(w)
    c = EmuCam(r, None, lambda: theta, lambda: now, truth=truth)
    return c, w


def frames(c: EmuCam, n: int) -> list:
    out, end = [], time.monotonic() + 5
    while len(out) < n and time.monotonic() < end:
        out += c.update()
        time.sleep(0.005)
    return out


def test_rows_become_frames_on_the_host_clock():
    c, _ = cam_on(
        [ROW.pack(2.0, 2.02, 640.0, 480.0, 70.0), ROW.pack(2.01, 2.03, math.nan, math.nan, math.nan)], now=1.525
    )
    f = frames(c, 2)
    assert len(f) == 2
    assert f[0].t == pytest.approx(1.5) and f[0].ready == pytest.approx(1.52) and f[0].d_px == 70.0
    np.testing.assert_array_equal(f[0].px, [640.0, 480.0])
    assert f[1].px is None and f[1].d_px is None and f[1].ready == 1.525  # clamped to the host's now
    assert np.isnan(f[0].truth).all() and c.report()["rows"] == 2


def test_truth_rows_carry_the_ball():
    c, _ = cam_on([TRUTH.pack(1.0, 1.02, 600.0, 500.0, 71.0, 20.0, -1.0)], truth=True)
    (f,) = frames(c, 1)
    np.testing.assert_array_equal(f.truth, [20.0, -1.0])


def test_a_closed_pipe_is_an_error_not_a_lost_ball():
    c, _ = cam_on([])
    end = time.monotonic() + 5
    while c.error is None and time.monotonic() < end:
        time.sleep(0.005)
    with pytest.raises(RuntimeError, match="camera stopped"):
        c.update()


def test_the_oldest_are_dropped_when_not_polled():
    rows = [ROW.pack(0.001 * i, 0.001 * i + 0.02, 1.0, 1.0, 1.0) for i in range(QUEUE + 10)]
    c, w = cam_on(rows, close=False)
    end = time.monotonic() + 5
    while c.stats["rows"] < len(rows) and time.monotonic() < end:
        time.sleep(0.005)
    f = c.update()
    assert len(f) == QUEUE and c.stats["dropped"] == 10 and f[0].t == pytest.approx(0.010 - 0.5)
    c.stop()
    os.close(w)


@pytest.mark.timing  # a latency claim: stop returns while the reader waits on a quiet pipe (a speed; oscar's clock)
def test_stop_ends_a_reader_waiting_on_a_quiet_pipe_and_closes_its_fds():
    c, w = cam_on([], close=False)  # no row comes: the reader waits in select, and stop must not hang on it
    t0 = time.monotonic()
    c.stop()
    assert not c.thread.is_alive() and time.monotonic() - t0 < 1.0
    with pytest.raises(OSError):
        os.fstat(c.fd)  # (closed by stop, after the reader ended)
    os.close(w)
