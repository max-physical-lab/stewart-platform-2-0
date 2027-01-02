"""tools/run.sh, the way jobdesk sends one of this repo's jobs to another machine: the built products the job reads go with it, what cannot be
sent is refused (exit 69, jobdesk queues it again), and the job that started there is never run a second time. The other Mac is a fake ssh
and felix-run.sh is a stub in a copy of tools/ (no real ssh, no real remote)."""

import shutil
import subprocess

from tests.lane_box import FELIX, OSCAR, ROOT, Box, is_stale, mark_stale, remote_copy


def send(b: Box, *cmd: str, to: str = "felix", **extra: str) -> subprocess.CompletedProcess[str]:
    """As jobdesk calls it: the machine it chose in SP2_PLACE."""
    return b.run("-m", "0.5", "2", *cmd, SP2_PLACE=to, **extra)


def test_the_job_goes_to_the_machine_jobdesk_named_with_its_size_and_command(tmp_path):
    b = Box(tmp_path)
    for to in ("felix", "aws1"):
        r = send(b, "sh", "-c", "true", to=to)
        assert r.returncode == 0 and b.stub_args()[0] == f"REMOTE={to}", (r.stderr, b.stub_args())
        assert b.stub_args()[1:5] == ["ARG:-m", "ARG:0.5", "ARG:2", "ARG:HEAD"], b.stub_args()


def test_only_another_machine_is_a_place(tmp_path):
    """jobdesk alone chooses: with no other machine named nothing runs, here or there."""
    b = Box(tmp_path)
    for to in ("", "local", "oscar"):
        r = send(b, "sh", "-c", "echo ran > ../ran", to=to)
        assert r.returncode == 64 and "jobdesk run" in r.stderr, (to, r.stderr)
    assert not (tmp_path / "ran").exists() and b.stub_args() == [] and b.ssh_calls() == []


def test_it_ships_only_what_the_other_mac_can_have(tmp_path):
    """From oscar a dirty tree goes as a snapshot commit and an unpushed one by its sha; from felix the other Mac gets what is on a remote."""
    b = Box(tmp_path)
    b.git("commit", "-q", "--allow-empty", "-m", "local only")  # not pushed
    assert send(b, "true").returncode == 0
    r = send(b, "true", to="oscar", SP2_PLAT_MACHINE="felix")
    assert r.returncode == 69 and "is on no remote" in r.stderr, r.stderr
    (b.repo / "a.txt").write_text("changed\n")
    r = send(b, "true", to="oscar", SP2_PLAT_MACHINE="felix")
    assert r.returncode == 69 and "uncommitted changes" in r.stderr, r.stderr


def test_a_failure_before_the_job_started_is_69_and_a_started_job_keeps_its_own_status(tmp_path):
    b = Box(tmp_path)
    (tmp_path / "stub-rc").write_text("1\n")
    r = send(b, "sh", "-c", "echo ran > ../ran")  # started (the marker is touched), then failed
    assert r.returncode == 1 and not (tmp_path / "ran").exists(), r.stderr
    (tmp_path / "stub-nostart").touch()
    r = send(b, "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 69 and "not running it here" in r.stderr and not (tmp_path / "ran").exists(), r.stderr


def test_stale_assets_here_are_taken_from_the_mac_the_job_goes_to_unless_the_command_reads_none(tmp_path):
    """12-13: every lint placed on felix first copied felix's products back, 15 minutes on a slow link, and read none of them."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = send(b, "sh", "-c", "sh tools/lint.sh", SP2_ASSETS="0")  # as jobdesk sends it (.jobdesk.toml `assets = false`)
    assert r.returncode == 0 and not [c for c in b.ssh_calls() if "tar -c" in c] and is_stale(b), b.ssh_calls()
    r = send(b, "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", (r.stderr, b.stub_args())
    assert not is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n"
    assert (b.repo / "cad" / "out" / "moving_plate.step").exists()


def test_a_dirty_tree_is_shipped_as_a_snapshot_commit_and_the_ref_is_removed(tmp_path):
    b = Box(tmp_path)
    (b.repo / "wip.py").write_text("x = 1\n")  # untracked
    r = send(b, "true")
    assert r.returncode == 0, r.stderr
    ref = next(a for a in b.stub_args() if a.startswith("ARG:") and len(a) == 44)[
        4:
    ]  # the 40-hex snapshot sha, not HEAD
    out = lambda *a: subprocess.run(["git", *a], cwd=b.repo, env=b.env, capture_output=True, text=True).stdout
    assert ref != out("rev-parse", "HEAD").strip()
    assert out("show", f"{ref}:wip.py") == "x = 1\n"
    assert out("for-each-ref", "refs/sp2") == ""  # deleted with the run


def test_a_node_gets_products_the_checkout_did_not_have(tmp_path):
    """A node holds none of its own, so a checkout with stale or no products takes a fresh set before it is shipped: one on this Mac with no
    ssh, else the other Mac's. A fresh worktree's tasks read products on the node that were not there."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = send(b, "sh", "-c", "true", to="aws1")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=aws1", (r.stderr, b.stub_args())
    assert (
        not is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n"
    )  # nothing on this Mac: felix's

    mark_stale(b)
    kept = tmp_path / "cache" / "sets" / "a1"
    shutil.copytree(tmp_path / "peer", kept)
    (kept / "web" / "assets" / "rig.json").write_text("kept\n")
    (kept / ".whole").touch()
    before = len(sshes(b))
    r = send(b, "sh", "-c", "true", to="aws1", SP2_PRODUCT_CACHE=str(tmp_path / "cache"))
    assert r.returncode == 0, r.stderr
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "kept\n" and len(sshes(b)) == before


def test_a_node_takes_the_job_when_no_fresh_products_exist_anywhere(tmp_path):
    """Nothing fresh is not a refusal: what reads a product judges it there."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b, stale=True)
    r = send(b, "sh", "-c", "true", to="aws1")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=aws1", (r.stderr, b.stub_args())
    assert is_stale(b)


def felix_run(b: Box, *args: str, log: str = "ssh-calls", **extra: str) -> subprocess.CompletedProcess[str]:
    """The real tools/felix-run.sh in the Box's checkout against a fake ssh that grants the lock and refuses the fetch (nothing is started).
    The calls go to `log`, by name: the clean-up it leaves in the background may still call after it has returned, and that call is this run's."""
    b.write(
        b.t / "bin" / "ssh",
        """
printf "@@ %s\\n" "$*" >> "$SSH_CALLS"
case "$*" in *lockf*) echo held; cat >/dev/null ;; *"git fetch"*|*"worktree add"*) exit 1 ;; esac
exit 0
""",
    )
    return subprocess.run(
        ["sh", str(ROOT / "tools" / "felix-run.sh"), *args],
        cwd=b.repo,
        env=b.env | {"SSH_CALLS": str(b.t / log)} | extra,
        capture_output=True,
        text=True,
        timeout=60,
    )


def sshes(b: Box, log: str = "ssh-calls") -> list[str]:
    p = b.t / log
    return p.read_text().split("@@ ")[1:] if p.exists() else []


def test_felix_run_goes_to_the_mac_named(tmp_path):
    b = Box(tmp_path)
    marker = tmp_path / "started"
    r = felix_run(b, "2", "HEAD", "true", SP2_RUN_STARTED=str(marker))
    assert r.returncode == 69 and not marker.exists()  # failed before the job: tools/run.sh runs it here
    calls = sshes(b)
    assert (
        calls
        and all(FELIX in c for c in calls)
        and any("origin +refs/heads/main:refs/remotes/origin/main" in c for c in calls)
        and not any("FETCH_HEAD" in c for c in calls)
    )  # felix: its main is fast-forwarded from origin by name, never FETCH_HEAD
    r = felix_run(b, "2", "HEAD", "true", log="oscar-calls", SP2_REMOTE="oscar", SP2_RUN_STARTED=str(marker))
    calls = sshes(b, "oscar-calls")
    assert r.returncode == 69 and calls and all(OSCAR in c for c in calls), calls
    assert not any("refs/heads/main" in c for c in calls) and any(
        "fetch -q --no-write-fetch-head origin" in c for c in calls
    )  # oscar's main is a person's: never touched
    assert felix_run(b, "2", "HEAD", "true", SP2_REMOTE="nowhere").returncode == 2
