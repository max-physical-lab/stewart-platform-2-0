"""One pytest process that runs part of a test file and says exactly which of its tests ran, and what each cost (a pytest plugin:
`-p tests.part --part <file>`, given by source/cloudgreen.py).

<file> holds JSON: {} (every test), {"only": [node ids]} or {"but": [node ids]} (every test except these, so one part of a divided file
takes the tests nobody has timed yet). `<file>.out` is written when the session ends:

    all      a digest of every node id the file has in the default and slow tiers, whichever part this is: parts of one file fit together
             only when it is the same, and together they are the file only when their node ids give it (source/cloudplan.py digest)
    tests    {node id: [seconds, shared, ...]} of the tests that passed, or failed as expected: those ran, and what they are marked for is no
             matter of the machine; the seconds leave out the shared fixtures' setup
    skipped  the node ids of those that were skipped
    red      the node ids of those that failed
    shared   {shared: seconds} the setup of each fixture that serves more than one test (module, class, package or session scope)"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from source.cloudplan import digest

CHEAP = 0.2  # s: a shared fixture set up faster than this is part of the start of any run, and is not worth a name


def shared_key(item: pytest.Item, name: str, scope: str) -> str:
    """One setup of a shared fixture: its name, the parameter `item` takes it with, and the class for a class's own."""
    call = getattr(item, "callspec", None)
    index = call.indices.get(name) if call else None
    of_class = item.nodeid.rpartition("::")[0].partition("::")[2] if scope == "class" else ""
    return name + (f"[{index}]" if index is not None else "") + (f"@{of_class}" if of_class else "")


class Part:
    def __init__(self, spec: Path):
        self.spec = spec
        self.every: list[str] = []
        self.items: list[pytest.Item] = []
        self.item: pytest.Item | None = None
        self.seconds: dict[str, float] = {}
        self.outcome: dict[str, str] = {}
        self.scopes: dict[str, str] = {}
        self.shared: dict[str, float] = {}
        self.inner = [0.0]  # the time the shared fixtures set up inside the one that is being set up took

    @pytest.hookimpl(trylast=True)  # after -m took out the tests of the other tiers
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        want = json.loads(self.spec.read_text())
        self.every = [i.nodeid for i in items]
        only, but = want.get("only"), set(want.get("but", ()))
        keep = [i for i in items if (i.nodeid in only if only is not None else i.nodeid not in but)]
        if len(keep) < len(items):
            kept = set(keep)
            config.hook.pytest_deselected(items=[i for i in items if i not in kept])
            items[:] = keep
        self.items = keep

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        self.item = item

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef: pytest.FixtureDef, request: pytest.FixtureRequest):
        if fixturedef.scope == "function" or self.item is None:
            return (yield)
        self.inner.append(0.0)
        t0 = time.perf_counter()
        try:
            return (yield)
        finally:
            took = time.perf_counter() - t0
            own = took - self.inner.pop()
            self.inner[-1] += took
            if own >= CHEAP:
                self.scopes[fixturedef.argname] = fixturedef.scope
                key = shared_key(self.item, fixturedef.argname, fixturedef.scope)
                self.shared[key] = own
                self.seconds[self.item.nodeid] = self.seconds.get(self.item.nodeid, 0.0) - own

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        now = "red" if report.failed else "skipped" if report.skipped and not hasattr(report, "wasxfail") else "tests"
        self.seconds[report.nodeid] = self.seconds.get(report.nodeid, 0.0) + report.duration
        was = self.outcome.get(report.nodeid, "tests")
        self.outcome[report.nodeid] = min(
            was, now
        )  # "red" < "skipped" < "tests": the worst of setup, call and teardown

    def needs(self, item: pytest.Item) -> list[str]:
        names = getattr(item, "fixturenames", ())
        return [k for n in names if n in self.scopes and (k := shared_key(item, n, self.scopes[n])) in self.shared]

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if getattr(session.config.option, "collectonly", False):
            return  # a collect-only session ran nothing: it must not overwrite the answer of the run that did (#2078)
        by = {
            what: [i for i in self.items if self.outcome.get(i.nodeid) == what] for what in ("tests", "skipped", "red")
        }
        out = {
            "all": digest(self.every),
            "tests": {i.nodeid: [round(max(self.seconds[i.nodeid], 0.0), 2), *self.needs(i)] for i in by["tests"]},
            "skipped": [i.nodeid for i in by["skipped"]],
            "red": [i.nodeid for i in by["red"]],
            "shared": {k: round(s, 2) for k, s in self.shared.items()},
        }
        self.spec.with_name(self.spec.name + ".out").write_text(json.dumps(out))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--part", type=Path, help="the JSON file that names this run's part of the test file (tests/part.py)"
    )


def pytest_configure(config: pytest.Config) -> None:
    if (spec := config.getoption("--part")) is not None:
        config.pluginmanager.register(Part(spec), "part")
