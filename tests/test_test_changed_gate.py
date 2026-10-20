"""tools/test-changed.sh keeps the remote pytest log of a failed run (design/out/gate/<stamp>-remote.log): a terminal shows only its
tail, so the E lines of the failed tests would be lost. Run in a scratch git repo with stub tools, uv and node."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "test-changed.sh"
LOG = "E   AssertionError: the failing assertion\nFAILED tests/test_a.py::test_x\n1 failed in 3.00s\n"


def _run(tmp: Path, cloud_exit: int):
    (tmp / "tools").mkdir()
    (tmp / "tests").mkdir()
    (tmp / "bin").mkdir()
    (tmp / "tests" / "test_a.py").write_text("def test_x():\n    pass\n")
    (tmp / "tools" / "test-gb.txt").write_text("")
    (tmp / "tools" / "lane-remote.sh").write_text("exit 0\n")  # --available
    (tmp / "tools" / "cloud-run.sh").write_text(f"printf '{LOG}'\nexit {cloud_exit}\n")
    (tmp / "bin" / "uv").write_text(
        '#!/bin/sh\ncase "$*" in *"--why"*) echo tests/test_a.py ;; *"--heavy"*) exit 1 ;; esac\nexit 0\n')
    (tmp / "bin" / "node").write_text("#!/bin/sh\nexit 0\n")
    for f in (tmp / "bin").iterdir():
        f.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    return subprocess.run(["sh", str(SCRIPT), "--remote"], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)


def test_a_failed_remote_pytest_keeps_its_whole_log_and_prints_the_path(tmp_path):
    r = _run(tmp_path, 1)
    assert r.returncode == 1, (r.stdout, r.stderr)
    logs = list((tmp_path / "design" / "out" / "gate").glob("*-remote.log"))
    assert len(logs) == 1 and "E   AssertionError: the failing assertion" in logs[0].read_text()
    assert f"design/out/gate/{logs[0].name}" in r.stderr
    assert "E   AssertionError" in r.stdout  # still shown in full as before


def test_a_passing_remote_pytest_leaves_no_log_behind(tmp_path):
    r = _run(tmp_path, 0)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert not (tmp_path / "design").exists()
