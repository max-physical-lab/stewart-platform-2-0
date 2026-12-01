"""tools/assets-pull.sh: this checkout's built assets are replaced by the other Mac's copy only when that copy is fresh for this checkout
(judged in a staging dir first), a fresh local copy is never overwritten, and a dry run swaps nothing. The sandbox is the lane Box: the
judge is a stub (motion_space.json reads STALE), the other Mac is the fake ssh, which returns remote-assets.tar for the copy."""

import os
import subprocess
from pathlib import Path

import pytest

from tests.lane_box import Box, is_stale, mark_stale, remote_copy
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end



def pull(b: Box, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", str(b.t / "tools" / "assets-pull.sh"), *args, "felix"], cwd=b.repo, env=b.env, capture_output=True, text=True,
                          timeout=60)


def staged(b: Box) -> list[Path]:
    return sorted((b.repo / "design" / "out").glob(".assets-pull.*")) if (b.repo / "design" / "out").exists() else []


def test_fresh_local_assets_are_left_alone_with_no_ssh(tmp_path):
    b = Box(tmp_path)
    remote_copy(b)
    r = pull(b)
    assert r.returncode == 0 and r.stdout == "" and b.ssh_calls() == [], (r.stdout, r.stderr)
    assert not (b.repo / "cad" / "out").exists()  # nothing copied in


def test_a_stale_local_copy_is_replaced_by_a_fresh_one_from_felix(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = pull(b)
    assert r.returncode == 0 and "pulled felix's" in r.stdout, (r.stdout, r.stderr)
    assert not is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n"
    assert (b.repo / "cad" / "out" / "moving_plate.step").read_text() == "step\n"
    assert staged(b) == []  # the staging dir and the replaced copy are gone


def test_a_stale_copy_on_felix_is_refused_and_the_local_assets_stay(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b, stale=True)
    r = pull(b)
    assert r.returncode == 1 and "not fresh for this checkout" in r.stdout and "is stale" in r.stderr, (r.stdout, r.stderr)
    assert is_stale(b) and not (b.repo / "cad" / "out").exists()
    assert staged(b) == []


def test_felix_not_answering_keeps_stale_local_assets_with_exit_69(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    (tmp_path / "ssh-down").touch()
    r = pull(b)
    assert r.returncode == 69 and "not answering ssh" in r.stdout and is_stale(b), (r.stdout, r.stderr)


def test_an_absent_copy_on_felix_is_neutral_when_nothing_is_here(tmp_path):
    """Nothing built here and nothing built there: exit 0, a job runs here as it always did (nothing is protected by refusing)."""
    b = Box(tmp_path)
    for f in (b.repo / "web" / "assets").iterdir():
        f.unlink()
    (b.repo / "web" / "assets").rmdir()
    r = pull(b)
    assert r.returncode == 0 and "none here" in r.stdout and not (b.repo / "web" / "assets").exists(), (r.stdout, r.stderr)


def test_absent_local_assets_take_a_fresh_copy(tmp_path):
    b = Box(tmp_path)
    for f in (b.repo / "web" / "assets").iterdir():
        f.unlink()
    (b.repo / "web" / "assets").rmdir()
    remote_copy(b)
    r = pull(b)
    assert r.returncode == 0 and "pulled" in r.stdout and (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n", (r.stdout, r.stderr)


def test_a_dry_run_judges_the_copy_and_swaps_nothing(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = pull(b, "--dry")
    assert r.returncode == 0 and "a run would pull it" in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and not (b.repo / "cad" / "out").exists() and staged(b) == []


def judge_that_sees_a_build_meanwhile(b: Box) -> None:
    """The judge for the local copy answers stale the first time it is asked and fresh the second (a build finished between the two looks)."""
    (b.t / "judge.sh").write_text(
        f'case "$1" in */repo/web/assets) n=$(cat {b.t}/local-asks 2>/dev/null || echo 0); echo $((n + 1)) > {b.t}/local-asks; '
        '[ "$n" -ge 1 ] && exit 0 ;; esac\n'
        'grep -qx STALE "$1/motion_space.json" && { echo "judge: $1 is stale (test marker)" >&2; exit 1; }; exit 0\n')


def test_a_fresh_local_copy_that_appears_before_the_swap_is_kept(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    judge_that_sees_a_build_meanwhile(b)
    (b.repo / "web" / "assets" / "mine.txt").write_text("built meanwhile\n")  # the copy the build left: never replaced
    r = pull(b)
    assert r.returncode == 0 and "fresh here (another run pulled or built them first)" in r.stdout, (r.stdout, r.stderr)
    assert (b.repo / "web" / "assets" / "mine.txt").read_text() == "built meanwhile\n"
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n" and not (b.repo / "cad" / "out").exists()
    assert staged(b) == []


def test_a_move_that_fails_says_so_and_leaves_the_local_copy_as_it_was(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root moves through a read-only directory")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    web = b.repo / "web"
    os.chmod(web, 0o555)  # web/assets cannot leave web/: the first move fails
    try:
        r = pull(b)
    finally:
        os.chmod(web, 0o755)
    assert r.returncode == 1 and "could not move web/assets into place" in r.stdout and "local copies are as they were" in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n" and not (b.repo / "cad" / "out").exists()
    assert staged(b) == []


def test_a_second_move_that_fails_puts_the_first_back(tmp_path):
    """web/assets is swapped, then cad/out cannot leave cad/: the swap undoes web/assets, so the local pair is what it was."""
    if os.geteuid() == 0:
        pytest.skip("root moves through a read-only directory")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "local.step").write_text("local\n")
    cad = b.repo / "cad"
    os.chmod(cad, 0o555)
    try:
        r = pull(b)
    finally:
        os.chmod(cad, 0o755)
    assert r.returncode == 1 and "could not move cad/out into place" in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n"
    assert (b.repo / "cad" / "out" / "local.step").read_text() == "local\n"


def test_a_lane_job_running_in_this_checkout_blocks_the_swap(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)  # a job of this Mac's lane with its working directory in this checkout
    r = pull(b)
    assert r.returncode == 1 and "a lane job of this checkout is running: nothing taken" in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and not (b.repo / "cad" / "out").exists() and staged(b) == []


def test_a_lane_job_running_elsewhere_does_not_block_the_swap(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    b.hold_lane(elsewhere)  # a job of the lane in another checkout: nothing it reads is swapped
    r = pull(b)
    assert r.returncode == 0 and "pulled felix's" in r.stdout, (r.stdout, r.stderr)
    assert not is_stale(b)
