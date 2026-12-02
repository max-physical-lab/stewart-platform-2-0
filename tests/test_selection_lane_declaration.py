"""tools/test-changed.sh (#85): a selection of more than 3 files runs one pytest with workers, and its lane declaration is at least the
measured per-worker peak (6.94 GB RSS on felix with 2 workers, lane 19299, 2026-12-02: 3.47 GB a worker; declared 4). A static guard on
the script's text: the measurement itself is labctl's (rss_gb against the declaration, OVER)."""

import re
from pathlib import Path

GATE = Path(__file__).resolve().parent.parent / "tools" / "test-changed.sh"
MEASURED_PEAK_GB, WORKERS = 6.94, 2


def test_the_selection_lane_declares_at_least_the_measured_peak_per_worker():
    text = GATE.read_text()
    m = re.search(r"^SELECTION_GB=(\d+(?:\.\d+)?)$", text, re.M)
    assert m, "tools/test-changed.sh names no SELECTION_GB"
    assert float(m.group(1)) * WORKERS >= MEASURED_PEAK_GB, f"declared {float(m.group(1)) * WORKERS} GB under the measured {MEASURED_PEAK_GB} GB"


def test_a_selection_of_more_than_three_files_takes_the_selection_declaration():
    text = GATE.read_text()
    assert '[ "$n" -le 3 ] || lane="sh tools/run.sh -m $(awk' in text and "$SELECTION_GB" in text
