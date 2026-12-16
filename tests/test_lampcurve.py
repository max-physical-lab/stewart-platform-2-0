"""ident/lampcurve.py: the duty -> brightness curve from a recording, on synthetic recordings of known lamps (90 fps, 480 rows): the dark level, the exponent, the
clipping knee, the table brightness -> duty, and each flag (flat, flicker, adapting)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
import pytest

from ident import lampcurve as lc

FPS, H = 90.0, 480
Gray = Callable[[float, float], float]  # (duty, seconds into the dwell) -> the picture's mean gray


def record(gray: Gray, band: float = 0.0, seed: int = 0, passes: int = 2):
    """The marks, dwells and frames of a sweep of a lamp whose picture is `gray(duty, t)`: each frame's rows get the level, `band` of moving row banding and sensor noise."""
    rng = np.random.default_rng(seed)
    order = [*lc.LEVELS, *reversed(lc.LEVELS)][: len(lc.LEVELS) * passes]
    marks = [(lv, 10.0 + i * lc.DWELL, 10.0 + i * lc.DWELL + 0.004) for i, lv in enumerate(order)]
    dwells = lc.marks_to_dwells(marks)
    mono = np.arange(9.0, 10.0 + len(order) * lc.DWELL + 1.0, 1 / FPS)
    rows, sat = [], []
    for t in mono:
        i = int(np.searchsorted([d.t_on for d in dwells], t, side="right")) - 1
        lv, t0 = (dwells[i].level, dwells[i].t_on) if i >= 0 else (0.0, 0.0)
        g = gray(lv, t - t0)
        rows.append(
            g + rng.normal(0, 0.1, H) + (band if lv > 0 else 0.0) * rng.normal(0, 1, H)
        )  # (an unlit lamp has no PWM to band)
        sat.append(float(np.clip((g - 215.0) / 100.0, 0.0, 1.0)))  # (clipped share grows past ~215 gray)
    return dwells, mono, np.array(rows), np.array(sat)


def test_a_power_law_lamp_gives_its_dark_level_exponent_and_table():
    dwells, mono, rows, sat = record(lambda d, t: 20.0 + 150.0 * d**1.5)
    c = lc.analyze(dwells, mono, rows, sat)
    assert c["dark"] == pytest.approx(20.0, abs=0.3) and c["knee"] is None and c["flags"] == []
    assert c["gamma"] == pytest.approx(1.5, abs=0.05)
    for brightness in (0.1, 0.5, 0.9):  # the duty that gives a brightness is the inverse of the lamp: b = duty^1.5
        assert lc.duty_for(c, brightness) == pytest.approx(brightness ** (1 / 1.5), abs=0.03)
    assert c["linearity"] > 5.0  # (a power law is not a line)


def test_a_straight_lamp_is_linear():
    dwells, mono, rows, sat = record(lambda d, t: 30.0 + 120.0 * d)
    c = lc.analyze(dwells, mono, rows, sat)
    assert c["linearity"] < 2.0 and c["gamma"] == pytest.approx(1.0, abs=0.05) and c["hysteresis"] < 1.0


def test_a_lamp_that_clips_reports_its_knee_and_measures_below_it():
    dwells, mono, rows, sat = record(lambda d, t: min(20.0 + 400.0 * d, 255.0))
    c = lc.analyze(dwells, mono, rows, sat)
    assert c["knee"] is not None and 0.3 <= c["knee"] <= 0.7
    assert c["gamma"] == pytest.approx(1.0, abs=0.08)  # the straight part below the knee
    assert lc.duty_for(c, 1.0) == pytest.approx(c["lut"]["duty"][-1]) and lc.duty_for(c, 1.0) < c["knee"]


def test_a_lamp_the_picture_does_not_see_is_flagged_flat():
    dwells, mono, rows, sat = record(lambda d, t: 100.0 + 2.0 * d)
    assert any(f.startswith("flat") for f in lc.analyze(dwells, mono, rows, sat)["flags"])


def test_moving_row_bands_are_flagged_as_flicker_and_a_clean_lamp_is_not():
    dwells, mono, rows, sat = record(lambda d, t: 20.0 + 150.0 * d, band=0.0)
    assert lc.analyze(dwells, mono, rows, sat)["flags"] == []
    dwells, mono, rows, sat = record(lambda d, t: 20.0 + 150.0 * d, band=2.5)
    assert any(f.startswith("flicker") for f in lc.analyze(dwells, mono, rows, sat)["flags"])


def test_an_adapting_camera_is_flagged_by_drift_and_by_up_down_difference():
    """Auto exposure: each plateau creeps toward its target and the down pass starts from the other side."""
    dwells, mono, rows, sat = record(lambda d, t: (20.0 + 150.0 * d) * (1.0 + 0.04 * np.tanh(t - 1.0)))
    assert any(f.startswith("adapting") for f in lc.analyze(dwells, mono, rows, sat)["flags"])


def test_a_recording_with_no_frames_in_any_level_is_refused():
    dwells, mono, rows, sat = record(lambda d, t: 20.0 + 150.0 * d)
    with pytest.raises(RuntimeError, match="no level has frames"):
        lc.analyze(dwells, mono[:3], rows[:3], sat[:3])


def test_a_picture_clipped_from_the_first_levels_is_refused_not_fitted():
    dwells, mono, rows, sat = record(lambda d, t: 250.0 + 5.0 * d)
    with pytest.raises(RuntimeError, match="unclipped"):
        lc.analyze(dwells, mono, rows, np.ones_like(sat))


def test_a_brightness_out_of_range_is_refused():
    dwells, mono, rows, sat = record(lambda d, t: 20.0 + 150.0 * d)
    with pytest.raises(ValueError, match="0 <= brightness <= 1"):
        lc.duty_for(lc.analyze(dwells, mono, rows, sat), 1.2)


def test_the_video_reader_gives_rows_and_clipped_share_inside_the_roi(tmp_path: Path):
    w = cv2.VideoWriter(str(tmp_path / "video.avi"), cv2.VideoWriter.fourcc(*"MJPG"), FPS, (64, 48), isColor=False)
    for _ in range(5):
        img = np.full((48, 64), 40, np.uint8)
        img[:, 32:] = 255  # the right half is clipped
        w.write(img)
    w.release()
    (tmp_path / "rows.jsonl").write_text("\n".join(json.dumps({"k": k, "mono": 5.0 + k / FPS}) for k in range(5)))
    mono, rows, sat = lc.read_video(tmp_path)
    assert (
        rows.shape == (5, 48)
        and sat.mean() == pytest.approx(0.5, abs=0.02)
        and rows.mean() == pytest.approx(147.5, abs=3)
    )
    mono, rows, sat = lc.read_video(tmp_path, roi=(0, 0, 30, 48))
    assert sat.max() == 0.0 and rows.mean() == pytest.approx(40, abs=3)
