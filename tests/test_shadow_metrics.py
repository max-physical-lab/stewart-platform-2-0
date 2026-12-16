"""The shadow's residuals and windows (host/shadow/metrics.py) on synthetic readings: τ = stamp − θ, the residual's
frame, masks counted by reason, and the delay is tapestat's."""

import numpy as np
import pytest

from host.tapes import tapestat
from host.shadow import metrics as mx
from host.shadow.events import Status

QOK = 0x3F


def status(t, stamp, q, qok=QOK, state="on"):
    return Status(
        t,
        0,
        t,
        np.full(6, stamp, float) if np.isscalar(stamp) else np.asarray(stamp, float),
        np.asarray(q, float),
        qok,
        state,
        ("on",) * 6,
        None,
        0.0,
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
    ref = tapestat.stat(
        t[: len(rows)],
        np.degrees(np.tile(shadow[: len(rows), None], 6)),
        np.degrees(np.tile(real[: len(rows), None], 6)),
        min_peak=10,
    )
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


def test_legs_read_in_turn_still_give_the_pose_and_the_delay():
    """#1048: the G474 reads the legs in turn (a STATUS moves one leg's stamp here), so no reading has all six fresh. The pose and the delay
    are still there: each leg's readings on one clock, and the delay is the one the legs were given (8 ms)."""
    t = np.arange(0, 2.0, 1 / 2400)
    lag = 0.008
    shadow_at = lambda tau: np.radians(20) * np.sin(2 * np.pi * 2 * tau)  # (2 Hz, 20°: every leg the same)
    w, stamp = mx.Windows(), np.zeros(6)
    for k, tk in enumerate(t):
        stamp[k % 6] = tk  # one leg read per STATUS
        q = shadow_at(stamp - lag)  # the real legs 8 ms behind the shadow
        w.add(status(tk, stamp.copy(), q), 0.0, shadow_at, None)
    rows = w.samples.between(0, 2.0)
    assert not any(r.ok.all() for r in rows[1:])  # (the first reading counts every leg as moved)
    fk = lambda q: np.concatenate([q[:3] * 1000, q[3:]])  # (a stand-in FK)
    got = mx.window(rows, 0, 2.0, fk)
    assert got["delay_ms"] is not None and abs(got["delay_ms"] - 8.0) < 0.3, got["delay_ms"]
    assert got["pose"] is not None and len(got["pose"]) == 6


def test_the_card_is_the_median_and_p90_window_and_counts_what_each_part_was_measured_on():
    win = [
        {
            "q": [k * 1e-3] * 6,
            "max": k * 2e-3,
            "bias": -k * 1e-4,
            "pose": [k * 0.1] * 6 if k < 4 else None,
            "delay_ms": float(k) if k % 2 else None,
        }
        for k in range(1, 11)
    ]
    c = mx.card(win)
    assert (
        c["windows"] == 10
        and c["q_median"] == pytest.approx([5.5e-3] * 6)
        and c["q_p90"] == pytest.approx([9.1e-3] * 6)
    )
    assert c["max"] == pytest.approx(0.02) and c["bias_median"] == pytest.approx(-5.5e-4)
    assert c["pose_windows"] == 3 and c["pose_median"] == pytest.approx([0.2] * 6)
    assert (
        c["delay_windows"] == 5
        and c["delay_ms_median"] == pytest.approx(5.0)
        and c["delay_ms_p90"] == pytest.approx(8.2)
    )
    assert c["q_windows"] == [10] * 6
    assert mx.card([])["q_median"] is None


def test_a_leg_unscored_in_some_windows_is_summed_over_the_windows_that_scored_it():
    """per_leg_rms gives None for a leg with no scored reading in a window; the card took the whole log's replay down with it (#1076)."""
    win = [{"q": [k * 1e-3, None if k % 2 else k * 1e-3, None, *[k * 1e-3] * 3]} for k in range(1, 11)]
    c = mx.card(win)
    assert (
        c["q_median"][0] == pytest.approx(5.5e-3)
        and c["q_median"][1] == pytest.approx(6e-3)
        and c["q_median"][2] is None
    )
    assert c["q_p90"][1] == pytest.approx(9.2e-3) and c["q_windows"] == [10, 5, 0, 10, 10, 10]
    text = mx.card_text(c, {"skipped": 0, "masked": {}}, {"calibration": {"rev": 1}, "rig": {"sha": "0" * 64}})
    assert "median 5.50 6.00 - 5.50 5.50 5.50;" in text and "(windows per leg 10 5 0 10 10 10)" in text, text
