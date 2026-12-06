"""The shadow's residuals and windows (host/shadow/metrics.py) on synthetic readings: τ = stamp − θ, the residual's
frame, masks counted by reason, and the delay is tapestat's."""

import numpy as np

from host.tapes import tapestat
from host.shadow import metrics as mx
from host.shadow.events import Status

QOK = 0x3F


def status(t, stamp, q, qok=QOK, state="on"):
    return Status(
        t, 0, t, np.full(6, stamp, float) if np.isscalar(stamp) else np.asarray(stamp, float), np.asarray(q, float), qok, state, ("on",) * 6, None, 0.0
    )


def test_tau_is_stamp_minus_theta_and_the_residual_is_real_minus_shadow_in_encoder_space():
    seen = []

    def crank_at(tau):
        seen.append(tau.copy())
        return np.full(6, 0.30)  # the shadow's crank from pose 0

    s, cal = mx.Samples(), np.full(6, 0.10)
    assert s.add(status(5.0, 7.0, np.full(6, 0.25)), theta=2.0, shadow_crank_at=crank_at, cal=cal) == 6
    assert np.allclose(seen[0], 5.0)  # G474 7.0 s − θ 2.0 s: host 5.0 s
    r = s.rows[-1]
    assert np.allclose(r.real - r.shadow, 0.25 - (0.30 - 0.10))  # q_real − (crank − zero)


def test_only_moved_stamps_with_qok_are_scored_and_masks_count_by_reason():
    s, at = mx.Samples(), (lambda tau: np.zeros(6))
    assert s.add(status(1.0, 1.0, np.zeros(6)), 0.0, at, None) == 6
    assert s.add(status(1.001, 1.0, np.zeros(6)), 0.0, at, None) == 0  # no stamp moved
    stamp = np.array([1.1, 1.1, 1.0, 1.0, 1.0, 1.0])
    assert s.add(status(1.1, stamp, np.zeros(6), qok=0b000001), 0.0, at, None) == 1  # leg 1 moved but q not ok
    q = np.zeros(6)
    q[0] = np.nan
    assert s.add(status(1.2, 1.2, q), 0.0, at, None) == 5
    assert s.masked["nan"] == 1
    assert s.add(status(1.3, 1.3, np.zeros(6)), 0.0, at, None, mask_reason="settle") == 0
    assert s.masked["settle"] == 6
    assert s.add(status(1.4, 1.4, np.zeros(6)), 0.0, lambda tau: None, None) == 0
    assert s.masked["behind"] == 6
    assert set(s.masked) == set(mx.MASKS)


def test_window_delay_is_tapestats_and_rms_per_leg():
    t = np.arange(0, 2.0, 1 / 400)
    shadow = np.radians(20) * np.sin(2 * np.pi * 2 * t)  # 2 Hz, 20°: peak ~250 °/s
    real = np.radians(20) * np.sin(2 * np.pi * 2 * (t - 0.008))  # 8 ms behind
    w = mx.Windows()
    for k, tk in enumerate(t):
        w.add(status(tk, tk, np.full(6, real[k])), 0.0, lambda tau, k=k: np.full(6, shadow[k]), None)
    rows = w.samples.between(0, 2.0)
    got = mx.window(rows, 0, 2.0)
    ref = tapestat.stat(t[: len(rows)], np.degrees(np.tile(shadow[: len(rows), None], 6)), np.degrees(np.tile(real[: len(rows), None], 6)), min_peak=10)
    assert got["delay_ms"] == ref["delay_ms"] and abs(got["delay_ms"] - 8.0) < 0.3
    e = real[: len(rows)] - shadow[: len(rows)]
    assert np.allclose(got["q"], np.sqrt(np.mean(e**2))) and got["n"] == 6 * len(rows)
    assert got["pose"] is None  # no FK given
    fk = lambda q: np.concatenate([q[:3] * 1000, q[3:]])  # a stand-in FK
    assert len(mx.window(rows, 0, 2.0, fk)["pose"]) == 6


def test_windows_complete_every_two_seconds():
    w = mx.Windows()
    for k in range(int(2.5 * 400)):
        tk = k / 400
        w.add(status(tk, tk, np.full(6, 0.01 if tk > 2.2 else 0.0)), 0.0, lambda tau: np.zeros(6), None)
    assert w.last is not None and w.last["t0"] == 0.0 and w.last["rms"] == 0.0
