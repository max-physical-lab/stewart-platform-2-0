"""tools/assets-pull.sh: this checkout's built assets are replaced by the other Mac's copy only when that copy is fresh for this checkout
(judged in a staging dir first), a fresh local copy is never overwritten, and a dry run swaps nothing. The sandbox is the lane Box: the
judge is a stub (motion_space.json reads STALE), the other Mac is the fake ssh, which returns remote-assets.tar for the copy."""

import subprocess
from pathlib import Path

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
