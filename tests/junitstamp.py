"""Every pytest run leaves its JUnit report where the code map reads it (a pytest plugin: pyproject addopts `-p tests.junitstamp`; codemap#1).

felix's code map (codemap/deploy/felix) shows each test file's newest verdict from the JUnit XML in <main checkout>/design/out/estimates/junit,
and a report stamps the commit it ran (<property commit>) and when it finished (<property finished>, unix seconds). That folder was filled by
hand, so the page showed the last drop as if it were the last run. Now each run writes one report there (the main checkout's, from any
worktree or /tmp/sp2-run-* checkout of it), named `<finish stamp>-<pid>.xml`.

Not written: a run that was given --junitxml (its own file), an xdist worker, a pytest inside a test (PYTEST_CURRENT_TEST), a run with
SP2_NO_JUNIT=1. SP2_JUNIT_DIR names another folder (tests). Each file's verdict is the newest report that ran it (codemap's reader), so a report
goes only when every file it ran has a newer report: a run of one test file never hides the others (#1078: the newest 60 went by name, and 44 runs
of a few files within 990 s pushed the rest out). What a report covers is cached in a .json file beside it (the reader globs *.xml only)."""

from __future__ import annotations

import json
import os
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

OURS = pytest.StashKey[
    bool
]()  # this run's report is the one this plugin named (a --junitxml of the caller's own is stamped by its caller)
ROOT = Path(__file__).resolve().parent.parent


def folder() -> Path | None:
    """Where this run's report goes, or None when it writes none."""
    if os.environ.get("SP2_NO_JUNIT"):
        return None
    if d := os.environ.get("SP2_JUNIT_DIR"):
        return Path(d)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    r = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
    )
    main = Path(r.stdout.strip()).parent if r.returncode == 0 and r.stdout.strip() else ROOT
    return main / "design" / "out" / "estimates" / "junit"


def _head() -> str:
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
    return r.stdout.strip() if r.returncode == 0 else ""


def _file_of(case: ET.Element, root: Path, known: dict[str, str | None]) -> str | None:
    """The tracked-here file a testcase ran (the code map's `_file_of`, for .py): its `file` attribute, else the longest dotted prefix of its
    classname (or of its name, for a collection error) that names a file under `root` (the class tests.test_x.TestY ran the test_x module of tests)."""
    if (f := case.get("file")) and (root / f).is_file():
        return f
    dotted = case.get("classname") or case.get("name") or ""
    if dotted not in known:
        parts = dotted.split(".")
        known[dotted] = next(
            (s for k in range(len(parts), 0, -1) if (root / (s := "/".join(parts[:k]) + ".py")).is_file()), None
        )
    return known[dotted]


def _instant(stamp: str) -> float:
    """A suite's start time as the reader orders it (no zone: UTC; a bad one sorts first)."""
    try:
        t = datetime.fromisoformat(stamp)
    except ValueError:
        return 0.0
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).timestamp()


def _cover(report: Path, root: Path) -> dict[str, Any] | None:
    """{key, files}: the report's place in the reader's order (stamped, finish, start) and the files it ran, cached beside it by the report's size
    and time. None: it does not parse."""
    side = report.with_name(report.stem + ".cover.json")
    st = report.stat()
    try:
        got = json.loads(side.read_text())
        if got["of"] == [st.st_size, st.st_mtime_ns]:
            return got
    except (OSError, ValueError, KeyError):
        pass
    try:
        top = ET.parse(report).getroot()
    except (ET.ParseError, OSError):
        return None
    suite = top if top.tag == "testsuite" else top.find("testsuite")
    props = {p.get("name"): p.get("value") for p in (suite.iter("property") if suite is not None else ())}
    fin = props.get("finished") or ""
    known: dict[str, str | None] = {}
    files = sorted({f for case in top.iter("testcase") if (f := _file_of(case, root, known))})
    got = {
        "of": [st.st_size, st.st_mtime_ns],
        "key": [
            fin.isdigit(),
            int(fin) if fin.isdigit() else 0,
            _instant(suite.get("timestamp", "") if suite is not None else ""),
        ],
        "files": files,
    }
    side.write_text(json.dumps(got))
    return got


def prune(d: Path, root: Path = ROOT) -> None:
    """Delete the reports whose every file has a newer report (the reader takes each file's verdict from the newest one that ran it). One that
    does not parse goes once it is an hour old (a run that died writing it)."""
    covers: dict[Path, dict[str, Any]] = {}
    for p in d.glob("*.xml"):
        try:
            if (c := _cover(p, root)) is not None:
                covers[p] = c
            elif time.time() - p.stat().st_mtime > 3600:
                p.unlink(missing_ok=True)
        except FileNotFoundError:  # another pytest's prune took it since it was listed: nothing left to judge
            continue
    seen: set[str] = set()
    for p in sorted(covers, key=lambda q: (covers[q]["key"], q.name), reverse=True):  # newest first
        files = set(covers[p]["files"])
        if files <= seen:
            p.unlink(missing_ok=True)
            p.with_name(p.stem + ".cover.json").unlink(missing_ok=True)
        seen |= files


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if config.option.xmlpath or hasattr(config, "workerinput") or (d := folder()) is None:
        return
    d.mkdir(parents=True, exist_ok=True)
    prune(d)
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
