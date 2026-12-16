"""The per-leg rule of host/tapes/tapestat.py stat: a leg whose command moves less than MIN_PEAK_LEG (one encoder count per 0.1 ms
search step) is left out of delay_ms, and the delay is the mean over the legs that qualify (delay_legs). Pinned on the roll+ 60 deg/s
edge roundtrip (tests/fixtures/legs_rollplus_60dps.json.gz: its ticks and the engine's own stat line, felix run-20261129-113445):
the all-legs mean there is the 30.8 ms the run recorded; the qualifying legs 0-1 give 12 ms."""

import gzip
import json
from pathlib import Path

import numpy as np

from host.tapes import tapestat

FIX = Path(__file__).resolve().parent / "fixtures/legs_rollplus_60dps.json.gz"


def _run():
    with gzip.open(FIX, "rt", encoding="utf-8") as f:
        d = json.load(f)
    return d, np.asarray(d["t"]), np.asarray(d["cmd"]), np.asarray(d["read"]), d["stat_line"]


def test_the_threshold_is_one_encoder_count_per_fine_step():
    assert tapestat.COUNT_DEG == 360 / 2**18
    assert tapestat.MIN_PEAK_LEG == tapestat.COUNT_DEG / tapestat.FINE_STEP
    assert 13.7 < tapestat.MIN_PEAK_LEG < 13.8  # deg/s


def test_roll_plus_gives_twelve_ms_from_legs_zero_and_one_only():
    _, t, cmd, rd, _ = _run()
    s = tapestat.stat(t, cmd, rd)
    assert s["slow"] is False
    assert s["delay_legs"] == [0, 1]
    assert abs(s["delay_ms"] - 12.05) < 0.2
    assert abs(s["delay_leg_ms"][0] - 11.8) < 0.2 and abs(s["delay_leg_ms"][1] - 12.3) < 0.2
    assert s["delay_leg_ms"][2:] == [None, None, None, None]


def test_the_all_legs_mean_is_the_recorded_thirty_point_eight():
    _, t, cmd, rd, rec = _run()
    everything = tapestat.stat(t, cmd, rd, min_leg=0.0)  # the old rule: every leg counts
    assert abs(everything["delay_ms"] - rec["delay_ms"]) < 0.05
    assert abs(everything["delay_ms"] - 30.8) < 0.05
    assert abs(everything["delay_ms"] - tapestat.stat(t, cmd, rd)["delay_ms"]) > 15.0


def test_no_leg_fast_enough_is_no_delay_with_a_reason():
    _, t, cmd, rd, _ = _run()
    slow_legs = cmd.copy()
    s = tapestat.stat(
        t, slow_legs * 0 + cmd[:, :1] * 0 + 0.0 + np.linspace(0, 1, len(t))[:, None] * np.ones(6), rd, min_peak=0.0
    )
    assert s["slow"] is True and s["delay_ms"] is None and s["delay_legs"] == []
    assert "no leg moves" in s["delay_reason"]


def test_the_table_prints_a_run_with_legs_left_out():
    _, t, cmd, rd, _ = _run()
    rows = [("roll+", "emu", tapestat.stat(t, cmd, rd))]
    lines = tapestat.table(rows)
    assert len(lines) == 2 and "12.05" in lines[1] and "0.50" in lines[1]  # the spread is over the two legs that count
