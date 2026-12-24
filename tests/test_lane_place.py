"""tools/run.sh: a heavy job goes where `jobdesk place` says (the one placement: its host table and each machine's measured room), as the pushed
commit under that machine's own queue (tools/felix-run.sh); what stays here is stewart's: the pins, what can be shipped, the built products.
The other Mac is a fake ssh, this Mac's jobdesk is tests/fake_jobdesk.sh (`place` answers a name from a file) and felix-run.sh is a stub in a
copy of tools/ (no real ssh, no real remote)."""

import shutil
import subprocess

from tests.lane_box import FELIX, OSCAR, ROOT, Box, is_stale, mark_stale, remote_copy
from tests.lane_harness import jobdesk_calls


def place(r: subprocess.CompletedProcess[str]) -> str:
    assert r.returncode == 0, r.stderr
    return r.stdout.split("place: ")[1].split(" — ")[0]


def test_where_jobdesk_says_here_the_job_runs_here_and_asks_nothing_else(tmp_path):
    """On felix `jobdesk place` says here: exactly lane.sh, no ssh, no stub, no line of its own."""
    b = Box(tmp_path, me="felix")
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").read_text() == "ran\n", r.stderr
    assert "exec -c 2 -m 1 " in jobdesk_calls(tmp_path)[-1] and "run:" not in r.stderr
    assert b.ssh_calls() == [] and b.stub_args() == [] and "place -c 2 -m 1" in jobdesk_calls(tmp_path)[0]


def test_the_machine_jobdesk_names_gets_the_job_with_its_reason(tmp_path):
    """The one placement is jobdesk's (felix first, the laptop last: its table and each machine's measured room); this script asks once."""
    b = Box(tmp_path)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "felix" and "fake answer" in r.stdout, r.stdout
    r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", (r.stderr, b.stub_args())
    b.set_place("here")
    assert place(b.run("--dry", "-m", "0.5", "2", "true")) == "here"


def test_a_node_of_the_table_is_a_place_like_felix(tmp_path):
    b = Box(tmp_path)
    b.set_place("aws1")
    r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=aws1", (r.stderr, b.stub_args())


def test_the_whole_jobs_gb_is_what_jobdesk_is_asked(tmp_path):
    b = Box(tmp_path)
    b.run("--dry", "-m", "0.5", "4", "true")
    assert any(c.startswith("place -c 4 -m 2") for c in jobdesk_calls(tmp_path)), jobdesk_calls(tmp_path)


def test_without_jobdesk_the_job_runs_here(tmp_path):
    b = Box(tmp_path)
    r = b.run("--dry", "-m", "0.5", "2", "true", SP2_JOBDESK=str(tmp_path / "nojobdesk"))
    assert place(r) == "here", r.stdout


def test_a_jobdesk_that_fails_is_named_when_its_job_runs_here(tmp_path):
    """A heavy job on this machine because the placement failed is not the same as one jobdesk put here: only the first says so (#859). The
    jobdesk is there and its queue takes the job: with none installed a Mac refuses (tools/lane.sh, exit 78) and only Linux runs it bare."""
    b = Box(tmp_path)
    b.set_place("here")
    placed = b.run("-m", "0.5", "2", "true")
    assert placed.returncode == 0 and "jobdesk place failed" not in placed.stderr, placed.stderr
    (tmp_path / "noplace").touch()
    broken = b.run("-m", "0.5", "2", "true")
    assert broken.returncode == 0 and "jobdesk place failed (no machine answered); running here" in broken.stderr, (
        broken.stderr
    )
    assert jobdesk_calls(tmp_path)[-1].startswith("exec ")  # (in this machine's own queue, as any job here)


def test_it_ships_only_what_the_other_mac_can_have(tmp_path):
    """A dirty tree (the other Mac gets the commit, not the files) and a commit on no remote stay here without an ssh call; a missing -i too;
    sent from oscar to felix an unpushed commit is fine (felix fetches it from oscar by sha); sent from felix it is not."""
    b = Box(tmp_path)
    dry = ("--dry", "-m", "0.5", "2", "true")
    assert place(b.run(*dry)) == "felix"
    assert "does not exist here" in b.run("--dry", "-i", "design/out/nope.json", "-m", "0.5", "2", "true").stdout
    (b.repo / "a.txt").write_text("changed\n")
    assert place(b.run(*dry)) == "felix"  # from oscar a dirty tree goes as a snapshot commit (below)
    b.set_place("oscar")
    r = b.run(*dry, SP2_PLAT_MACHINE="felix")  # from felix the other Mac gets the commit, not the files
    assert place(r) == "here" and "uncommitted changes" in r.stdout
    b.git("commit", "-q", "-am", "local only")  # not pushed
    b.set_place("felix")
    assert place(b.run(*dry)) == "felix"
    b.set_place("oscar")
    assert "is on no remote" in b.run(*dry, SP2_PLAT_MACHINE="felix").stdout


def test_from_felix_a_job_goes_to_oscar_when_jobdesk_says_so(tmp_path):
    b = Box(tmp_path, me="felix")
    b.set_place("oscar")
    r = b.run("-m", "0.5", "2", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=oscar", (r.stderr, b.stub_args())


def test_pinned_jobs_never_leave(tmp_path):
    """SP2_LOCAL (an RTF measurement), timing and serving commands, pytest that may run timing tests, and a Mac that is neither oscar nor
    felix: here, with no ssh and no question to jobdesk. (On felix: a timing command stays on felix. From oscar it goes to felix,
    test_timing_and_serving_from_oscar_go_to_felix.)"""
    b = Box(tmp_path, me="felix")
    b.set_place("oscar")
    for extra, args in (
        ({"SP2_LOCAL": "1"}, ("true",)),
        ({}, ("uv", "run", "python", "-m", "host.server")),
        ({}, ("uv", "run", "pytest", "-m", "timing", "tests/x.py")),
        ({}, ("npm", "test")),
        ({"SP2_PLAT_MACHINE": "unknown"}, ("true",)),
        ({"SP2_PLACE": "local"}, ("true",)),
    ):
        assert place(b.run("--dry", "-m", "0.5", "2", *args, **extra)) == "here", (extra, args)
    assert (
        place(b.run("--dry", "-m", "0.5", "2", "uv", "run", "pytest", "-q", "tests/x.py")) == "oscar"
    )  # a named file, not marked timing: movable
    assert not any(c.startswith("place ") for c in jobdesk_calls(tmp_path)[:-1])  # (only the last, movable one asked)


def test_a_failure_before_the_job_started_there_runs_it_here_but_a_forced_place_refuses(tmp_path):
    b = Box(tmp_path)
    (tmp_path / "stub-nostart").touch()
    (tmp_path / "stub-rc").write_text("1\n")
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").exists(), r.stderr
    assert "could not start it" in r.stderr and "running here" in r.stderr
    (tmp_path / "ran").unlink()
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran", SP2_PLACE="felix")
    assert r.returncode == 69 and not (tmp_path / "ran").exists() and "not running it here" in r.stderr, r.stderr


def test_a_job_the_other_mac_started_is_never_run_again_here(tmp_path):
    b = Box(tmp_path)
    (tmp_path / "stub-rc").write_text("1\n")  # started (the marker is touched), then failed
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 1 and not (tmp_path / "ran").exists()


def test_a_forced_place_skips_the_asking(tmp_path):
    b = Box(tmp_path)
    r = b.run("-m", "0.5", "2", "true", SP2_PLACE="felix")  # forced anyway
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix" and b.ssh_calls() == []
    assert not any(c.startswith("place ") for c in jobdesk_calls(tmp_path))
    (b.repo / "a.txt").write_text("changed\n")
    assert (
        b.run("-m", "0.5", "2", "true", SP2_PLACE="felix").returncode == 0
    )  # a dirty tree from oscar: a snapshot commit
    assert (
        b.run("-m", "0.5", "2", "true", SP2_PLACE="oscar", SP2_PLAT_MACHINE="felix").returncode == 69
    )  # from felix it cannot be sent
    assert (
        b.run("-m", "0.5", "2", "true", SP2_PLACE="oscar", SP2_PLAT_MACHINE="oscar").returncode == 0
    )  # the Mac it is on: the lane here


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


def test_felix_run_goes_to_the_mac_named_and_ships_nothing_missing(tmp_path):
    b = Box(tmp_path)
    r = felix_run(b, "-i", "design/out/nope.json", "2", "HEAD", "true")
    assert (
        r.returncode == 2 and "no such file" in r.stderr and sshes(b) == []
    )  # before anything is started on the other Mac
    r = felix_run(b, "-i", "../x", "2", "HEAD", "true")
    assert r.returncode == 2 and sshes(b) == []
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


def test_timing_and_serving_from_oscar_go_to_felix_and_the_env_var_no_longer_pins_oscar(tmp_path):
    """User 2026-10-29: oscar is the laptop in use, so a timing or serving command from oscar goes to felix (forced: queued there when full).
    SP2_HEAVY_HERE is gone (felix first makes it redundant): setting it changes nothing."""
    b = Box(tmp_path)
    assert place(b.run("--dry", "2", "uv", "run", "pytest", "-m", "timing", "tests/x.py")) == "felix"
    assert place(b.run("--dry", "2", "uv", "run", "python", "-m", "host.server")) == "felix"
    assert (
        place(b.run("--dry", "-m", "0.5", "2", "true", SP2_HEAVY_HERE="1")) == "felix"
    )  # (a movable job: felix first, as without it)
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_PLACE="local")) == "here"
    assert (
        place(b.run("--dry", "-m", "0.5", "2", "true", SP2_PLAT_MACHINE="felix")) == "here"
    )  # felix runs its own jobs (fits: no ssh)
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo hi")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", r.stderr


def test_a_dirty_tree_is_shipped_as_a_snapshot_commit_and_the_ref_is_removed(tmp_path):
    b = Box(tmp_path)
    (b.repo / "wip.py").write_text("x = 1\n")  # untracked
    r = b.run("-m", "0.5", "2", "true")
    assert r.returncode == 0, r.stderr
    ref = next(a for a in b.stub_args() if a.startswith("ARG:") and len(a) == 44)[
        4:
    ]  # the 40-hex snapshot sha, not HEAD
    out = lambda *a: subprocess.run(["git", *a], cwd=b.repo, env=b.env, capture_output=True, text=True).stdout
    assert ref != out("rev-parse", "HEAD").strip()
    assert out("show", f"{ref}:wip.py") == "x = 1\n"
    assert out("for-each-ref", "refs/sp2") == ""  # deleted with the run


def test_stale_assets_here_and_a_fresh_copy_on_felix_are_pulled_and_the_job_goes_to_felix(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "felix" and "a run would pull it" in r.stdout, r.stdout
    assert is_stale(b)  # a dry run swaps nothing
    r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", (r.stderr, b.stub_args())
    assert not is_stale(b) and (b.repo / "web" / "assets" / "rig.json").read_text() == "peer\n"
    assert (b.repo / "cad" / "out" / "moving_plate.step").exists()


def test_a_command_declared_to_read_no_built_product_has_none_pulled_for_it(tmp_path):
    """12-13: every lint placed on felix first copied felix's products back, 15 minutes on a slow link, and read none of them."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b)
    r = b.run(
        "-m", "0.5", "2", "sh", "-c", "sh tools/lint.sh", SP2_ASSETS="0"
    )  # as jobdesk sends it (.jobdesk.toml `assets = false`)
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", (r.stderr, b.stub_args())
    assert not [c for c in b.ssh_calls() if "tar -c" in c], b.ssh_calls()
    assert is_stale(b)


def test_stale_assets_here_and_no_fresh_copy_on_felix_the_job_runs_here_and_says_why(tmp_path):
    """Both Macs stale for this checkout: the job runs here (a remote run would refuse the assets), and the reason says so."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b, stale=True)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "assets stale here, no fresh copy on felix" in r.stdout and b.stub_args() == [], (
        r.stdout
    )
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").exists() and b.stub_args() == [], r.stderr
    assert is_stale(b)  # kept: nothing fresh to take


def test_stale_assets_here_and_felix_not_answering_the_job_runs_here_and_says_why(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    (tmp_path / "ssh-down").touch()
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "not answering ssh" in r.stdout, r.stdout


def test_a_node_gets_products_the_checkout_did_not_have(tmp_path):
    """A node holds none of its own, so a checkout with stale or no products takes a fresh set before it is shipped: one on this Mac with no
    ssh, else the other Mac's. A fresh worktree's tasks read products on the node that were not there."""
    b = Box(tmp_path)
    b.set_place("aws1")
    mark_stale(b)
    remote_copy(b)
    r = b.run("-m", "0.5", "2", "sh", "-c", "true", SP2_PLACE="aws1")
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
    r = b.run("-m", "0.5", "2", "sh", "-c", "true", SP2_PLACE="aws1", SP2_PRODUCT_CACHE=str(tmp_path / "cache"))
    assert r.returncode == 0, r.stderr
    assert (b.repo / "web" / "assets" / "rig.json").read_text() == "kept\n" and len(sshes(b)) == before


def test_a_node_takes_the_job_when_no_fresh_products_exist_anywhere(tmp_path):
    """Nothing fresh is not a refusal: what reads a product judges it there."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b, stale=True)
    r = b.run("-m", "0.5", "2", "sh", "-c", "true", SP2_PLACE="aws1")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=aws1", (r.stderr, b.stub_args())
    assert is_stale(b)
