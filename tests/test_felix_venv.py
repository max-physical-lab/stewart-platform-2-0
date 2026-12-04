"""The keyed venv (tools/felix-venv.sh): the key is the uv.lock hash; a stamped venv is used as it is (no uv call); a missing,
partial or other-key stamp rebuilds; a failed build leaves no stamp; a second ensure finds the stamp. A fake `uv` on PATH counts the builds."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = str(ROOT / "tools" / "felix-venv.sh")
FAKE_UV = """#!/bin/sh
# a fake uv: records each sync, builds the venv dir it is told to, exits with FAKE_UV_RC (default 0)
echo "sync $*" >>"$FAKE_UV_LOG"
if [ "$1" = sync ] && [ "${FAKE_UV_RC:-0}" = 0 ]; then mkdir -p "$UV_PROJECT_ENVIRONMENT/bin" && : >"$UV_PROJECT_ENVIRONMENT/bin/python"; fi
exit "${FAKE_UV_RC:-0}"
"""


def _env(tmp: Path, rc: int = 0) -> dict:
    fake = tmp / "fakebin"
    fake.mkdir(exist_ok=True)
    uv = fake / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    return {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "FAKE_UV_LOG": str(tmp / "uv.log"), "FAKE_UV_RC": str(rc), "SP2_FELIX_SYNC_S": "30"}


def _checkout(tmp: Path, lock: str = "version = 1\n") -> Path:
    co = tmp / "co"
    co.mkdir(exist_ok=True)
    (co / "uv.lock").write_text(lock)
    return co


def _run(args: list[str], cwd: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", SCRIPT, *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


def _builds(tmp: Path) -> int:
    log = tmp / "uv.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_the_key_is_the_lock(tmp_path):
    co = _checkout(tmp_path)
    a = _run(["key", "uv.lock"], co, _env(tmp_path)).stdout.strip()
    assert len(a) == 64 and a == _run(["key", "uv.lock"], co, _env(tmp_path)).stdout.strip()  # stable
    (co / "uv.lock").write_text("version = 2\n")
    assert a != _run(["key", "uv.lock"], co, _env(tmp_path)).stdout.strip()  # a changed lock is a new key


def test_a_build_is_stamped_and_the_next_ensure_uses_it_without_uv(tmp_path):
    co, cache = _checkout(tmp_path), tmp_path / "cache"
    env = _env(tmp_path)
    first = _run(["ensure", str(cache)], co, env)
    assert first.returncode == 0 and _builds(tmp_path) == 1, first.stderr
    venv = Path(first.stdout.strip())
    assert (venv / ".sp2-stamp").read_text().strip() == venv.name  # the stamp names the key
    second = _run(["ensure", str(cache)], co, env)
    assert second.returncode == 0 and "present" in second.stderr and _builds(tmp_path) == 1  # no uv call at all
    assert second.stdout.strip() == str(venv)


def test_a_partial_build_with_no_stamp_is_rebuilt(tmp_path):
    co, cache = _checkout(tmp_path), tmp_path / "cache"
    env = _env(tmp_path)
    first = _run(["ensure", str(cache)], co, env)
    venv = Path(first.stdout.strip())
    (venv / ".sp2-stamp").unlink()  # a build that died before its stamp
    again = _run(["ensure", str(cache)], co, env)
    assert again.returncode == 0 and _builds(tmp_path) == 2 and (venv / ".sp2-stamp").exists()


def test_a_stamp_naming_another_key_is_rebuilt(tmp_path):
    co, cache = _checkout(tmp_path), tmp_path / "cache"
    env = _env(tmp_path)
    venv = Path(_run(["ensure", str(cache)], co, env).stdout.strip())
    (venv / ".sp2-stamp").write_text("0" * 64 + "\n")  # a stamp for some other key
    _run(["ensure", str(cache)], co, env)
    assert _builds(tmp_path) == 2 and (venv / ".sp2-stamp").read_text().strip() == venv.name


def test_a_failed_build_leaves_no_stamp_and_names_its_log(tmp_path):
    co, cache = _checkout(tmp_path), tmp_path / "cache"
    out = _run(["ensure", str(cache)], co, _env(tmp_path, rc=3))
    assert out.returncode == 1 and "did not finish" in out.stderr and "its log:" in out.stderr
    assert not list(cache.glob("*/.sp2-stamp"))  # nothing is stamped: the next run builds again


def test_a_new_lock_is_a_new_venv_and_the_old_one_is_kept(tmp_path):
    co, cache = _checkout(tmp_path), tmp_path / "cache"
    env = _env(tmp_path)
    old = Path(_run(["ensure", str(cache)], co, env).stdout.strip())
    (co / "uv.lock").write_text("version = 9\n")
    new = Path(_run(["ensure", str(cache)], co, env).stdout.strip())
    assert old != new and (old / ".sp2-stamp").exists() and (new / ".sp2-stamp").exists()  # no delete: the old one waits for gc (felix-run runs it)


def test_gc_removes_unused_idle_venvs_keeps_a_used_one_and_report_removes_nothing(tmp_path):
    """#349: a report-only gc let 27 venvs fill felix. An old idle venv goes (with its log), one `ensure` used recently stays, and --report
    (felix-state's read-only dump) names the old one and removes nothing."""
    cache = tmp_path / "cache"
    old, used = cache / ("a" * 64), cache / ("b" * 64)
    for v in (old, used):
        v.mkdir(parents=True)
    (cache / f"{'a' * 64}.log").write_text("build log")
    past = 1_000_000_000  # 2001
    os.utime(old, (past, past))
    os.utime(used, (past, past))
    (used / ".sp2-used").write_text("")  # used now: its directory is old, its last use is not
    out = _run(["gc", str(cache), "2", "--report"], tmp_path, _env(tmp_path))
    assert out.returncode == 0 and str(old) in out.stdout and "would be removed" in out.stdout and str(used) not in out.stdout
    assert old.exists()
    out = _run(["gc", str(cache), "2"], tmp_path, _env(tmp_path))
    assert out.returncode == 0 and f"removed {old}" in out.stdout
    assert not old.exists() and not (cache / f"{'a' * 64}.log").exists() and used.exists()
