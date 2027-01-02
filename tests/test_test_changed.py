"""tools/test-changed.sh: the selection goes to the queue one task per file (#778: 143 files ran one after another in one task for 45 min).
From a checkout the script runs that command; inside a task, which can submit nothing, it hands the command back."""

import os
import subprocess
from pathlib import Path

GATE = Path(__file__).resolve().parent.parent / "tools" / "test-changed.sh"


def test_the_selection_is_one_queued_task_per_file_and_inside_a_task_it_is_handed_back(tmp_path: Path) -> None:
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
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    env = {k: v for k, v in os.environ.items() if k != "JOBDESK_TASK"} | {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "SELECTION": str(tmp_path / "selection"),
    }

    def gate(**extra: str) -> subprocess.CompletedProcess[str]:
        argv = ["sh", str(GATE), "HEAD^", "path with spaces"]
        return subprocess.run(argv, cwd=tmp_path, env=env | extra, capture_output=True, text=True, timeout=30)

    for selection, firmware in (("1", []), ("0", ["fw-test"])):
        queued = ["test", *selected, "tests/ui.test.mjs", *firmware, "assets-fresh", "tested"]
        run = gate(C_UNITS=selection)
        assert run.returncode == 0 and run.stdout.splitlines() == queued, run.stderr
        run = gate(C_UNITS=selection, JOBDESK_TASK="t")
        assert run.returncode == 64 and run.stdout == "", run.stderr
        [command] = [line.strip() for line in run.stderr.splitlines() if line.startswith("  jobdesk test ")]
        assert subprocess.check_output(["sh", "-c", command], cwd=tmp_path, env=env, text=True).splitlines() == queued
    run = gate(C_UNITS="2", JOBDESK_TASK="t")
    assert run.returncode == 64 and "G474 test selection failed" in run.stderr and "jobdesk test" not in run.stderr
