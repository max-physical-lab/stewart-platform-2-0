"""host/analysis/followscan.py on a link log whose rows are on the hub's clock and whose raw records are on the daemon's (#1892): `scan` dates a
fault, and `plan` names the raw segments of an Enable, by the rows' clock."""

import argparse
import json
from pathlib import Path

import pytest

from host.analysis import followscan

FAULT = "leg 2: drive does not follow F5 (read still for 160 ms, target moved 0.71 deg)"


def _log(tmp_path: Path) -> Path:
    clock = {"kind": "clock", "mono": 1.0, "scale": 1.0}
    lines = [
        {**clock, "t": 2.5, "link_t": 0.0, "wall": 1.7e9, "segment": 0},
        {**clock, "t": 402.5, "link_t": 400.0, "wall": 1.7e9 + 400.0, "segment": 1},
        {"kind": "state", "t": 405.0, "state": "enabling"},
        {"kind": "state", "t": 407.5, "state": "fault", "fault": FAULT},
    ]
    path = tmp_path / "link-20261224-120000.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in lines))
    return path


def test_scan_dates_a_fault_by_the_rows_clock(tmp_path: Path):
    scan = followscan.Scan()
    followscan.scan_log(_log(tmp_path), scan)
    assert [f.wall for f in scan.faults] == [1.7e9 + 405.0]


def test_scan_counts_the_enables_that_took_a_second_check_stroke_and_the_faults_they_end_in(tmp_path: Path):
    """One `enabling` of one stroke, one long enough for two, and one that ends in the check's own fault (firmware/g474/core/fw_prove.c)."""
    again = followscan.ONE_STROKE + 1.0
    said = "leg 4: drive does not follow the check stroke of the Enable (its motor 0.31 deg behind; in this Enable a drive was enabled again 3 times)"
    rows = [
        (10.0, "enabling", None),
        (10.0 + followscan.ONE_STROKE - 0.1, "on", None),
        (20.0, "off", None),
        (21.0, "enabling", None),
        (21.0 + again, "on", None),
        (30.0, "off", None),
        (31.0, "enabling", None),
        (31.0 + 3 * again, "fault", said),
    ]
    path = tmp_path / "link-20261225-120000.jsonl"
    path.write_text("".join(json.dumps({"kind": "state", "t": t, "state": s, "fault": f}) + "\n" for t, s, f in rows))
    scan = followscan.Scan()
    followscan.scan_log(path, scan)
    assert (scan.enables, scan.enables_moving, scan.enables_again) == (3, 2, 2)
    assert [(f.leg, f.variant, f.moved) for f in scan.faults] == [(4, "enable", 0.31)]


def test_plan_names_the_segments_an_enable_and_its_margins_fall_in(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """3 s before the Enable is 402.0 on the rows' clock: still in segment 0, though the raw clock's 400.0 is past."""
    assert followscan.cmd_plan(argparse.Namespace(logs=[str(_log(tmp_path))])) == 0
    assert capsys.readouterr().out.strip().endswith("enabling at 405.0: segments [0, 1]")
