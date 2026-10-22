"""The helpers tests/test_lane.py and tests/test_lane_mem.py share: a lane's stderr, and a poll for a file a job made."""

import subprocess
import time
from pathlib import Path


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()


def until(p: Path, timeout: float) -> None:
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end, f"{p.name} never appeared"
        time.sleep(0.05)
