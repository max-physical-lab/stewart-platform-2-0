"""Every pytest run leaves its JUnit report where the code map reads it (a pytest plugin: pyproject addopts `-p tests.junitstamp`; codemap#1).

felix's code map (codemap/deploy/felix) shows each test file's newest verdict from the JUnit XML in <main checkout>/design/out/estimates/junit,
and a report stamps the commit it ran (<property commit>) and when it finished (<property finished>, unix seconds). That folder was filled by
hand, so the page showed the last drop as if it were the last run. Now each run writes one report there, next to its estimate record
(tools/estimate_history.py hist_dir: the main checkout's, from any worktree or /tmp/sp2-run-* checkout of it), named `<finish stamp>-<pid>.xml`.

Not written: a run that was given --junitxml (its own file), an xdist worker, a pytest inside a test (estimate_history.in_test_run), a run with
SP2_NO_JUNIT=1. SP2_JUNIT_DIR names another folder (tests). The newest KEEP reports stay; each file's verdict is the newest report that ran
it, so a run of one test file never hides the others."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from tools import estimate_history as hist

OURS = pytest.StashKey[bool]()  # this run's report is the one this plugin named (a --junitxml of the caller's own is stamped by its caller)
KEEP = 60  # reports kept (a whole-suite report is a few MB)
ROOT = Path(__file__).resolve().parent.parent


def folder() -> Path | None:
    """Where this run's report goes, or None when it writes none."""
    if os.environ.get("SP2_NO_JUNIT"):
        return None
    if d := os.environ.get("SP2_JUNIT_DIR"):
        return Path(d)
    return None if hist.in_test_run() else hist.hist_dir() / "junit"


def _head() -> str:
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
    return r.stdout.strip() if r.returncode == 0 else ""


def _prune(d: Path) -> None:
    for old in sorted(d.glob("*.xml"))[:-KEEP]:  # (names start with the finish stamp: sorted is oldest first)
        old.unlink(missing_ok=True)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if config.option.xmlpath or hasattr(config, "workerinput") or (d := folder()) is None:
        return
    d.mkdir(parents=True, exist_ok=True)
    _prune(d)
    config.option.xmlpath = str(
        d / f"{int(time.time()):012d}-{os.getpid()}.xml"
    )  # (the stamp at the start: names only order the files; `finished` is the truth)
    config.stash[OURS] = True


def _xml(config: pytest.Config):
    from _pytest.junitxml import xml_key

    return config.stash.get(xml_key, None)


def pytest_sessionstart(session: pytest.Session) -> None:
    if session.config.stash.get(OURS, False) and (xml := _xml(session.config)) is not None and (c := _head()):
        xml.add_global_property("commit", c)


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if session.config.stash.get(OURS, False) and (xml := _xml(session.config)) is not None:
        xml.add_global_property("finished", str(int(time.time())))
