"""pytest plugin: every test's end as it happens, one line, so a run that is cut short still says what it saw."""
import os
def pytest_runtest_logreport(report):
    if hasattr(report, "node") or not os.environ.get("PYTEST_XDIST_WORKER"):
        bad = report.failed
        if bad or report.when == "call":
            with open(os.environ["MUTLOG"], "a") as f: f.write(f"{'red' if bad else report.outcome}\t{report.nodeid}\n")
def pytest_collectreport(report):
    if report.failed and not os.environ.get("PYTEST_XDIST_WORKER"):
        with open(os.environ["MUTLOG"], "a") as f: f.write(f"red\t{report.nodeid}::(import)\n")
