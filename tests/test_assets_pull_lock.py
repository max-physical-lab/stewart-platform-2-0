"""tools/assets-pull.sh's checkout lock: one pull of a checkout at a time (a second one waits for the first, a wait that runs out is exit 74),
a lock error that is not busy stops at once, and a fresh local copy takes no lock. The sandbox is the lane Box (tests/lane_box.py)."""

import os
import subprocess

import pytest

from tests.allowance import allowed
from tests.assets_pull_box import LOCKF, hold_pull_lock, pull, release_pull_lock, staged
from tests.lane_box import Box, is_stale, mark_stale, remote_copy
from tests.waiting import path_appears


def test_a_second_pull_of_the_checkout_waits_for_the_first(tmp_path):
    """Two pulls of one checkout are one critical section: while another holds the checkout's lock, a pull neither judges nor swaps."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True)
    held, release = tmp_path / "lock-held", tmp_path / "lock-release"
    holder = subprocess.Popen(
        ["sh", str(LOCKF), "-k", str(lock), "sh", "-c", f"touch {held}; while [ ! -e {release} ]; do sleep 0.05; done"]
    )
    try:
        path_appears(held, 20)
        p = subprocess.Popen(
            ["sh", str(b.t / "tools" / "assets-pull.sh"), "felix"],
            cwd=b.repo,
            env=b.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        with pytest.raises(subprocess.TimeoutExpired):
            p.wait(timeout=1.5)  # blocked on the lock
        release.touch()
        out, err = p.communicate(timeout=30)
    finally:
        release.touch()
        holder.wait(10)
    assert p.returncode == 0 and "pulled felix's" in out and not is_stale(b), (out, err)
    assert "waiting (up to 600 s)" in err, err


@allowed(premise="the process is root: mode bits and read-only directories do not bind it")
def test_a_lock_error_other_than_busy_stops_at_once(tmp_path):
    """The lock helper's status 73 (its lock file cannot be opened) is not busy: the helper's own message, then exit 73 (the copy was not judged) with no
    wait. A mode-000 lock file is the real case on every platform (root opens it: skipped)."""
    if os.geteuid() == 0:
        pytest.skip("root opens a mode-000 file")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()
    os.chmod(lock, 0o000)
    r = pull(b)
    assert r.returncode == 73 and "cannot open" in r.stderr and "cannot take the lock" in r.stderr, (
        r.stdout,
        r.stderr,
    )  # (lockf's own text on Darwin, the shim's on Linux)
    assert (
        "not judged" in r.stderr
        and "waiting" not in r.stderr
        and "after" not in r.stderr
        and "still holds" not in r.stderr
    ), r.stderr
    assert is_stale(b) and staged(b) == [] and b.ssh_calls() == []


@pytest.mark.parametrize("wait", ["x", "-1", "1.5"])
def test_a_wait_that_is_not_a_non_negative_integer_is_refused_up_front(tmp_path, wait):
    """SP2_ASSETS_PULL_WAIT_S is checked before anything is judged: a bad value is exit 73 with the variable named, no ssh, no lock, even when
    the local copy is fresh (the lock is not reached)."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = pull(b, SP2_ASSETS_PULL_WAIT_S=wait)
    assert (
        r.returncode == 73
        and "SP2_ASSETS_PULL_WAIT_S must be a non-negative integer" in r.stderr
        and "not judged" in r.stderr
    ), (r.stdout, r.stderr)
    assert (
        is_stale(b)
        and b.ssh_calls() == []
        and staged(b) == []
        and not (b.repo / "design" / "out" / ".assets-pull.lock").exists()
    )
    (tmp_path / "fresh").mkdir()
    fresh = Box(tmp_path / "fresh")  # local assets fresh: still refused, the value is checked before the judging
    remote_copy(fresh)
    r = pull(fresh, SP2_ASSETS_PULL_WAIT_S=wait)
    assert r.returncode == 73 and "must be a non-negative integer" in r.stderr, (r.stdout, r.stderr)


def test_an_unwritable_tmpdir_is_reported_as_the_lock_marker_before_the_lock_is_taken(tmp_path):
    """TMPDIR that does not exist: the marker cannot be made, so the lock is never taken, and the message names the marker's place (not a
    lock error). Exit 73: the copy was not judged."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = pull(b, TMPDIR=str(tmp_path / "no-such-tmpdir"))
    assert r.returncode == 73 and f"cannot create the lock marker in {tmp_path / 'no-such-tmpdir'}" in r.stderr, (
        r.stdout,
        r.stderr,
    )
    assert "cannot take the lock" not in r.stderr and "lockf status" not in r.stderr, r.stderr
    assert is_stale(b) and b.ssh_calls() == [] and staged(b) == []
    assert not (b.repo / "design" / "out" / ".assets-pull.lock").exists()  # lockf never ran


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
    assert r.returncode == 0 and r.stdout == "" and "waiting" not in r.stderr and b.ssh_calls() == [], (
        r.stdout,
        r.stderr,
    )


@allowed(premise="the process is root: mode bits and read-only directories do not bind it")
def test_a_run_whose_lock_file_cannot_be_opened_is_refused_with_exit_73_and_no_job(tmp_path):
    """A lock file lockf cannot open (mode 000): not busy, so the other Mac's copy is not judged. tools/run.sh refuses the job with exit 73,
    dry or not, and the job never runs (no marker, nothing placed)."""
    if os.geteuid() == 0:
        pytest.skip("root opens a mode-000 file")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()
    os.chmod(lock, 0o000)
    try:
        dry = b.run("--dry", "-m", "0.5", "2", "true")
        real = b.run("-m", "0.5", "2", "sh", "-c", "touch ran-marker")
    finally:
        os.chmod(lock, 0o644)
    for r in (dry, real):
        assert r.returncode == 73 and "refused (exit 73)" in r.stderr and "place:" not in r.stdout, (r.stdout, r.stderr)
        assert "cannot take the lock" in r.stderr and "not judged" in r.stderr and "no fresh copy" not in r.stderr, (
            r.stderr
        )
    assert not (b.repo / "ran-marker").exists() and b.stub_args() == [] and b.ssh_calls() == [], (
        real.stdout,
        real.stderr,
    )
    assert is_stale(b)
