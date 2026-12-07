"""tests/conftest.py `_no_child_left_running` (#402): a module ends the multiprocessing children it made. Run on tiny modules in a pytest of
their own (the guard is a fixture: its verdict is a module's error), so a guard that never fires, or fires on the one child kept on purpose,
is seen here."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CONFTEST = "from tests.conftest import _no_child_left_running  # noqa: F401  (the fixture under test, autouse for the module)\n"
SPAWN = "import multiprocessing as mp, time\n\n\ndef nap():\n    time.sleep(60)\n\n\ndef make():\n    p = mp.get_context('spawn').Process(target=nap, name='a child', daemon=True)\n    p.start()\n    return p\n\n\n"


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "conftest.py").write_text(CONFTEST)
    (tmp_path / "test_inner.py").write_text(SPAWN + body)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", str(tmp_path / "test_inner.py")],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_child_a_module_leaves_is_ended_and_fails_the_module(tmp_path):
    out = _run(tmp_path, "def test_leaks():\n    assert make().is_alive()\n")
    assert out.returncode != 0 and "1 child process(es) left running: a child" in out.stdout, out.stdout[-1500:]


def test_a_child_the_module_closes_is_not_a_leak(tmp_path):
    out = _run(tmp_path, "def test_closes():\n    p = make()\n    p.terminate()\n    p.join(10)\n")
    assert out.returncode == 0, out.stdout[-1500:]


def test_a_module_scoped_owner_that_closes_after_the_tests_is_not_a_leak(tmp_path):
    body = "import pytest\n\n\n@pytest.fixture(scope='module')\ndef owner():\n    p = make()\n    yield p\n    p.terminate()\n    p.join(10)\n\n\ndef test_uses_it(owner):\n    assert owner.is_alive()\n"
    out = _run(tmp_path, body)
    assert out.returncode == 0, out.stdout[-1500:]


def test_the_certify_workers_child_is_kept_on_purpose(tmp_path):
    body = (
        "def test_certify_keeps_one():\n"
        "    from host.safety import certify\n"
        "    from host.base.worker import Worker\n\n"
        "    certify.WORKERS['sig'] = Worker('host.tools.inspect:Served')  # (what certify.worker(signature) keeps for the process)\n"
    )
    out = _run(tmp_path, body)
    assert out.returncode == 0, out.stdout[-1500:]
