"""tools/test-one.sh: a file whose tests are all slow is run when it is asked for by name, not reported red for selecting nothing."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "default, slow, rc, runs",
    [(0, 0, 0, 1), (1, 0, 1, 1), (5, 0, 0, 2), (5, 1, 1, 2), (5, 5, 5, 2)],
)
def test_nothing_selected_in_the_default_tier_runs_the_slow_tests(tmp_path, default, slow, rc, runs):
    uv = tmp_path / "uv"  # stands for `uv run pytest`: the slow run is the one with -m
    uv.write_text(
        f'#!/bin/sh\necho "$*" >> "{tmp_path}/calls"\ncase " $* " in *" -m "*) exit {slow} ;; esac\nexit {default}\n'
    )
    uv.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        ["sh", str(ROOT / "tools/test-one.sh"), "tests/test_x.py"], env=env, capture_output=True, text=True, timeout=60
    )
    calls = (tmp_path / "calls").read_text().splitlines()
    assert (done.returncode, len(calls)) == (rc, runs)
    # the exact selector of the second run: timing tests stay in their lane (#507), so `-m slow` alone would be wrong
    assert calls[1:] == ["run pytest -q -p no:cacheprovider -m slow and not timing tests/test_x.py"][: runs - 1]
    assert ("timing" in done.stderr.splitlines()[-1] if done.stderr else False) == (slow == 5)
