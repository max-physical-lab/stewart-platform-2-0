"""The keyed venv (tools/felix-venv.sh): the key is the uv.lock hash; a stamped venv is used as it is (no uv call); a missing,
partial or other-key stamp rebuilds; a failed build leaves no stamp; a second ensure finds the stamp. A fake `uv` on PATH counts the builds."""

from __future__ import annotations

import json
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
    return {
        **os.environ,
        "PATH": f"{fake}:{os.environ['PATH']}",
        "FAKE_UV_LOG": str(tmp / "uv.log"),
        "FAKE_UV_RC": str(rc),
        "SP2_FELIX_SYNC_S": "30",
    }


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
    assert (
        old != new and (old / ".sp2-stamp").exists() and (new / ".sp2-stamp").exists()
    )  # no delete: the old one waits for gc (felix-run runs it)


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
    assert (
        out.returncode == 0
        and str(old) in out.stdout
        and "would be removed" in out.stdout
        and str(used) not in out.stdout
    )
    assert old.exists()
    out = _run(["gc", str(cache), "2"], tmp_path, _env(tmp_path))
    assert out.returncode == 0 and f"removed {old}" in out.stdout
    assert not old.exists() and not (cache / f"{'a' * 64}.log").exists() and used.exists()


# ---- ensure-node (#367): node_modules keyed by package-lock.json, built by `npm ci`, never felix main's ----
FAKE_NPM = """#!/bin/sh
# a fake npm: `npm ci --prefix DIR ...` records the call, writes DIR/node_modules/.package-lock.json (npm's own marker) and exits FAKE_NPM_RC
echo "ci $*" >>"$FAKE_NPM_LOG"
prefix=""
while [ $# -gt 0 ]; do case $1 in --prefix) prefix=$2; shift ;; esac; shift; done
if [ "${FAKE_NPM_RC:-0}" = 0 ]; then mkdir -p "$prefix/node_modules" && : >"$prefix/node_modules/.package-lock.json"; else mkdir -p "$prefix/node_modules"; fi
[ -z "${FAKE_NPM_HANG:-}" ] || { sleep 600 & echo $! >"$FAKE_NPM_HANG.child"; echo $$ >"$FAKE_NPM_HANG"; wait; }  # (a hung install, a child under it)
exit "${FAKE_NPM_RC:-0}"
"""


def _node_env(tmp: Path, rc: int = 0) -> dict:
    fake = tmp / "fakebin"
    fake.mkdir(exist_ok=True)
    npm = fake / "npm"
    npm.write_text(FAKE_NPM)
    npm.chmod(npm.stat().st_mode | stat.S_IXUSR)
    return {
        **os.environ,
        "PATH": f"{fake}:{os.environ['PATH']}",
        "FAKE_NPM_LOG": str(tmp / "npm.log"),
        "FAKE_NPM_RC": str(rc),
        "SP2_FELIX_SYNC_S": "30",
    }


def _node_checkout(tmp: Path, lock: str = '{"lockfileVersion": 3}\n') -> Path:
    co = tmp / "co"
    co.mkdir(exist_ok=True)
    (co / "package.json").write_text("{}\n")
    (co / "package-lock.json").write_text(lock)
    return co


def _npm_builds(tmp: Path) -> int:
    log = tmp / "npm.log"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_link_node_points_a_checkout_at_the_keyed_node_modules_and_keeps_a_real_directory(tmp_path):
    """A deploy's staged checkout has no node_modules, and its asset build runs node (twin/display.py): 12-11, the display bake failed there with
    `Cannot find package 'three'`. link-node is what the run worktrees and the deploy's build_cmd (deploy/ops.json) call."""
    co, cache, env = _node_checkout(tmp_path), tmp_path / "sp2-node", _node_env(tmp_path)
    _run(["link-node", str(cache)], co, env)
    key = _run(["key", "package-lock.json"], co, _env(tmp_path)).stdout.strip()
    assert (co / "node_modules").is_symlink() and os.readlink(co / "node_modules") == str(cache / key / "node_modules")
    _run(["link-node", str(cache)], co, env)  # again: the same link, no second install
    assert _npm_builds(tmp_path) == 1 and (co / "node_modules" / ".package-lock.json").exists()
    own = tmp_path / "own"
    own.mkdir()
    (own / "package.json").write_text("{}\n")
    (own / "package-lock.json").write_text('{"lockfileVersion": 3}\n')
    (own / "node_modules").mkdir()
    _run(["link-node", str(cache)], own, env)
    assert not (own / "node_modules").is_symlink() and not list(
        (own / "node_modules").iterdir()
    )  # its own directory: untouched, nothing linked inside


def test_the_deploy_asset_build_links_node_modules_first():
    """deploy/ops.json's build_cmd runs in a staged checkout (hwc ops deploy.sh, `sh -c`): node_modules must be there before `npm run assets`."""
    cmd = json.loads((ROOT / "deploy" / "ops.json").read_text())["assets"]["build_cmd"]
    assert cmd.index("tools/felix-venv.sh link-node") < cmd.index("npm run assets")


def test_the_node_key_is_the_package_lock(tmp_path):
    co, cache = _node_checkout(tmp_path), tmp_path / "sp2-node"
    venv = Path(_run(["ensure-node", str(cache)], co, _node_env(tmp_path)).stdout.strip())
    assert (
        venv.name == _run(["key", "package-lock.json"], co, _env(tmp_path)).stdout.strip()
    )  # keyed by the lock, not uv.lock
    assert venv.parent == cache and (venv / "node_modules" / ".package-lock.json").exists()


def test_a_node_build_is_stamped_and_the_next_ensure_node_is_present_with_no_npm_call(tmp_path):
    co, cache = _node_checkout(tmp_path), tmp_path / "sp2-node"
    env = _node_env(tmp_path)
    first = _run(["ensure-node", str(cache)], co, env)
    assert first.returncode == 0 and _npm_builds(tmp_path) == 1, first.stderr
    venv = Path(first.stdout.strip())
    assert (venv / ".sp2-stamp").read_text().strip() == venv.name
    second = _run(["ensure-node", str(cache)], co, env)
    assert (
        second.returncode == 0 and "present" in second.stderr and _npm_builds(tmp_path) == 1
    )  # a matching stamp: no rebuild
    assert second.stdout.strip() == str(venv)


def test_a_missing_or_other_key_stamp_rebuilds_the_node_modules(tmp_path):
    co, cache = _node_checkout(tmp_path), tmp_path / "sp2-node"
    env = _node_env(tmp_path)
    venv = Path(_run(["ensure-node", str(cache)], co, env).stdout.strip())
    (venv / ".sp2-stamp").unlink()
    _run(["ensure-node", str(cache)], co, env)
    assert _npm_builds(tmp_path) == 2 and (venv / ".sp2-stamp").read_text().strip() == venv.name
    (venv / ".sp2-stamp").write_text("0" * 64 + "\n")  # a stamp for another lock
    _run(["ensure-node", str(cache)], co, env)
    assert _npm_builds(tmp_path) == 3 and (venv / ".sp2-stamp").read_text().strip() == venv.name


def test_a_stamp_without_npms_marker_is_not_present(tmp_path):
    """A build cut short after the stamp's directory exists but before npm wrote its marker counts as partial: rebuilt, stale files gone."""
    co, cache = _node_checkout(tmp_path), tmp_path / "sp2-node"
    env = _node_env(tmp_path)
    venv = Path(_run(["ensure-node", str(cache)], co, env).stdout.strip())
    (venv / "node_modules" / ".package-lock.json").unlink()
    (venv / "node_modules" / "stale").write_text("left by the partial build")
    again = _run(["ensure-node", str(cache)], co, env)
    assert again.returncode == 0 and _npm_builds(tmp_path) == 2
    assert (venv / "node_modules" / ".package-lock.json").exists() and not (venv / "node_modules" / "stale").exists()


def test_a_failed_npm_ci_removes_the_partial_build_and_leaves_no_stamp(tmp_path):
    co, cache = _node_checkout(tmp_path), tmp_path / "sp2-node"
    out = _run(["ensure-node", str(cache)], co, _node_env(tmp_path, rc=3))
    assert out.returncode == 1 and "did not finish" in out.stderr and "its log:" in out.stderr
    assert not list(cache.glob("*/.sp2-stamp")) and not list(cache.glob("*/node_modules"))  # the partial tree is gone
    assert not [p for p in cache.glob("*") if p.is_dir()]  # no venv directory: the log and the lock beside it may stay


def test_gc_over_the_sp2_node_cache_removes_an_idle_node_home_and_keeps_the_used_one(tmp_path):
    cache = tmp_path / "sp2-node"
    old, used = cache / ("c" * 64), cache / ("d" * 64)
    for v in (old, used):
        (v / "node_modules").mkdir(parents=True)
        os.utime(v, (1_000_000_000, 1_000_000_000))
    (used / ".sp2-used").write_text("")
    out = _run(["gc", str(cache), "2"], tmp_path, _env(tmp_path))
    assert out.returncode == 0 and f"removed {old}" in out.stdout
    assert not old.exists() and used.exists()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[
        :1
    ] not in ("Z", "")


def _hung(tmp_path):
    co, cache, hang = _node_checkout(tmp_path), tmp_path / "sp2-node", tmp_path / "npm.pid"
    return co, cache, hang, {**_node_env(tmp_path), "FAKE_NPM_HANG": str(hang)}


def test_an_install_past_its_bound_is_killed_with_its_children_and_leaves_no_stamp(tmp_path):
    """The bound kills the install's whole tree (alarm-then-exec killed only the sh: an orphaned npm ci kept writing the key's directory)."""
    co, cache, hang, env = _hung(tmp_path)
    out = _run(["ensure-node", str(cache)], co, {**env, "SP2_FELIX_SYNC_S": "2"})
    assert out.returncode == 1 and "did not finish" in out.stderr
    npm, child = int(hang.read_text()), int(Path(f"{hang}.child").read_text())
    assert not _alive(npm) and not _alive(child)
    assert not list(cache.glob("*/.sp2-stamp"))


def test_a_build_killed_with_its_callers_group_takes_the_install_along(tmp_path):
    """The lock holder killed whole (its process group): the install is in that group, so it dies too and leaves no writer behind the
    released lock (an install moved to a group of its own outlived it, review r2)."""
    import signal
    import time

    co, cache, hang, env = _hung(tmp_path)
    p = subprocess.Popen(
        ["sh", SCRIPT, "ensure-node", str(cache)],
        cwd=co,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    end = time.time() + 20
    while not Path(f"{hang}.child").exists():
        assert time.time() < end, "the fake install never started"
        time.sleep(0.05)
    npm, child = int(hang.read_text()), int(Path(f"{hang}.child").read_text())
    os.killpg(p.pid, signal.SIGKILL)
    p.wait(10)
    end = time.time() + 5
    while (_alive(npm) or _alive(child)) and time.time() < end:
        time.sleep(0.05)
    assert not _alive(npm) and not _alive(child)
