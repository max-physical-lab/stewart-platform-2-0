"""tests/junitstamp.py (codemap#1): a pytest run leaves one stamped JUnit report in the folder the code map reads."""

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pytest_in(tmp: Path, *extra: str, env: dict | None = None) -> subprocess.CompletedProcess:
    (tmp / "test_one.py").write_text("def test_a():\n    pass\n\ndef test_b():\n    assert 1\n")
    e = {k: v for k, v in os.environ.items() if k not in ("PYTEST_CURRENT_TEST", "SP2_JUNIT_DIR", "SP2_NO_JUNIT")} | (env or {})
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


def test_the_reports_accumulate_and_only_the_newest_are_kept(tmp_path):
    out = tmp_path / "junit"
    out.mkdir()
    for i in range(65):
        (out / f"{1000 + i:012d}-1.xml").write_text("<testsuites/>")
    assert pytest_in(tmp_path, env={"SP2_JUNIT_DIR": str(out)}).returncode == 0
    names = sorted(p.name for p in out.glob("*.xml"))
    assert len(names) == 61  # the newest 60 old ones after the prune, plus this run's
    assert names[0] == f"{1005:012d}-1.xml" and not (out / f"{1000:012d}-1.xml").exists()


def test_a_run_with_its_own_junitxml_or_no_folder_writes_no_report_of_ours(tmp_path):
    out = tmp_path / "junit"
    own = tmp_path / "mine.xml"
    assert pytest_in(tmp_path, f"--junitxml={own}", env={"SP2_JUNIT_DIR": str(out)}).returncode == 0
    assert own.exists() and not out.exists()
    props = {p.get("name") for p in ET.parse(own).getroot().iter("property")}
    assert "finished" not in props  # a caller's own report is stamped by the caller
    assert pytest_in(tmp_path, env={"SP2_NO_JUNIT": "1", "SP2_JUNIT_DIR": str(out)}).returncode == 0 and not out.exists()
    assert pytest_in(tmp_path, env={"PYTEST_CURRENT_TEST": "x (call)"}).returncode == 0  # a pytest inside a test: no folder of its own either
