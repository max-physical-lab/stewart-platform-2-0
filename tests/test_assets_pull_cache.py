"""tools/assets-pull.sh: one download of a copy per Mac, kept by its contents. Every checkout that wants it waits for that download; a failed one
or one of a source that changed meanwhile is kept for nobody. The other Mac is assets_pull_box.peer_checkout (its commands run for real)."""

import subprocess
from pathlib import Path

from tests.assets_pull_box import peer_checkout, pull
from tests.lane_box import Box, is_stale, mark_stale


def fresh_peer(b: Box) -> Path:
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "motion_space.json").write_text("peer-space\n")
    (peer / "web" / "assets" / "rig.json").write_text("peer\n")
    return peer


def before_the_transfer(b: Box, do: str) -> None:
    """The fake felix runs `do` (sh, in its checkout) as each transfer starts."""
    stub = b.t / "bin" / "ssh"
    peer = b.t / "peer-home" / "project" / "max-physical-lab" / "stewart-platform-2-0"
    stub.write_text(
        stub.read_text().replace(
            'case "$*" in', f'case "$last" in *"tar -c"*) cd {peer} && {{ {do}; }} ;; esac\ncase "$*" in', 1
        )
    )


def transfers(b: Box) -> list[str]:
    return [c for c in b.ssh_calls() if "tar -c" in c]


def kept(b: Box) -> list[str]:
    """What the cache holds beside its locks: finished parts and downloads left behind."""
    return sorted(
        p.name for p in (b.t / "home" / ".cache" / "sp2-assets-pulled").glob("*/*") if not p.name.endswith(".lock")
    )


def test_two_checkouts_that_want_one_copy_download_it_once_and_gzipped(tmp_path):
    """12-13: five pulls of one 138 MB copy ran at the same time, 15 minutes each."""
    b = Box(tmp_path)
    mark_stale(b)
    fresh_peer(b)
    before_the_transfer(b, "sleep 1")  # long enough for the second pull to arrive while the first downloads
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(b.repo), str(other)], check=True, env=b.env)
    (other / "web" / "assets").mkdir(parents=True, exist_ok=True)
    (other / "web" / "assets" / "motion_space.json").write_text("STALE\n")
    run = ["sh", str(b.t / "tools" / "assets-pull.sh"), "felix"]
    both = [
        subprocess.Popen(run, cwd=d, env=b.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for d in (b.repo, other)
    ]
    said = [p.communicate(timeout=60) for p in both]
    assert [p.returncode for p in both] == [0, 0], said
    assert len(transfers(b)) == 2 and all("tar -czf" in c for c in transfers(b)), transfers(
        b
    )  # the leaf files once, the whole copy once
    for d in (b.repo, other):
        assert (d / "web" / "assets" / "motion_space.json").read_text() == "peer-space\n"


def test_a_failed_download_is_kept_for_nobody_and_tried_again(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    fresh_peer(b)
    working = (b.t / "bin" / "ssh").read_text()
    before_the_transfer(b, "exit 255")
    r = pull(b)
    assert r.returncode == 73 and "did not transfer" in r.stderr and kept(b) == [], (r.stderr, kept(b))
    (b.t / "bin" / "ssh").write_text(working)
    r = pull(b)
    assert r.returncode == 0 and not is_stale(b) and kept(b) == ["leaf", "whole"], (r.stderr, kept(b))


def test_a_source_that_changes_while_it_is_taken_is_not_kept_under_its_old_contents(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    fresh_peer(b)
    before_the_transfer(b, "echo more >> web/assets/motion_space.json")
    r = pull(b)
    assert r.returncode == 0 and not is_stale(b) and kept(b) == [], (r.stdout, r.stderr, kept(b))
