"""tools/assets-pull.sh's checkout lock: one pull of a checkout at a time (a second one waits for the first, a wait that runs out is exit 74),
a lock error that is not busy stops at once, and a fresh local copy takes no lock. The sandbox is the lane Box (tests/lane_box.py)."""

import subprocess

import pytest

from tests.assets_pull_box import hold_pull_lock, pull, release_pull_lock, staged
from tests.lane_box import Box, is_stale, mark_stale, remote_copy
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end
from tests.waiting import path_appears


def test_a_second_pull_of_the_checkout_waits_for_the_first(tmp_path):
    """Two pulls of one checkout are one critical section: while another holds the checkout's lock, a pull neither judges nor swaps."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True)
    held, release = tmp_path / "lock-held", tmp_path / "lock-release"
    holder = subprocess.Popen(["lockf", "-k", str(lock), "sh", "-c", f"touch {held}; while [ ! -e {release} ]; do sleep 0.05; done"])
    try:
        path_appears(held, 20)
        p = subprocess.Popen(["sh", str(b.t / "tools" / "assets-pull.sh"), "felix"], cwd=b.repo, env=b.env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        with pytest.raises(subprocess.TimeoutExpired):
            p.wait(timeout=1.5)  # blocked on the lock
        release.touch()
        out, err = p.communicate(timeout=30)
    finally:
        release.touch()
        holder.wait(10)
    assert p.returncode == 0 and "pulled felix's" in out and not is_stale(b), (out, err)
    assert "waiting (up to 600 s)" in err, err


def test_a_lock_error_other_than_busy_stops_at_once(tmp_path):
    """lockf's status 73 (its lock file cannot be opened) is not busy: lockf's own message, then exit 1 with no wait."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    Box.write(b.t / "bin" / "lockf", 'echo "lockf: cannot open the lock (test)" >&2\nexit 73\n')
    r = pull(b)
    assert r.returncode == 1 and "lockf: cannot open the lock (test)" in r.stderr and "cannot take the lock" in r.stderr, (r.stdout, r.stderr)
    assert "waiting" not in r.stderr and "after" not in r.stderr and "still holds" not in r.stderr, r.stderr
    assert is_stale(b) and staged(b) == []


def test_a_lock_still_held_after_the_wait_is_exit_74_and_takes_nothing(tmp_path):
    """The wait bound is SP2_ASSETS_PULL_WAIT_S (1 s here): a lock still held then is exit 74, which says nothing about felix's copy."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    holder = hold_pull_lock(b)
    try:
        r = pull(b, SP2_ASSETS_PULL_WAIT_S="1")
    finally:
        release_pull_lock(b, holder)
    assert r.returncode == 74 and r.stdout == "" and "after 1 s" in r.stderr, (r.stdout, r.stderr)
    assert "no fresh copy" not in r.stderr and "not fresh" not in r.stderr, r.stderr
    assert is_stale(b) and not (b.repo / "cad" / "out").exists() and staged(b) == []


def test_a_run_whose_checkout_lock_stays_held_is_refused_with_exit_74(tmp_path):
    """tools/run.sh does not run the job on the stale products when the pull's lock stays held: exit 74, the reason on stderr, dry or not."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    holder = hold_pull_lock(b)
    try:
        dry = b.run("--dry", "-m", "0.5", "2", "true", SP2_ASSETS_PULL_WAIT_S="1")
        real = b.run("-m", "0.5", "2", "sh", "-c", "touch ran-marker", SP2_ASSETS_PULL_WAIT_S="1")
    finally:
        release_pull_lock(b, holder)
    for r in (dry, real):
        assert r.returncode == 74 and "refused (exit 74)" in r.stderr and "place:" not in r.stdout, (r.stdout, r.stderr)
        assert "no fresh copy" not in r.stderr and "not run" in r.stderr, r.stderr
    assert not (b.repo / "ran-marker").exists() and b.stub_args() == [], (real.stdout, real.stderr)


def test_a_fresh_local_copy_is_judged_without_taking_the_lock(tmp_path):
    """The no-op path: a fresh local copy returns at once, with no lock taken (a pull holding the lock would block it)."""
    b = Box(tmp_path)
    remote_copy(b)
    holder = hold_pull_lock(b)
    try:
        r = pull(b)
    finally:
        release_pull_lock(b, holder)
    assert r.returncode == 0 and r.stdout == "" and "waiting" not in r.stderr and b.ssh_calls() == [], (r.stdout, r.stderr)
