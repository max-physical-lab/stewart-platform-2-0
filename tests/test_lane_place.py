"""tools/run.sh: a heavy job goes to felix if it fits there now, else here if it fits now, else queued (biased to felix unless felix is short
by more than SP2_PLACE_MARGIN_GB) — the pushed commit, under that Mac's own lane: tools/felix-run.sh. 2026-10-25: four times in one day agents
queued on one Mac while the other idled. Here the other Mac is a fake ssh (what `lane.sh --room` there answers is a file) and felix-run.sh is a
stub in a copy of tools/ (no real ssh, no real remote); this Mac's lane is the real one, in a temp SP2_LANE_DIR."""

import subprocess

from tests.lane_box import FELIX, FITS, FULL, OSCAR, ROOT, Box, is_stale, mark_stale, remote_copy  # noqa: F401 — (re-exported: test_lane_never imports them from here)
from tests.lane_harness import reaped  # noqa: F401 — autouse: each test's lanes are torn down at its end


def place(r: subprocess.CompletedProcess[str]) -> str:
    assert r.returncode == 0, r.stderr
    return r.stdout.split("place: ")[1].split(" — ")[0]


def test_felix_with_room_runs_the_job_here_and_asks_nothing(tmp_path):
    """On felix (the first choice) a job that fits is exactly lane.sh: no ssh, no stub, no line of its own."""
    b = Box(tmp_path, me="felix")
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").read_text() == "ran\n", r.stderr
    assert "lane: 2 of 8 slots" in r.stderr and "run:" not in r.stderr
    assert b.ssh_calls() == [] and b.stub_args() == []


def test_from_oscar_felix_fits_the_job_goes_to_felix_even_when_here_fits(tmp_path):
    """Felix first (user, 2026-12-02): oscar asks felix before it takes the job itself, so a free oscar does not pull work off felix."""
    b = Box(tmp_path)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "felix" and "felix fits now" in r.stdout, r.stdout
    r = b.run("-m", "0.5", "2", "sh", "-c", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", (r.stderr, b.stub_args())


def test_felix_full_and_oscar_fits_the_job_runs_here(tmp_path):
    """The lane here, exactly, when felix is full: the reason says both facts."""
    b = Box(tmp_path)
    b.set_remote(0, 2.0)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "here fits now; felix full (2.0 GB short)" in r.stdout, r.stdout
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").exists() and "lane: 2 of 8 slots" in r.stderr, r.stderr
    assert b.stub_args() == []  # never sent to felix


def test_a_job_that_can_never_run_here_goes_to_felix(tmp_path):
    """Fit 2 (not even with this lane empty): felix takes it; when neither can ever run it, the lane here refuses it (dry: says so)."""
    b = Box(tmp_path)
    b.set_avail("1.0")  # no lane job to give memory back: 2 + 1 − 1 GB short for good
    assert place(b.run("--dry", "-m", "0.5", "2", "true")) == "felix"
    b.set_remote(2, 0)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "never fits on either Mac" in r.stdout, r.stdout


def test_here_full_and_the_other_mac_fits_the_job_runs_there_with_its_arguments(tmp_path):
    b = Box(tmp_path)
    b.full()
    (b.repo / "sub").mkdir()
    (b.repo / "sub" / "x").write_text("x")
    b.git("add", "sub/x")
    b.git("commit", "-q", "-m", "sub")
    b.git("push", "-q", "origin", "HEAD:main")
    b.set_remote(1, 0)
    (tmp_path / "stub-rc").write_text("7\n")
    r = b.run("-m", "0.5", "-i", "a.txt", "-o", "out/x.json", "2", "sh", "-c", "echo hi there")
    assert r.returncode == 7, r.stderr  # the job's own status
    assert "run: felix" in r.stderr and "felix fits now" in r.stderr
    args = b.stub_args()
    assert args[0] == "REMOTE=felix"
    assert args[1:] == ["ARG:-m", "ARG:0.5", "ARG:-i", "ARG:a.txt", "ARG:2", "ARG:HEAD", "ARG:'sh' '-c' 'echo hi there'", "ARG:out/x.json"], args
    (call,) = b.ssh_calls()  # asked once, with this checkout's lane files
    assert FELIX in call and "--room -m 0.5 2" in call
    listing = subprocess.run(["tar", "-tf", str(tmp_path / "ssh-stdin.tar")], capture_output=True, text=True).stdout.split()
    shared = [
        f"tools/{line.strip()}"
        for line in (ROOT / "tools" / "lane-files").read_text().splitlines()  # tools/lane-files (#134)
        if line.strip() and not line.startswith("#")
    ]
    files = sorted(f.removeprefix("./") for f in listing if not f.endswith("/"))
    assert [f for f in files if f.startswith("tools/")] == sorted(shared) and "tools/lane-lib.sh" in files, listing  # the lane files (#134) ...
    assert "deploy/ops.json" in files and ".hwc-ops/ops-lib.sh" in files and len(files) > len(shared), listing  # ... and what a copy needs (sp2_pack)


def test_the_relative_directory_is_kept_on_the_other_mac(tmp_path):
    b = Box(tmp_path)
    b.full()
    (b.repo / "sub").mkdir()
    (b.repo / "sub" / "x").write_text("x")
    b.git("add", "sub/x")
    b.git("commit", "-q", "-m", "sub")
    b.git("push", "-q", "origin", "HEAD:main")
    r = subprocess.run(["sh", str(tmp_path / "tools" / "run.sh"), "-m", "0.5", "2", "ls"], cwd=b.repo / "sub", env=b.env, capture_output=True, text=True)
    assert r.returncode == 0 and "ARG:cd 'sub/' && 'ls'" in b.stub_args(), b.stub_args()


def test_both_full_from_oscar_the_queue_is_felix_unless_felix_is_short_by_the_margin(tmp_path):
    """Felix first: the queue is on felix, and oscar takes it only when felix's shortfall exceeds oscar's by SP2_PLACE_MARGIN_GB."""
    b = Box(tmp_path)
    b.full("0")  # here: 3.0 GB short (floor 2 + the job's 1 GB − 0 available)

    def where(remote: float, **extra: str) -> str:
        b.set_remote(0, remote)
        return place(b.run("--dry", "-m", "0.5", "2", "true", **extra))

    assert where(0.5) == "felix" and where(1.0) == "felix" and where(4.0) == "felix"  # 4.0 is not over 3.0 + the 2 GB margin
    assert where(6.0) == "here"  # felix short by more than the margin: queue here
    assert where(4.5, SP2_PLACE_MARGIN_GB="1") == "here"
    assert where(4.5) == "felix"


def test_both_full_from_felix_the_queue_is_here_unless_oscar_is_short_by_the_margin(tmp_path):
    """The other side of the same rule: felix is the first choice, so a queue stays here unless oscar's is shorter by the margin."""
    b = Box(tmp_path, me="felix")
    b.full("0")  # here (felix): 3.0 GB short

    def where(remote: float, **extra: str) -> str:
        b.set_remote(0, remote)
        return place(b.run("--dry", "-m", "0.5", "2", "true", **extra))

    assert where(0.5) == "oscar"  # 3.0 > 0.5 + 2
    assert where(1.0) == "here"  # not by the margin
    assert where(9.0) == "here"
    assert where(1.5, SP2_PLACE_MARGIN_GB="1") == "oscar"
    assert where(1.5) == "here"


def test_the_other_mac_not_answering_is_asked_once_and_the_job_queues_here(tmp_path):
    b = Box(tmp_path)
    b.full()
    (tmp_path / "ssh-down").touch()
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "not answering" in r.stdout
    assert len(b.ssh_calls()) == 1  # never a retry loop: one probe per run
    b.set_avail(FITS)
    assert b.run("-m", "0.5", "2", "true").returncode == 0 and len(b.ssh_calls()) == 2  # felix first: asked once more, then the job fits here


def test_it_ships_only_what_the_other_mac_can_have(tmp_path):
    """A dirty tree (the other Mac gets the commit, not the files) and a commit on no remote stay here without an ssh call; a missing -i too;
    sent from oscar to felix an unpushed commit is fine (felix fetches it from oscar by sha); sent from felix it is not."""
    b = Box(tmp_path)
    b.full()
    b.set_remote(1, 0)
    dry = ("--dry", "-m", "0.5", "2", "true")
    assert place(b.run(*dry)) == "felix"
    assert "does not exist here" in b.run("--dry", "-i", "design/out/nope.json", "-m", "0.5", "2", "true").stdout
    (b.repo / "a.txt").write_text("changed\n")
    assert place(b.run(*dry)) == "felix"  # from oscar a dirty tree goes as a snapshot commit (below)
    r = b.run(*dry, SP2_PLAT_MACHINE="felix")  # from felix the other Mac gets the commit, not the files
    assert place(r) == "here" and "uncommitted changes" in r.stdout
    b.git("commit", "-q", "-am", "local only")  # not pushed
    assert place(b.run(*dry)) == "felix"
    assert "is on no remote" in b.run(*dry, SP2_PLAT_MACHINE="felix").stdout
    assert len(b.ssh_calls()) == 3  # the answers that went to the other Mac (felix's own placement asks oscar's room too); the refusals asked no one


def test_from_felix_the_other_mac_is_oscar(tmp_path):
    b = Box(tmp_path, me="felix")
    b.full()
    r = b.run("-m", "0.5", "2", "true")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=oscar" and OSCAR in b.ssh_calls()[0], (r.stderr, b.ssh_calls())


def test_pinned_jobs_never_leave(tmp_path):
    """SP2_LOCAL (an RTF measurement), timing and serving commands, pytest that may run timing tests, and a Mac that is neither oscar nor
    felix: here, with no ssh — even when here is full and the other Mac is empty. (On felix: a timing command stays on felix. From oscar it
    goes to felix, test_timing_and_serving_from_oscar_go_to_felix.)"""
    b = Box(tmp_path, me="felix")
    b.full()
    b.set_remote(1, 0)
    for extra, args in (
        ({"SP2_LOCAL": "1"}, ("true",)),
        ({}, ("uv", "run", "python", "-m", "host.server")),
        ({}, ("uv", "run", "pytest", "-m", "timing", "tests/x.py")),
        ({}, ("npm", "test")),
        ({"SP2_PLAT_MACHINE": "unknown"}, ("true",)),
        ({"SP2_PLACE": "local"}, ("true",)),
    ):
        assert place(b.run("--dry", "-m", "0.5", "2", *args, **extra)) == "here", (extra, args)
    assert place(b.run("--dry", "-m", "0.5", "2", "uv", "run", "pytest", "-q", "tests/x.py")) == "oscar"  # a named file, not marked timing: movable
    assert len(b.ssh_calls()) == 1


def test_a_failure_before_the_job_started_there_runs_it_here_but_a_forced_place_refuses(tmp_path):
    b = Box(tmp_path)
    b.full()
    (tmp_path / "stub-nostart").touch()
    (tmp_path / "stub-rc").write_text("1\n")
    (tmp_path / "stub-heal").touch()  # the stub frees this Mac's memory, as another job ending would: the fallback then fits
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").exists(), r.stderr
    assert "could not start it" in r.stderr and "running here" in r.stderr
    (tmp_path / "ran").unlink()
    b.full()
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran", SP2_PLACE="felix")
    assert r.returncode == 69 and not (tmp_path / "ran").exists() and "not running it here" in r.stderr, r.stderr


def test_a_job_the_other_mac_started_is_never_run_again_here(tmp_path):
    b = Box(tmp_path)
    b.full()
    (tmp_path / "stub-rc").write_text("1\n")  # started (the marker is touched), then failed
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 1 and not (tmp_path / "ran").exists()


def test_a_forced_place_skips_the_reading(tmp_path):
    b = Box(tmp_path)
    r = b.run("-m", "0.5", "2", "true", SP2_PLACE="felix")  # here has plenty of room: forced anyway
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix" and b.ssh_calls() == []
    (b.repo / "a.txt").write_text("changed\n")
    assert b.run("-m", "0.5", "2", "true", SP2_PLACE="felix").returncode == 0  # a dirty tree from oscar: a snapshot commit
    assert b.run("-m", "0.5", "2", "true", SP2_PLACE="oscar", SP2_PLAT_MACHINE="felix").returncode == 69  # from felix it cannot be sent
    assert b.run("-m", "0.5", "2", "true", SP2_PLACE="oscar", SP2_PLAT_MACHINE="oscar").returncode == 0  # the Mac it is on: the lane here


def felix_run(b: Box, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    """The real tools/felix-run.sh in the Box's checkout against a fake ssh that grants the lock and refuses the fetch (nothing is started)."""
    b.write(
        b.t / "bin" / "ssh",
        f"""
printf "@@ %s\\n" "$*" >> {b.t}/ssh-calls
case "$*" in *lockf*) echo held; cat >/dev/null ;; *"git fetch"*|*"worktree add"*) exit 1 ;; esac
exit 0
""",
    )
    return subprocess.run(["sh", str(ROOT / "tools" / "felix-run.sh"), *args], cwd=b.repo, env=b.env | extra, capture_output=True, text=True, timeout=60)


def sshes(b: Box) -> list[str]:
    p = b.t / "ssh-calls"
    return p.read_text().split("@@ ")[1:] if p.exists() else []


def test_felix_run_goes_to_the_mac_named_and_ships_nothing_missing(tmp_path):
    b = Box(tmp_path)
    r = felix_run(b, "-i", "design/out/nope.json", "2", "HEAD", "true")
    assert r.returncode == 2 and "no such file" in r.stderr and sshes(b) == []  # before anything is started on the other Mac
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
    (tmp_path / "ssh-calls").unlink()
    r = felix_run(b, "2", "HEAD", "true", SP2_REMOTE="oscar", SP2_RUN_STARTED=str(marker))
    calls = sshes(b)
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
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_HEAVY_HERE="1")) == "felix"  # (a movable job: felix first, as without it)
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_PLACE="local")) == "here"
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_PLAT_MACHINE="felix")) == "here"  # felix runs its own jobs (fits: no ssh)
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo hi")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", r.stderr


def test_a_dirty_tree_is_shipped_as_a_snapshot_commit_and_the_ref_is_removed(tmp_path):
    b = Box(tmp_path)
    (b.repo / "wip.py").write_text("x = 1\n")  # untracked
    r = b.run("-m", "0.5", "2", "true")
    assert r.returncode == 0, r.stderr
    ref = next(a for a in b.stub_args() if a.startswith("ARG:") and len(a) == 44)[4:]  # the 40-hex snapshot sha, not HEAD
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


def test_stale_assets_here_and_no_fresh_copy_on_felix_the_job_runs_here_and_says_why(tmp_path):
    """Both Macs stale for this checkout: the job runs here (a remote run would refuse the assets), and the reason says so."""
    b = Box(tmp_path)
    mark_stale(b)
    remote_copy(b, stale=True)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "assets stale here, no fresh copy on felix" in r.stdout and b.stub_args() == [], r.stdout
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").exists() and b.stub_args() == [], r.stderr
    assert is_stale(b)  # kept: nothing fresh to take


def test_stale_assets_here_and_felix_not_answering_the_job_runs_here_and_says_why(tmp_path):
    b = Box(tmp_path)
    mark_stale(b)
    (tmp_path / "ssh-down").touch()
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "not answering ssh" in r.stdout, r.stdout
