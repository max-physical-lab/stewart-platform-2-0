"""tools/test-changed.sh (#85): a selection of more than 3 files runs one pytest with workers, and its lane declaration is at least the
measured per-worker peak (6.94 GB RSS on felix with 2 workers, lane 19299, 2026-12-02: 3.47 GB a worker; declared 4). A static guard on
the script's text: the measurement itself is labctl's (rss_gb against the declaration, OVER)."""

import os
import re
import subprocess
from pathlib import Path

GATE = Path(__file__).resolve().parent.parent / "tools" / "test-changed.sh"
MEASURED_PEAK_GB, WORKERS = 6.94, 2


def test_the_selection_lane_declares_at_least_the_measured_peak_per_worker():
    text = GATE.read_text()
    m = re.search(r"^SELECTION_GB=(\d+(?:\.\d+)?)$", text, re.M)
    assert m, "tools/test-changed.sh names no SELECTION_GB"
    assert float(m.group(1)) * WORKERS >= MEASURED_PEAK_GB, (
        f"declared {float(m.group(1)) * WORKERS} GB under the measured {MEASURED_PEAK_GB} GB"
    )


def test_a_selection_of_more_than_three_files_takes_the_selection_declaration():
    text = GATE.read_text()
    assert '[ "$n" -le 3 ] || lane="sh tools/run.sh -m $(awk' in text and "$SELECTION_GB" in text


def test_a_selection_queued_whole_on_one_core_is_handed_back_to_be_split(tmp_path: Path) -> None:
    """#778: 143 files ran one after another in one task for 45 min. The queue splits (`jobdesk test`): the script says how."""
    uv = tmp_path / "uv"  # source.affected: nine selected files, no C units
    uv.write_text('#!/bin/sh\ncase "$*" in *--c-units*) exit 1 ;; esac\nprintf "tests/t%s.py\\n" 1 2 3 4 5 6 7 8 9\n')
    uv.chmod(0o755)
    env = os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}", "JOBDESK_TASK": "t", "SP2_WORKERS": "1"}
    r = subprocess.run(["sh", str(GATE), "HEAD^"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 64, r.stderr
    split = "jobdesk test $(uv run python -m source.affected HEAD^) tests/*.test.mjs"
    assert f"{split} && jobdesk assets-fresh && jobdesk tested" in r.stderr
    uv.write_text(
        uv.read_text().replace("exit 1 ;;", "exit 0 ;;")
    )  # the change is under firmware/g474: its C units join the chain
    r = subprocess.run(["sh", str(GATE), "HEAD^"], env=env, capture_output=True, text=True, timeout=30)
    assert f"{split} && jobdesk fw-test && jobdesk assets-fresh && jobdesk tested" in r.stderr
