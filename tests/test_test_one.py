"""tools/test-one.sh: a file whose tests are all slow is run when it is asked for by name, not reported red for selecting nothing; a file
whose tests are all timing passes without running them (the nightly runs them as its timing tier, #736); only a file with no test in any tier is 5."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "default, slow, timing, rc, runs",
    [
        (0, 0, 0, 0, 1),
        (1, 0, 0, 1, 1),
        (5, 0, 0, 0, 2),
        (5, 1, 0, 1, 2),
        (5, 5, 0, 0, 3),  # timing tests only: collected, not run here (#736), and not a failure
        (5, 5, 5, 5, 3),  # no test in any tier: 5
    ],
)
def test_nothing_selected_in_the_default_tier_runs_the_slow_tier_and_never_the_timing_tier(
    tmp_path, default, slow, timing, rc, runs
):
    uv = tmp_path / "uv"  # stands for `uv run pytest`: the selector (-m) tells the tier
    uv.write_text(
        f'#!/bin/sh\necho "$*" >> "{tmp_path}/calls"\ncase " $* " in *" --collect-only "*) exit {timing} ;; *" -m "*) exit {slow} ;; esac\nexit {default}\n'
    )
    uv.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        ["sh", str(ROOT / "tools/test-one.sh"), "tests/test_x.py"], env=env, capture_output=True, text=True, timeout=60
    )
    calls = (tmp_path / "calls").read_text().splitlines()
    assert (done.returncode, len(calls)) == (rc, runs)
    assert calls[0] == "run pytest -q -p no:cacheprovider tests/test_x.py"
    if runs >= 2:
        assert calls[1] == "run pytest -q -p no:cacheprovider -m slow and not timing tests/test_x.py"
    if runs == 3:
        assert calls[2] == "run pytest -q -p no:cacheprovider --collect-only -m timing tests/test_x.py"
    # the timing tier is the nightly's, judged alone (#507): no run here executes it, only collects it
    assert not any("-m timing" in call and "--collect-only" not in call for call in calls)
    assert ("nightly timing lane" in done.stderr) == (timing == 0 and runs == 3)
