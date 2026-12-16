"""tests/junitstamp.py (codemap#1): a pytest run leaves one stamped JUnit report in the folder the code map reads."""

import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from tests import junitstamp

ROOT = Path(__file__).resolve().parent.parent


def pytest_in(tmp: Path, *extra: str, env: dict | None = None) -> subprocess.CompletedProcess:
    (tmp / "test_one.py").write_text("def test_a():\n    pass\n\ndef test_b():\n    assert 1\n")
    e = {k: v for k, v in os.environ.items() if k not in ("PYTEST_CURRENT_TEST", "SP2_JUNIT_DIR", "SP2_NO_JUNIT")} | (
        env or {}
    )
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "tests.junitstamp", "-p", "no:cacheprovider", "-o", "addopts=", str(tmp / "test_one.py"), *extra],
                          cwd=ROOT, env=e, capture_output=True, text=True, timeout=120)  # fmt: skip


def test_a_run_writes_one_report_stamped_with_its_commit_and_finish(tmp_path):
    out = tmp_path / "junit"
    r = pytest_in(tmp_path, env={"SP2_JUNIT_DIR": str(out)})
    assert r.returncode == 0, r.stdout + r.stderr
    (report,) = out.glob("*.xml")
    suite = next(ET.parse(report).getroot().iter("testsuite"))
    props = {p.get("name") or "": p.get("value") or "" for p in suite.iter("property")}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    assert props["commit"] == head and re.fullmatch(r"[0-9a-f]{40}", head)
    assert re.fullmatch(r"[0-9]{10}", props["finished"]) and int(suite.get("tests") or 0) == 2


def _report(folder: Path, name: str, files: list[str], finished: int | None = None) -> Path:
    """A report as the plugin writes it: one passing test per file (classname tests.<stem>), stamped with its finish unless `finished` is None."""
    props = f'<properties><property name="finished" value="{finished}"/></properties>' if finished is not None else ""
    cases = "".join(f'<testcase classname="tests.{f}" name="t"/>' for f in files)
    p = folder / name
    p.write_text(
        f'<testsuites><testsuite name="pytest" tests="{len(files)}" timestamp="2026-12-14T00:00:00">{props}{cases}</testsuite></testsuites>'
    )
    return p


def _tree(tmp: Path, *stems: str) -> Path:
    (tmp / "tests").mkdir(exist_ok=True)
    for s in stems:
        (tmp / "tests" / f"{s}.py").write_text("")
    return tmp


def test_a_report_goes_only_when_every_file_it_ran_has_a_newer_one(tmp_path):
    """#1078: 44 runs of a few files pushed everything else out of the newest 60: now the whole-suite report stays for the files nothing has re-run."""
    root, out = _tree(tmp_path, "a", "b", "c"), tmp_path / "junit"
    out.mkdir()
    whole = _report(out, "0001-1.xml", ["a", "b", "c"], finished=1000)
    for i in range(
        70
    ):  # seventy runs of just a: each supersedes the one before, none can supersede the whole-suite report
        _report(out, f"{2000 + i:04d}-1.xml", ["a"], finished=2000 + i)
    junitstamp.prune(out, root)
    assert whole.exists() and sorted(p.name for p in out.glob("*.xml")) == ["0001-1.xml", "2069-1.xml"]
    _report(out, "3000-1.xml", ["b", "c"], finished=3000)
    junitstamp.prune(out, root)
    assert sorted(p.name for p in out.glob("*.xml")) == [
        "2069-1.xml",
        "3000-1.xml",
    ]  # now a, b and c each have a newer report
    assert sorted(p.name for p in out.glob("*.json")) == [
        "2069-1.cover.json",
        "3000-1.cover.json",
    ]  # the cache goes with its report


def test_the_prune_orders_reports_as_the_reader_does_not_by_name(tmp_path):
    """An unstamped hand-placed report is older than any stamped one (it sorts after the digits by name, and used to be kept for ever); a stamped
    one is ordered by its finish, not its file name."""
    root, out = _tree(tmp_path, "a", "b"), tmp_path / "junit"
    out.mkdir()
    manual = _report(out, "felix-1204.xml", ["a", "b"])
    late_name_early_finish = _report(out, "9999-1.xml", ["a"], finished=1000)
    early_name_late_finish = _report(out, "0001-1.xml", ["a", "b"], finished=2000)
    junitstamp.prune(out, root)
    assert not manual.exists() and not late_name_early_finish.exists() and early_name_late_finish.exists()


def test_a_report_that_does_not_parse_goes_when_an_hour_old_and_files_deleted_since_are_not_kept_for(tmp_path):
    root, out = _tree(tmp_path, "a"), tmp_path / "junit"
    out.mkdir()
    fresh, stale = out / "1-1.xml", out / "2-1.xml"
    fresh.write_text("<testsuites><testsuite")
    stale.write_text("<testsuites><testsuite")
    old = time.time() - 7200
    os.utime(stale, (old, old))
    gone = _report(
        out, "3-1.xml", ["deleted_long_ago"], finished=5
    )  # a file this checkout no longer has: the reader ignores it too
    junitstamp.prune(out, root)
    assert fresh.exists() and not stale.exists() and not gone.exists()  # (a run may be writing the first)


def test_a_report_another_prune_took_since_it_was_listed_does_not_stop_the_run(tmp_path):
    """The race of two pytest sessions starting together: one prune deletes a report between the other's glob and its stat (hub-imports lint,
    INTERNALERROR FileNotFoundError). A dangling link is a name the glob lists whose stat fails the same way."""
    root, out = _tree(tmp_path, "a"), tmp_path / "junit"
    out.mkdir()
    (out / "9-9.xml").symlink_to(tmp_path / "nowhere.xml")
    kept = _report(out, "1-1.xml", ["a"], finished=1)
    junitstamp.prune(out, root)
    assert kept.exists()


def test_a_run_with_its_own_junitxml_or_no_folder_writes_no_report_of_ours(tmp_path):
    out = tmp_path / "junit"
    own = tmp_path / "mine.xml"
    assert pytest_in(tmp_path, f"--junitxml={own}", env={"SP2_JUNIT_DIR": str(out)}).returncode == 0
    assert own.exists() and not out.exists()
    props = {p.get("name") for p in ET.parse(own).getroot().iter("property")}
    assert "finished" not in props  # a caller's own report is stamped by the caller
    assert (
        pytest_in(tmp_path, env={"SP2_NO_JUNIT": "1", "SP2_JUNIT_DIR": str(out)}).returncode == 0 and not out.exists()
    )
    assert (
        pytest_in(tmp_path, env={"PYTEST_CURRENT_TEST": "x (call)"}).returncode == 0
    )  # a pytest inside a test: no folder of its own either
