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
    selected = [f"tests/t{i}.py" for i in range(1, 9)] + ["tests/a b's.py"]
    (tmp_path / "selection").write_text("\n".join(selected) + "\n")
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\ncase "$*" in *--c-units*) exit "$C_UNITS" ;; esac\ncat "$SELECTION"\n')
    uv.chmod(0o755)
    desk = tmp_path / "jobdesk"
    desk.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    desk.chmod(0o755)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/ui.test.mjs").touch()
    env = os.environ | {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "JOBDESK_TASK": "t",
        "SP2_WORKERS": "1",
        "SELECTION": str(tmp_path / "selection"),
    }
    for selection, firmware in (("1", []), ("0", ["fw-test"]), ("2", [])):
        run = subprocess.run(
            ["sh", str(GATE), "HEAD^", "path with spaces"],
            env=env | {"C_UNITS": selection},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert run.returncode == 64, run.stderr
        retry = [line.strip() for line in run.stderr.splitlines() if line.startswith("  jobdesk test ")]
        if selection == "2":
            assert not retry and "G474 test selection failed" in run.stderr
            continue
        [command] = retry
        result = subprocess.check_output(["sh", "-c", command], cwd=tmp_path, env=env, text=True)
        assert result.splitlines() == ["test", *selected, "tests/ui.test.mjs", *firmware, "assets-fresh", "tested"]
