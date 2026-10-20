"""The code reaches the box without this machine's uplink when GitHub has it (tools/cloud-ship.sh `_ship_base`): the box
fetches the commit with a read-only deploy key and the uncommitted changes go as a `git diff --binary` patch of KB.
An unpushed commit still goes as a git bundle. Runs against the fake box of lane_remote_box.py."""

import subprocess

from lane_remote_box import Box, git

SHA = "[0-9a-f]{40}"


def _pushed(b: Box) -> str:
    """The scratch repo has a GitHub origin and its HEAD is on a remote-tracking ref (as after `git push`)."""
    git(b.repo, "remote", "add", "origin", "https://github.com/test/x.git")
    git(b.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return subprocess.run(["git", "-C", str(b.repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def test_a_pushed_head_is_fetched_by_the_box_from_github_not_bundled(tmp_path):
    b = Box(tmp_path)
    head = _pushed(b)
    code, reason, err = b.run("echo", FAKE_NEED_CODE="1")
    assert (code, reason) == (0, ""), err
    assert b.count("gitfetch") == 1 and b.count("bundle") == 0 and b.count("patch") == 0, err
    assert f"{head} git@github.com:test/x.git" in (b.fake / "gitfetch.log").read_text()
    assert "-- prep lane-work-" in (b.fake / "prep.log").read_text() and f" {head} none" in (b.fake / "prep.log").read_text()


def test_uncommitted_changes_ship_as_a_patch_on_the_pushed_base(tmp_path):
    b = Box(tmp_path)
    head = _pushed(b)
    (b.repo / "a.txt").write_text("a\nchanged\n")
    (b.repo / "new.txt").write_text("brand new\n")  # untracked: part of the work commit, so of the patch
    code, reason, err = b.run("echo")
    assert (code, reason) == (0, ""), err
    patch = (b.fake / "patch").read_text()
    assert "+changed" in patch and "+brand new" in patch and "new file mode" in patch
    assert b.count("patch") == 1 and b.count("bundle") == 0 and b.count("gitfetch") == 0  # the box had the base
    assert f" {head} none patch-" in (b.fake / "prep.log").read_text()


def test_a_commit_github_does_not_have_goes_as_a_bundle(tmp_path):
    b = Box(tmp_path)
    git(b.repo, "remote", "add", "origin", "https://github.com/test/x.git")  # no remote-tracking ref: nothing is pushed
    code, reason, err = b.run("echo", FAKE_NEED_CODE="1")
    assert (code, reason) == (0, ""), err
    assert b.count("bundle") == 1 and b.count("gitfetch") == 0 and b.count("patch") == 0, err


def test_a_github_fetch_that_fails_falls_back_to_the_bundle(tmp_path):
    b = Box(tmp_path)
    _pushed(b)
    (b.repo / "a.txt").write_text("a\nchanged\n")
    code, reason, err = b.run("echo", FAKE_NEED_CODE="1", FAKE_GITFETCH_FAIL="1")
    assert (code, reason) == (0, ""), err
    assert b.count("gitfetch") == 1 and b.count("bundle") == 1 and b.count("patch") == 0, err  # the bundle carries the work commit itself


def test_a_big_patch_goes_through_s3_not_the_ssh_pipe(tmp_path):
    b = Box(tmp_path)
    _pushed(b)
    (b.repo / "a.txt").write_text("a\n" + "line\n" * 100)
    code, reason, err = b.run("echo", SP2_PATCH_MAX="10")
    assert (code, reason) == (0, ""), err
    assert b.count("patch") == 0 and b.count("patchget") == 1 and list((b.fake / "s3" / "patches").glob("*.diff")), err


def test_legacy_mode_always_bundles(tmp_path):
    b = Box(tmp_path)
    _pushed(b)
    code, reason, err = b.run("echo", FAKE_NEED_CODE="1", SP2_SHIP_LEGACY="1")
    assert (code, reason) == (0, ""), err
    assert b.count("bundle") == 1 and b.count("gitfetch") == 0, err
