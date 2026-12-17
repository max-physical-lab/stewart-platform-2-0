"""The declared skips and xfails: `@allowed(premise="…")` or `@allowed(gap=<issue>, why="…")` on the test that skips or xfails.

The marker is the only declaration. tests/test_skip_rules.py checks that every skip or xfail site in tests/ carries it and that every marked
test is such a site, so a stale mark fails. This hook judges every run, with no switch: a skip or xfail without the marker fails and says
both ways to declare it. A declared one stays a skip or an xfail, and the run prints both lists: premises (no issue: this host cannot test
it, e.g. a root process cannot be denied a write, or a darwin-only syscall) and gaps (an issue: it should run and cannot yet). The coordinator
audits the premises; the gaps are the issues' own list.

Under xdist the workers judge the tests and the controller's summary lists none, so declared skips are counted in the worker logs.
Registered by tests/conftest.py (pytest_configure) and by tests/test_skip_rules.py through `-p tests.allowance`.
"""

from __future__ import annotations

import pytest

MARK = "allowed"
FIX = 'declare it: @allowed(premise="…") if this host cannot test it, or @allowed(gap=<issue>, why="…") if it should run and cannot yet'
DECLARED: list[tuple[str, str, dict]] = []  # (nodeid, "skip" or "xfail", the marker's arguments): this run's summary


def allowed(*, premise: str | None = None, gap: int | None = None, why: str | None = None):
    """The declaration of one skip or xfail: a premise (no issue; why it cannot run here) or a gap (an issue number and why)."""
    if (premise is None) == (gap is None):
        raise ValueError("allowed: give premise='…' (no issue) or gap=<issue> with why='…', not both and not neither")
    if premise is not None:
        if why is not None or not premise.strip():
            raise ValueError("allowed(premise='…'): the premise says why, and takes no why= and no issue")
        return pytest.mark.allowed(kind="premise", why=premise)
    if not isinstance(gap, int) or gap <= 0 or not (why or "").strip():
        raise ValueError("allowed(gap=<issue>, why='…'): the issue number, a positive int, and a why")
    return pytest.mark.allowed(kind="gap", issue=gap, why=why)


def _reason(rep) -> str:
    wasxfail = getattr(rep, "wasxfail", None)
    if wasxfail is not None:
        return f"xfail: {wasxfail}"
    if isinstance(rep.longrepr, tuple) and len(rep.longrepr) == 3:
        return str(rep.longrepr[2])
    return str(rep.longrepr)


def judge(item, rep):
    """A test's setup or call report: a skip or an xfail fails unless the test carries the marker. Returns the report."""
    if rep.when not in ("setup", "call") or not rep.skipped:
        return rep
    kind = "xfail" if getattr(rep, "wasxfail", None) is not None else "skip"
    mark = item.get_closest_marker(MARK)
    if mark is not None:
        DECLARED.append((item.nodeid, kind, dict(mark.kwargs)))
        return rep
    rep.outcome = "failed"
    rep.longrepr = f"undeclared {kind} ({_reason(rep)}): {FIX}"
    return rep


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    rep = yield
    return judge(item, rep)


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report():
    """A module that skips as a whole (importorskip at import, a module-level skip): no test carries a mark for it, so it always fails."""
    rep = yield
    if rep.skipped:
        rep.outcome = "failed"
        rep.longrepr = f"undeclared module skip ({_reason(rep)}): move the skip onto the test that needs the premise, or fix the import"
    return rep


def pytest_terminal_summary(terminalreporter) -> None:
    """Both lists of this run: the premises (no issue) and the gaps (their issues)."""
    if not DECLARED:
        return
    premises = [d for d in DECLARED if d[2].get("kind") == "premise"]
    gaps = [d for d in DECLARED if d[2].get("kind") == "gap"]
    terminalreporter.write_sep("-", f"declared skips and xfails: {len(premises)} premises (no issue), {len(gaps)} gaps")
    for nodeid, kind, kw in premises:
        terminalreporter.write_line(f"  premise [{kind}] {nodeid}: {kw['why']}")
    for nodeid, kind, kw in gaps:
        terminalreporter.write_line(f"  gap #{kw['issue']} [{kind}] {nodeid}: {kw['why']}")
