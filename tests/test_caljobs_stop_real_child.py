"""#213 regression with a real child process (no stubs): a fit child that writes its calibration section, prints its progress and sleeps. A Stop
after the write reports that the file took the write (rev before -> after), so the page can say the calibration changed."""

from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path

from host.cal.calstore import CalStore
from host.calrun import caljobs
from tests.calfixtures import cal_file as _cal_file_fixture

cal_file = _cal_file_fixture
ROOT = Path(__file__).resolve().parents[1]
CHILD = textwrap.dedent(
    """
    import time
    from host.cal.calstore import CalStore
    CalStore().update("boardcal:lens", "fit lens", lambda d: d.update({"lens": {"fit": 1}}))
    print("PROGRESS lens 0.5", flush=True)
    time.sleep(60)
    """
)


def test_a_stop_after_a_child_wrote_its_section_reports_the_write(cal_file, tmp_path):
    job = caljobs.Job("cal-13", [sys.executable, "-c", CHILD], tmp_path / "cal-13.log", ROOT)
    job.rev_before = CalStore(cal_file).rev()
    job.start()
    end = time.monotonic() + 30
    while (
        job.stage != "lens" and time.monotonic() < end
    ):  # (the child has written its section before it prints its stage)
        time.sleep(0.05)
    assert job.stage == "lens", job.tail
    report = job.stop()
    assert report is not None and report["written"] is True, report
    assert report["rev_before"] == job.rev_before and report["rev_after"] == job.rev_before + 1, report
    assert CalStore(cal_file).read().get("lens") == {"fit": 1}, "the child's section is not in the file"
    assert "rev" in report["text"] and "took" in report["text"], report["text"]
