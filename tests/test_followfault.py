"""host/analysis/followfault.py on a link log whose rows are on the hub's clock and whose raw records are on the daemon's (#1892): `scan` dates a
fault, and `plan` names the raw segments of an Enable, by the rows' clock."""

import argparse
import json
from pathlib import Path

import pytest

from host.analysis import followfault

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
    scan = followfault.Scan()
    followfault.scan_log(_log(tmp_path), scan)
    assert [f.wall for f in scan.faults] == [1.7e9 + 405.0]


def test_plan_names_the_segments_an_enable_and_its_margins_fall_in(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    """3 s before the Enable is 402.0 on the rows' clock: still in segment 0, though the raw clock's 400.0 is past."""
    assert followfault.cmd_plan(argparse.Namespace(logs=[str(_log(tmp_path))])) == 0
    assert capsys.readouterr().out.strip().endswith("enabling at 405.0: segments [0, 1]")
