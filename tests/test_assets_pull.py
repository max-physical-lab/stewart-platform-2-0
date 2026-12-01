"""tools/assets-pull.sh: this checkout's built assets are replaced by the other Mac's copy only when that copy is fresh for this checkout
(judged in a staging dir first), a fresh local copy is never overwritten, and a dry run swaps nothing. The sandbox is the lane Box: the
judge is a stub (motion_space.json reads STALE), the other Mac is the fake ssh, which returns remote-assets.tar for the copy."""

import os
import subprocess
from pathlib import Path

import pytest

from tests.lane_box import Box, is_stale, mark_stale, remote_copy
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end
from tests.waiting import path_appears



def pull(b: Box, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", str(b.t / "tools" / "assets-pull.sh"), *args, "felix"], cwd=b.repo, env=b.env, capture_output=True, text=True,
                          timeout=60)


def staged(b: Box) -> list[Path]:
    """The staging dirs left under design/out (the lock file is there too, and is not one)."""
    return sorted(p for p in (b.repo / "design" / "out").glob(".assets-pull.*") if p.is_dir()) if (b.repo / "design" / "out").exists() else []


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
    assert r.returncode == 75 and "a lane job of this checkout is running: nothing taken" in r.stdout, (r.stdout, r.stderr)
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


def test_two_lane_jobs_in_this_checkout_block_the_swap(tmp_path):
    """Two jobs of the lane in one checkout: the busy scan must see both (their pids go to awk as one space-separated list)."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)
    b.hold_more(b.repo)
    r = pull(b)
    assert r.returncode == 75 and "nothing taken" in r.stdout and is_stale(b) and not (b.repo / "cad" / "out").exists(), (r.stdout, r.stderr)
    assert "awk:" not in r.stderr and staged(b) == [], r.stderr


def test_fresh_local_assets_place_the_job_as_before(tmp_path):
    """Fresh here (assets-pull exit 0): run.sh goes on to its felix-first placement; nothing on the busy path (set -u) stops it."""
    b = Box(tmp_path)
    r = b.run("--dry", "-m", "0.5", "1", "true")
    assert r.returncode == 0 and "place:" in r.stdout and "unbound" not in r.stderr, (r.stdout, r.stderr)


def test_a_busy_checkout_sends_the_job_to_felix_in_run_and_in_the_dry_verdict(tmp_path):
    """The peer's copy is fresh but a job of this checkout runs here: run.sh places the job on felix (fits now, or queued there when it is
    full) and never runs it here on the stale products."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert r.returncode == 0 and "place: felix" in r.stdout and "its copy is fresh" in r.stdout, (r.stdout, r.stderr)
    r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[:1] == ["REMOTE=felix"] and "lane: 2 of" not in r.stderr, (r.stdout, r.stderr)
    assert is_stale(b)
    b.set_remote(0, 2.0)  # felix full: the job queues there, not here
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert r.returncode == 0 and "place: felix" in r.stdout and "queued there" in r.stdout, (r.stdout, r.stderr)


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
    assert "waiting (up to 10 min)" in err, err


def test_a_rollback_move_that_fails_does_not_nest_the_old_copy(tmp_path):
    """cad/out cannot be moved, so web/assets is rolled back; its first move (the placed copy out of web/assets) fails. The replaced copy must
    not then move into the placed one, and the staging dir (which holds the replaced copy) is kept."""
    if os.geteuid() == 0:
        pytest.skip("root moves through a read-only directory")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "local.step").write_text("local\n")
    Box.write(b.t / "bin" / "mv", 'case "$*" in *new-web-assets*) echo "mv: refused (test)" >&2; exit 1 ;; esac\nexec /bin/mv "$@"\n')
    cad = b.repo / "cad"
    os.chmod(cad, 0o555)
    try:
        r = pull(b)
    finally:
        os.chmod(cad, 0o755)
    assert r.returncode == 1 and "a rollback move failed" in r.stdout, (r.stdout, r.stderr)
    web = b.repo / "web" / "assets"
    assert (web / "rig.json").read_text() == "peer\n" and not (web / "old-web-assets").exists(), sorted(p.name for p in web.iterdir())
    kept = [d for d in staged(b) if d.is_dir()]
    assert len(kept) == 1 and (kept[0] / "old-web-assets" / "rig.json").read_text() == "{}\n", (r.stdout, r.stderr)


def test_a_transfer_cut_midway_is_not_reported_as_no_built_assets(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    Box.write(b.t / "bin" / "ssh", f'echo "$*" >> {b.t}/ssh-calls\ncat > /dev/null\n'
              f'case "$*" in *"tar -cf"*) head -c 2048 {b.t}/remote-assets.tar; exit 255 ;; esac\nexit 0\n')
    r = pull(b)
    assert r.returncode == 1 and "did not transfer" in r.stdout and "no built assets" not in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == []


def peer_checkout(b: Box) -> Path:
    """Felix's checkout, with the fake ssh running the transfer's command (`tar -cf` of the step's paths) as the shell there would: HOME is a
    peer home holding the checkout, so the peer's side of the step runs for real. Returns the checkout to fill."""
    home = b.t / "peer-home"
    Box.write(b.t / "bin" / "ssh", f'echo "$*" >> {b.t}/ssh-calls\ncat > /dev/null\n'
              'for last; do :; done\n'
              f'case "$*" in *"tar -cf"*) env HOME={home} sh -c "$last" ;; *) exit 0 ;; esac\n')
    peer = home / "project" / "max-physical-lab" / "stewart-platform-2-0"
    peer.mkdir(parents=True)
    return peer


def test_a_peer_without_cad_out_takes_the_local_one_out(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "rig.json").write_text("peer\n")
    (peer / "web" / "assets" / "motion_space.json").write_text("peer-space\n")
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "old.step").write_text("old\n")  # never judged for this checkout: it goes with the swap
    r = pull(b)
    assert r.returncode == 0 and "pulled felix's web/assets (fresh for this checkout); cad/out taken out here" in r.stdout, (r.stdout, r.stderr)
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n" and not (b.repo / "cad" / "out").exists()
    assert staged(b) == []


def test_a_peer_with_none_of_the_leaf_files_says_it_has_no_built_assets(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "other.bin").write_text("x\n")  # web/assets is there, none of the four leaf files
    r = pull(b)
    assert r.returncode == 1 and "felix has no built assets to copy" in r.stdout and "did not transfer" not in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == []


def test_a_placement_that_reports_failure_is_restored_in_place_without_nesting(tmp_path):
    """The move that places cad/out succeeds and then reports failure, so restore() runs while the placed copy is still in place. It must leave
    the replaced copy in the staging dir (kept) instead of moving it into the placed copy."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    cad = b.repo / "cad" / "out"
    cad.mkdir(parents=True)
    (cad / "local.step").write_text("local\n")
    Box.write(b.t / "bin" / "mv", r'''case "$*" in *.assets-pull.*/cad/out\ *) /bin/mv "$@" || exit 1; echo "mv: placed, then reported failure (test)" >&2; exit 1 ;; esac
exec /bin/mv "$@"
''')
    r = pull(b)
    assert r.returncode == 1 and "is in place" in r.stderr and "a rollback move failed" in r.stdout, (r.stdout, r.stderr)
    assert not (cad / "old-cad-out").exists(), sorted(p.name for p in cad.iterdir())
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n"
    kept = staged(b)
    assert len(kept) == 1 and (kept[0] / "old-cad-out" / "local.step").read_text() == "local\n", (r.stdout, r.stderr)


def test_a_process_table_that_cannot_be_read_counts_a_live_job_as_busy(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)  # registered while ps still works
    Box.write(b.t / "bin" / "ps", "exit 1\n")
    r = pull(b)
    assert r.returncode == 75 and "nothing taken" in r.stdout and is_stale(b), (r.stdout, r.stderr)
    assert not (b.repo / "cad" / "out").exists() and staged(b) == [], (r.stdout, r.stderr)


@pytest.mark.parametrize("cause", ["shippable", "unanswered", "fit2"])
@pytest.mark.parametrize("dry", [False, True])
def test_a_busy_checkout_refuses_the_job_when_felix_cannot_take_it(tmp_path, cause, dry):
    """A lane job of this checkout runs here and felix's copy is fresh: felix cannot take the job (not shippable, not answering, can never run
    it). The job is refused with the reason on stderr (dry or not) and exit 75, and never runs here on the stale products."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)
    args = []
    if cause == "shippable":
        args = ["-i", "missing.bin"]
    elif cause == "unanswered":
        (b.t / "remote-room").write_text("")  # felix's room reading is empty: not answering
    else:
        b.set_remote(2, 5.0)
    r = b.run(*(["--dry"] if dry else []), *args, "-m", "0.5", "2", "sh", "-c", "touch ran-marker")  # (no "pytest" in the line: that pins it)
    assert r.returncode == 75 and "refused (exit 75)" in r.stderr and "a lane job of this checkout runs here" in r.stderr, (r.stdout, r.stderr)
    assert not (b.repo / "ran-marker").exists() and b.stub_args() == [] and "place: here" not in r.stdout, (r.stdout, r.stderr)


def test_a_busy_checkout_refuses_the_job_when_felix_fails_to_start_it(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)
    (b.t / "stub-nostart").touch()  # felix-run fails before the job starts
    (b.t / "stub-rc").write_text("1\n")
    r = b.run("-m", "0.5", "2", "sh", "-c", "touch ran-marker")  # (no "pytest" in the line: that pins it)
    assert r.returncode == 75 and "could not start it" in r.stderr and "refused (exit 75)" in r.stderr, (r.stdout, r.stderr)
    assert not (b.repo / "ran-marker").exists(), (r.stdout, r.stderr)


def hold_pull_lock(b: Box) -> subprocess.Popen[bytes]:
    """Another pull of this checkout holds its lock until release_pull_lock touches the lock-release file; returns once it holds it."""
    lock = b.repo / "design" / "out" / ".assets-pull.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    held = b.t / "lock-held"
    holder = subprocess.Popen(["lockf", "-k", str(lock), "sh", "-c", f"touch {held}; while [ ! -e {b.t / 'lock-release'} ]; do sleep 0.05; done"])
    path_appears(held, 20)
    return holder


def release_pull_lock(b: Box, holder: subprocess.Popen[bytes]) -> None:
    (b.t / "lock-release").touch()
    holder.wait(10)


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

