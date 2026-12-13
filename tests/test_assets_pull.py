"""tools/assets-pull.sh: this checkout's built assets are replaced by the other Mac's copy only when that copy is fresh for this checkout
(judged in a staging dir first), a fresh local copy is never overwritten, and a dry run swaps nothing. The sandbox is the lane Box: the
judge is a stub (motion_space JSON reads STALE), the other Mac is the fake ssh, which returns remote-assets.tar for the copy. The lock
and its wait are in tests/test_assets_pull_lock.py."""

import os

import pytest

from tests.assets_pull_box import peer_checkout, pull, staged
from tests.lane_box import Box, is_stale, mark_stale, remote_copy
from tests.lane_harness import jobdesk_calls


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
        'grep -qx STALE "$1/motion_space.json" && { echo "judge: $1 is stale (test marker)" >&2; exit 1; }; exit 0\n'
    )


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
    assert r.returncode == 71 and "could not move web/assets into place" in r.stdout and "local copies are as they were" in r.stdout, (r.stdout, r.stderr)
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
    assert r.returncode == 71 and "could not move cad/out into place" in r.stdout, (r.stdout, r.stderr)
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
    assert r.returncode == 0 and b.stub_args()[:1] == ["REMOTE=felix"] and not any(c.startswith("exec ") for c in jobdesk_calls(tmp_path)), (r.stdout, r.stderr)
    assert is_stale(b)
    b.set_place("here")  # jobdesk would pick this Mac: the products are stale and a lane job holds the swap, so it still goes to felix
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert r.returncode == 0 and "place: felix" in r.stdout and "queued there if full" in r.stdout, (r.stdout, r.stderr)


def test_a_fresh_copy_that_cannot_be_moved_in_here_sends_the_job_to_felix(tmp_path):
    """assets-pull exit 71 (felix's copy is fresh, the move here failed and was undone): run.sh places the job on felix, never here on the
    stale products."""
    if os.geteuid() == 0:
        pytest.skip("root moves through a read-only directory")
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    web = b.repo / "web"
    os.chmod(web, 0o555)  # web/assets cannot leave web/: the swap fails and is undone
    try:
        r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    finally:
        os.chmod(web, 0o755)
    assert r.returncode == 0 and b.stub_args()[:1] == ["REMOTE=felix"] and not any(c.startswith("exec ") for c in jobdesk_calls(tmp_path)), (r.stdout, r.stderr)
    assert "could not be moved into place here" in r.stdout + r.stderr and is_stale(b), (r.stdout, r.stderr)


def test_a_refused_take_back_keeps_the_replaced_copy_in_staging(tmp_path):
    """cad/out cannot be moved, so web/assets is rolled back; that take-back is refused, so the placed copy stays in web/assets and the
    replaced copy is kept in the staging dir (the verdict says the copies are kept)."""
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
    assert r.returncode == 71 and "a rollback move failed" in r.stdout, (r.stdout, r.stderr)
    web = b.repo / "web" / "assets"
    assert (web / "rig.json").read_text() == "peer\n" and not (web / "old-web-assets").exists(), sorted(p.name for p in web.iterdir())
    kept = [d for d in staged(b) if d.is_dir()]
    assert len(kept) == 1 and (kept[0] / "old-web-assets" / "rig.json").read_text() == "{}\n", (r.stdout, r.stderr)


def test_a_transfer_cut_midway_is_not_reported_as_no_built_assets(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    Box.write(
        b.t / "bin" / "ssh",
        f'echo "$*" >> {b.t}/ssh-calls\ncat > /dev/null\ncase "$*" in *"tar -cf"*) head -c 2048 {b.t}/remote-assets.tar; exit 255 ;; esac\nexit 0\n',
    )
    r = pull(b)
    assert r.returncode == 73 and "did not transfer" in r.stderr and "not judged" in r.stderr and "no built assets" not in r.stderr, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == []


def test_a_peer_without_cad_out_takes_the_local_one_out(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "rig.json").write_text("peer\n")
    (peer / "web" / "assets" / "motion_space.json").write_text("peer-space\n")
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "old.step").write_text("old\n")  # never judged for this checkout: it goes with the swap
    kept = (b.repo / "design" / "out" / "cad-out.replaced").resolve()
    r = pull(b)
    assert r.returncode == 0 and f"pulled felix's web/assets (fresh for this checkout); cad/out taken out here (felix has none), kept at {kept}" in r.stdout, (
        r.stdout,
        r.stderr,
    )
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n" and not (b.repo / "cad" / "out").exists()
    assert (kept / "old.step").read_text() == "old\n"  # the local cad/out is kept, not deleted
    assert staged(b) == []


def test_a_taken_out_cad_out_moves_an_older_kept_copy_aside_under_a_stamped_name(tmp_path):
    """An older kept copy is never deleted: it moves to cad-out.replaced.<UTC stamp>, and the verdict says where it went."""
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "rig.json").write_text("peer\n")
    (peer / "web" / "assets" / "motion_space.json").write_text("peer-space\n")
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "new.step").write_text("new\n")
    kept = b.repo / "design" / "out" / "cad-out.replaced"
    kept.mkdir(parents=True)
    (kept / "older.step").write_text("older\n")
    r = pull(b)
    moved = [p for p in (b.repo / "design" / "out").glob("cad-out.replaced.*") if p.is_dir()]
    assert r.returncode == 0 and "kept at " in r.stdout and "an older kept copy was moved to " in r.stdout, (r.stdout, r.stderr)
    assert (kept / "new.step").read_text() == "new\n" and not (kept / "older.step").exists()
    assert len(moved) == 1 and (moved[0] / "older.step").read_text() == "older\n" and str(moved[0].resolve()) in r.stdout, (r.stdout, moved)
    assert staged(b) == []


def test_a_cad_out_that_cannot_be_kept_after_the_swap_is_a_warning_and_exit_0(tmp_path):
    """The pull landed (web/assets is felix's); the local cad/out cannot be moved into cad-out.replaced. The exit says what landed (0), the
    WARNING names the copy's place, and that place is the kept staging dir (not deleted)."""
    if os.geteuid() == 0:
        pytest.skip("the move shim is what refuses; root is not refused by mode bits")
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "rig.json").write_text("peer\n")
    (peer / "web" / "assets" / "motion_space.json").write_text("peer-space\n")
    (b.repo / "cad" / "out").mkdir(parents=True)
    (b.repo / "cad" / "out" / "old.step").write_text("old\n")
    Box.write(b.t / "bin" / "mv", 'case "$*" in *cad-out.replaced*) echo "mv: refused (test)" >&2; exit 1 ;; esac\nexec /bin/mv "$@"\n')
    r = pull(b)
    assert r.returncode == 0 and "WARNING: the local cad/out could not be kept at" in r.stdout, (r.stdout, r.stderr)
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n" and not (b.repo / "cad" / "out").exists()
    kept = staged(b)
    assert len(kept) == 1 and (kept[0] / "old-cad-out" / "old.step").read_text() == "old\n" and str(kept[0].resolve()) in r.stdout, (r.stdout, r.stderr)


def test_a_peer_with_none_of_the_leaf_files_says_it_has_no_built_assets(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    (peer / "web" / "assets" / "other.bin").write_text("x\n")  # web/assets is there, none of the four leaf files
    r = pull(b)
    assert r.returncode == 1 and "felix has no built assets to copy" in r.stdout and "did not transfer" not in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == []


def test_a_placed_copy_that_cannot_be_taken_back_keeps_the_replaced_copy_in_staging(tmp_path):
    """The move that places cad/out succeeds and then reports failure, and taking the placed copy back out is refused: restore() finds it in
    place, so it must leave the replaced copy in the staging dir (kept) instead of moving it into the placed copy (the guard in restore())."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    cad = b.repo / "cad" / "out"
    cad.mkdir(parents=True)
    (cad / "local.step").write_text("local\n")
    Box.write(
        b.t / "bin" / "mv",
        r"""case "$*" in *new-cad-out*) echo "mv: take-back refused (test)" >&2; exit 1 ;; esac
case "$*" in *.assets-pull.*/cad/out\ *) /bin/mv "$@" || exit 1; echo "mv: placed, then reported failure (test)" >&2; exit 1 ;; esac
exec /bin/mv "$@"
""",
    )
    r = pull(b)
    assert r.returncode == 71 and "is in place" in r.stderr and "a rollback move failed" in r.stdout, (r.stdout, r.stderr)
    assert not (cad / "old-cad-out").exists(), sorted(p.name for p in cad.iterdir())
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n"
    kept = staged(b)
    assert len(kept) == 1 and (kept[0] / "old-cad-out" / "local.step").read_text() == "local\n", (r.stdout, r.stderr)


def test_a_jobdesk_that_does_not_answer_counts_as_busy(tmp_path):
    """Only its "free" lets the swap go on: a swap must never run under a job nobody could see."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    (tmp_path / "mute").touch()
    r = pull(b)
    assert r.returncode == 75 and "nothing taken" in r.stdout and is_stale(b), (r.stdout, r.stderr)
    assert not (b.repo / "cad" / "out").exists() and staged(b) == [], (r.stdout, r.stderr)


def test_a_judge_that_crashes_is_no_verdict_so_the_copy_is_not_judged_as_stale(tmp_path):
    """A judge that exits 2 (crashed) says nothing about freshness: exit 73 (not judged), never 'not fresh' (exit 1)."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    Box.write(b.t / "crash.sh", "echo crashed >&2; exit 2\n")
    r = pull(b, SP2_ASSETS_JUDGE=f"sh {b.t}/crash.sh")
    assert r.returncode == 73 and "not judged" in r.stderr and "not fresh" not in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == [] and not (b.repo / "cad" / "out").exists()


def test_no_uv_on_path_is_no_verdict_with_exit_73(tmp_path):
    """The default judge runs with uv run: without uv on PATH the peer's copy is not judged (exit 73, the reason named), not 'not fresh'."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = pull(b, SP2_ASSETS_JUDGE="", PATH=f"{b.t}/bin:/usr/bin:/bin")  # the default judge (empty override), uv absent
    assert r.returncode == 73 and "uv is not on PATH" in r.stderr and "not judged" in r.stderr and "not fresh" not in r.stdout, (r.stdout, r.stderr)
    assert is_stale(b) and staged(b) == []


def test_a_placed_copy_that_reports_failure_is_taken_back_out_and_the_pair_is_undone(tmp_path):
    """web/assets is placed, then cad/out is placed and its move reports failure though it went in: the placed cad/out is taken back out, and
    web/assets is undone with it. The local pair is what it was: never the peer's web/assets with the local cad/out, or the reverse."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    cad = b.repo / "cad" / "out"
    cad.mkdir(parents=True)
    (cad / "local.step").write_text("local\n")
    Box.write(
        b.t / "bin" / "mv",
        r"""case "$*" in *.assets-pull.*/cad/out\ *) /bin/mv "$@" || exit 1; echo "mv: placed, then reported failure (test)" >&2; exit 1 ;; esac
exec /bin/mv "$@"
""",
    )
    r = pull(b)
    assert r.returncode == 71 and "could not move cad/out into place" in r.stdout and "local copies are as they were" in r.stdout, (r.stdout, r.stderr)
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "{}\n" and is_stale(b), sorted(p.name for p in (b.repo / "web" / "assets").iterdir())
    assert sorted(p.name for p in cad.iterdir()) == ["local.step"] and (cad / "local.step").read_text() == "local\n"
    assert staged(b) == [], (r.stdout, r.stderr)


@pytest.mark.parametrize("dry", [False, True])
def test_a_busy_checkout_refuses_the_job_when_felix_cannot_take_it(tmp_path, dry):
    """A lane job of this checkout runs here and felix's copy is fresh: felix cannot take the job (not shippable). The job is refused with the reason on stderr (dry or not) and exit 75, and never runs here on the stale products."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    b.hold_lane(b.repo)
    args = ["-i", "missing.bin"]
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


def test_a_main_checkout_one_deploy_behind_is_passed_over_for_a_deployed_build_that_is_fresh(tmp_path):
    """#451: felix's main checkout was last built for an older deploy (stale for this checkout), but its newest deployed build (~/deploy/sp2-<sha12>)
    is fresh: that one is taken, and the older deploy is never needed. With every source stale, the pull is refused as it was."""
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    home = peer.parents[2]
    for where, word, age in ((peer, "STALE", 0), (home / "deploy" / "sp2-aaaaaaaaaaaa", "STALE", 3), (home / "deploy" / "sp2-bbbbbbbbbbbb", "deploy-space", 2)):
        (where / "web" / "assets").mkdir(parents=True)
        (where / "web" / "assets" / "rig.json").write_text(f"{where.name}\n")
        (where / "web" / "assets" / "motion_space.json").write_text(word + "\n")
        os.utime(where, (1_700_000_000 + age, 1_700_000_000 + age))  # (`ls -dt`: the newer deploy first)
    r = pull(b)
    assert r.returncode == 0 and "pulled felix's web/assets" in r.stdout, (r.stdout, r.stderr)
    assert not is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "sp2-bbbbbbbbbbbb\n"
    assert staged(b) == []
    (home / "deploy" / "sp2-bbbbbbbbbbbb" / "web" / "assets" / "motion_space.json").write_text("STALE\n")
    mark_stale(b)
    r = pull(b)
    assert r.returncode == 1 and "not fresh for this checkout" in r.stdout and is_stale(b) and staged(b) == [], (r.stdout, r.stderr)


def test_a_sources_leaf_files_are_downloaded_once_and_judged_every_time(tmp_path):
    """#588: a stale source is not downloaded again; a changed one is."""
    b = Box(tmp_path)
    mark_stale(b)
    peer = peer_checkout(b)
    (peer / "web" / "assets").mkdir(parents=True)
    Box.write(peer / "web" / "assets" / "motion_space.json", "STALE\n")

    def downloads() -> int:
        return sum("tar -cf" in c for c in b.ssh_calls())

    first = pull(b)
    fetched = downloads()
    again = pull(b)
    assert (first.returncode, again.returncode) == (1, 1) and fetched > 0, (first.stderr, again.stderr)
    assert downloads() == fetched and "is stale" in again.stderr, (again.stdout, again.stderr)
    Box.write(peer / "web" / "assets" / "motion_space.json", "fresh now\n")
    third = pull(b)
    assert third.returncode == 0 and not is_stale(b), (third.stdout, third.stderr)


def test_local_takes_a_fresh_set_this_mac_keeps_with_no_ssh(tmp_path):
    """`local` (#797): a kept set the judge accepts replaces stale products, a refused one is passed over, and no other Mac is asked."""
    b = Box(tmp_path)
    mark_stale(b)
    env = {"HOME": str(tmp_path / "home"), "SP2_PRODUCT_CACHE": str(tmp_path / "cache")}  # no deploys and no sets but the test's

    def keep(name: str, space: str) -> None:
        entry = tmp_path / "cache" / "sets" / name
        (entry / "web" / "assets").mkdir(parents=True)
        (entry / "web" / "assets" / "motion_space.json").write_text(space)
        (entry / ".whole").touch()

    keep("old-code", "STALE\n")
    none = pull(b, source="local", **env)
    assert none.returncode == 1 and is_stale(b), (none.stdout, none.stderr)
    keep("this-code", "kept\n")
    took = pull(b, source="local", **env)
    assert took.returncode == 0 and (b.repo / "web" / "assets" / "motion_space.json").read_text() == "kept\n", (took.stdout, took.stderr)
    assert not (tmp_path / "ssh-calls").exists()


def test_local_says_a_crashing_judge_instead_of_calling_every_copy_stale(tmp_path):
    """#827: with no verdict on any source the judge is what is broken (exit 73, its message shown); one crashing source among judged ones
    is said and passed over; a refusal's reason is not swallowed."""
    b = Box(tmp_path)
    mark_stale(b)
    env = {"HOME": str(tmp_path / "home"), "SP2_PRODUCT_CACHE": str(tmp_path / "cache")}
    for name, space in (("broken", "BOOM\n"), ("old-code", "STALE\n")):
        entry = tmp_path / "cache" / "sets" / name
        (entry / "web" / "assets").mkdir(parents=True)
        (entry / "web" / "assets" / "motion_space.json").write_text(space)
        (entry / ".whole").touch()
    Box.write(b.t / "crash.sh", "echo Traceback: boom >&2; exit 2\n")
    all_crash = pull(b, source="local", SP2_ASSETS_JUDGE=f"sh {b.t}/crash.sh", **env)
    assert all_crash.returncode == 73 and "Traceback: boom" in all_crash.stderr and "not judged" in all_crash.stderr, (all_crash.stdout, all_crash.stderr)
    assert "not fresh" not in all_crash.stdout and is_stale(b) and staged(b) == []
    Box.write(
        b.t / "mixed.sh",
        'grep -q BOOM "$1/motion_space.json" && { echo Traceback: boom >&2; exit 2; }\n'
        'grep -q STALE "$1/motion_space.json" && { echo refused: old build terms >&2; exit 1; }\nexit 0\n',
    )
    mixed = pull(b, source="local", SP2_ASSETS_JUDGE=f"sh {b.t}/mixed.sh", **env)
    assert mixed.returncode == 1 and "Traceback: boom" in mixed.stderr and "refused: old build terms" in mixed.stderr, (mixed.stdout, mixed.stderr)
