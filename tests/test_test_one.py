"""tools/test-one.sh: one pytest startup selects the default and slow tiers together (-m 'not timing'); a file whose tests are all
timing runs nothing here and exits 5 with the `jobdesk timing <file>` fix line (#1714, #736, #1740), never a green zero-test
verdict; a file with no test in any tier exits with the collect-only probe's own rc."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "first, timing, rc, runs",
    [
        (0, 0, 0, 1),  # selected in the default or slow tier, passed
        (1, 0, 1, 1),  # selected, failed
        (
            5,
            0,
            5,
            2,
        ),  # timing tests only: collected, not run here (#736); nothing ran is exit 5 with the fix line, never green (#1714)
        (5, 5, 5, 2),  # no test in any tier: 5
    ],
)
def test_one_startup_selects_default_and_slow_together_and_never_runs_timing(tmp_path, first, timing, rc, runs):
    uv = (
        tmp_path / "uv"
    )  # stands for `uv run pytest`: --collect-only tells the timing fallback apart from the first run
    uv.write_text(
        f'#!/bin/sh\necho "$*" >> "{tmp_path}/calls"\ncase " $* " in *" --collect-only "*) exit {timing} ;; esac\nexit {first}\n'
    )
    uv.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        ["sh", str(ROOT / "tools/test-one.sh"), "tests/test_x.py"], env=env, capture_output=True, text=True, timeout=60
    )
    calls = (tmp_path / "calls").read_text().splitlines()
    assert (done.returncode, len(calls)) == (rc, runs)
    assert calls[0] == "run pytest -q -p no:cacheprovider -m not timing tests/test_x.py"
    if runs == 2:
        assert calls[1] == "run pytest -q -p no:cacheprovider --collect-only -m timing tests/test_x.py"
    # the timing tier is the nightly's, judged alone (#507): no run here executes it, only collects it
    assert not any("-m timing" in call and "--collect-only" not in call for call in calls)
    assert ("nightly timing lane" in done.stderr) == (timing == 0 and runs == 2)
    assert ("jobdesk timing" in done.stderr) == (timing == 0 and runs == 2)
    assert ("ran nothing in any tier" in done.stderr) == (timing != 0 and runs == 2)
