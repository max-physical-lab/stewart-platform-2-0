"""tools/run.sh: a heavy job goes to whichever Mac has room — here if it fits now, else the other one if it fits there now (the pushed commit, under
that Mac's own lane: tools/felix-run.sh), else queued where fewer GB must still be freed. 2026-10-25: four times in one day agents queued on one
Mac while the other idled. Here the other Mac is a fake ssh (what `lane.sh --room` there answers is a file) and felix-run.sh is a stub in a copy of
tools/ (no real ssh, no real remote); this Mac's lane is the real one, in a temp SP2_LANE_DIR."""

import os
import shutil
import subprocess
from pathlib import Path

from tests.lane_harness import until

ROOT = Path(__file__).resolve().parent.parent
FILES = ("run.sh", "felix-lib.sh", "lane-pin.sh", "lane.sh", "lane-mem.sh", "plat.sh")
FELIX, OSCAR = "chenliangyu@100.118.39.104", "chenliangyu@100.79.106.79"
FULL, FITS = "1.0", "100"  # this Mac's available GB: under the 2 GB floor + the job; plenty


class Box:
    """A copy of tools/ with a stub felix-run.sh and a fake ssh first in PATH, a git checkout (pushed) to run in, this Mac's lane in a temp dir."""

    def __init__(self, tmp: Path, me: str = "oscar") -> None:
        self.t = tmp
        self.holder: subprocess.Popen[bytes] | None = None
        (tmp / "tools").mkdir()
        (tmp / "bin").mkdir()
        for f in FILES:
            shutil.copy(ROOT / "tools" / f, tmp / "tools" / f)
        self.write(tmp / "tools" / "felix-run.sh", f"""
{{ echo "REMOTE=$SP2_REMOTE"; for a in "$@"; do echo "ARG:$a"; done; }} > {tmp}/stub-args
[ -e {tmp}/stub-nostart ] || : > "$SP2_RUN_STARTED"
[ ! -e {tmp}/stub-heal ] || echo {FITS} > {tmp}/avail
exit $(cat {tmp}/stub-rc 2>/dev/null || echo 0)
""")
        self.write(tmp / "bin" / "ssh", f"""
echo "$*" >> {tmp}/ssh-calls
cat > {tmp}/ssh-stdin.tar
[ ! -e {tmp}/ssh-down ] || exit 255
case "$*" in *--room*) cat {tmp}/remote-room ;; esac
""")
        self.set_avail(FITS)
        self.set_remote(1, 0)  # the other Mac has room unless a test says otherwise
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {
            "PATH": f"{tmp}/bin:{os.environ['PATH']}", "SP2_PLAT_MACHINE": me, "SP2_HEAVY_HERE": "1", "SP2_LANE_MAIN": "1", "SP2_LANE_DIR": str(tmp / "lane"),
            "SP2_LANE_OLD": str(tmp / "old"), "SP2_LANE_LEGACY": str(tmp / "heavy.lock"), "SP2_LANE_SLOTS": "8", "SP2_PLAT_AVAIL_FILE": str(tmp / "avail"),
            "SP2_PLAT_SWAPPING": "0", "SP2_PLAT_SWAPUSED_MB": "0", "SP2_PLAT_RSS_FILE": str(tmp / "rss"), "SP2_LANE_RAMP_S": "0", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t"}
        self.repo = tmp / "repo"
        for cmd in (["init", "-q", "--bare", "origin.git"], ["clone", "-q", "origin.git", "repo"]):
            subprocess.run(["git", *cmd], cwd=tmp, env=self.env, check=True, capture_output=True)
        (self.repo / "a.txt").write_text("a\n")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "a")
        self.git("push", "-q", "origin", "HEAD:main")

    @staticmethod
    def write(path: Path, body: str) -> None:
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def git(self, *a: str) -> None:
        subprocess.run(["git", *a], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def set_avail(self, gb: str) -> None:
        (self.t / "avail").write_text(gb + "\n")

    def full(self, avail: str = FULL) -> None:
        """This Mac is full the way it is in life: a lane job holds 3 GB (its RSS, as given) and what is available is under the floor + the job. The
        request could fit when that job ends (fit 0, short): without it, a request that can never fit is "never" (fit 2), which is not full."""
        if self.holder is None:
            self.set_avail(FITS)
            hold = f"touch {self.t}/held; while [ ! -e {self.t}/release ]; do sleep 0.05; done"
            self.holder = subprocess.Popen(["sh", str(self.t / "tools" / "lane.sh"), "-m", "0.5", "6", "sh", "-c", hold], env=self.env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            until(self.t / "held", 20)
            (pid,) = (f.name for f in (self.t / "lane" / "jobs").iterdir())
            (self.t / "rss").write_text(f"{pid} {3 * 1048576}\n")
        self.set_avail(avail)

    def set_remote(self, fit: int, score: float) -> None:
        (self.t / "remote-room").write_text(f"room {fit} {0.0 if fit else score} 2 0.5 2 8 {0 if fit else 1} 0 0.00 3.0 0\n")

    def run(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["sh", str(self.t / "tools" / "run.sh"), *args], cwd=self.repo, env=self.env | extra, capture_output=True, text=True, timeout=60)

    def ssh_calls(self) -> list[str]:
        p = self.t / "ssh-calls"
        return p.read_text().splitlines() if p.exists() else []

    def stub_args(self) -> list[str]:
        p = self.t / "stub-args"
        return p.read_text().splitlines() if p.exists() else []


def place(r: subprocess.CompletedProcess[str]) -> str:
    assert r.returncode == 0, r.stderr
    return r.stdout.split("place: ")[1].split(" — ")[0]


def test_a_job_that_fits_here_is_the_lane_here_and_nothing_else(tmp_path):
    b = Box(tmp_path)
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo ran > ../ran")
    assert r.returncode == 0 and (tmp_path / "ran").read_text() == "ran\n", r.stderr
    assert "lane: 2 of 8 slots" in r.stderr and "run:" not in r.stderr  # exactly lane.sh: no line of its own, no ssh, no stub
    assert b.ssh_calls() == [] and b.stub_args() == []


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
    assert "run: felix" in r.stderr and "fits there now" in r.stderr
    args = b.stub_args()
    assert args[0] == "REMOTE=felix"
    assert args[1:] == ["ARG:-m", "ARG:0.5", "ARG:-i", "ARG:a.txt", "ARG:2", "ARG:HEAD", "ARG:'sh' '-c' 'echo hi there'", "ARG:out/x.json"], args
    (call,) = b.ssh_calls()  # asked once, with this checkout's lane files
    assert FELIX in call and "--room -m 0.5 2" in call
    listing = subprocess.run(["tar", "-tf", str(tmp_path / "ssh-stdin.tar")], capture_output=True, text=True).stdout.split()
    assert sorted(listing) == ["tools/lane-mem.sh", "tools/lane.sh", "tools/plat.sh"]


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


def test_both_full_it_queues_where_less_must_be_freed_and_the_other_mac_must_win_by_the_margin(tmp_path):
    b = Box(tmp_path)
    b.full("0")  # here: 3.0 GB short (floor 2 + the job's 1 GB − 0 available)

    def where(remote: float, **extra: str) -> str:
        b.set_remote(0, remote)
        return place(b.run("--dry", "-m", "0.5", "2", "true", **extra))

    assert where(0.5) == "felix"  # 0.5 + the 2 GB margin < 3.0
    assert where(1.0) == "here"  # not by the margin: a run there costs a checkout, a uv sync, a copy-back
    assert where(9.0) == "here"
    assert where(1.5, SP2_PLACE_MARGIN_GB="1") == "felix"
    assert where(1.5) == "here"


def test_the_other_mac_not_answering_is_asked_once_and_the_job_queues_here(tmp_path):
    b = Box(tmp_path)
    b.full()
    (tmp_path / "ssh-down").touch()
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "here" and "not answering" in r.stdout
    assert len(b.ssh_calls()) == 1  # never a retry loop
    b.set_avail(FITS)
    assert b.run("-m", "0.5", "2", "true").returncode == 0 and len(b.ssh_calls()) == 1  # it fits here now: the other Mac is not even asked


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
    """SP2_LOCAL (an RTF measurement), SP2_CLOUD, timing and serving commands, pytest that may run timing tests, and a Mac that is neither oscar nor
    felix: here, with no ssh — even when here is full and the other Mac is empty."""
    b = Box(tmp_path)
    b.full()
    b.set_remote(1, 0)
    for extra, args in (({"SP2_LOCAL": "1"}, ("true",)), ({"SP2_CLOUD": "1"}, ("true",)), ({}, ("uv", "run", "python", "-m", "host.perf")),
                        ({}, ("uv", "run", "pytest", "-m", "timing", "tests/x.py")), ({}, ("npm", "test")), ({"SP2_PLAT_MACHINE": "unknown"}, ("true",)),
                        ({"SP2_PLACE": "local"}, ("true",))):
        assert place(b.run("--dry", "-m", "0.5", "2", *args, **extra)) == "here", (extra, args)
    assert place(b.run("--dry", "-m", "0.5", "2", "uv", "run", "pytest", "-q", "tests/x.py")) == "felix"  # a named file, not marked timing: movable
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
    b.write(b.t / "bin" / "ssh", f"""
printf "@@ %s\\n" "$*" >> {b.t}/ssh-calls
case "$*" in *lockf*) echo held; cat >/dev/null ;; *"git fetch"*|*worktree*) exit 1 ;; esac
exit 0
""")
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
    assert calls and all(FELIX in c for c in calls) and any("fetch -q origin main" in c for c in calls)  # felix: its main is fast-forwarded from origin
    (tmp_path / "ssh-calls").unlink()
    r = felix_run(b, "2", "HEAD", "true", SP2_REMOTE="oscar", SP2_RUN_STARTED=str(marker))
    calls = sshes(b)
    assert r.returncode == 69 and calls and all(OSCAR in c for c in calls), calls
    assert not any("fetch -q origin main" in c for c in calls) and any("fetch -q origin" in c for c in calls)  # oscar's main is a person's: never touched
    assert felix_run(b, "2", "HEAD", "true", SP2_REMOTE="nowhere").returncode == 2


def test_from_oscar_heavy_work_goes_to_felix_even_when_it_fits_here(tmp_path):
    """User 2026-10-29: oscar is the laptop in use. Without SP2_HEAVY_HERE every job goes to felix (queued there when full), pinned ones too."""
    b = Box(tmp_path)
    for k in ("SP2_HEAVY_HERE",):
        b.env.pop(k)
    r = b.run("--dry", "-m", "0.5", "2", "true")
    assert place(r) == "felix" and b.ssh_calls() == [], r.stderr  # fits here, still felix; no room reading asked first
    assert place(b.run("--dry", "2", "uv", "run", "pytest", "-m", "timing", "tests/x.py")) == "felix"  # timing and serving jobs too
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_HEAVY_HERE="1")) == "here"  # the explicit opt-out
    assert place(b.run("--dry", "-m", "0.5", "2", "true", SP2_PLAT_MACHINE="felix")) == "here"  # felix runs its own jobs
    r = b.run("-m", "0.5", "2", "sh", "-c", "echo hi")
    assert r.returncode == 0 and b.stub_args()[0] == "REMOTE=felix", r.stderr


def test_a_dirty_tree_is_shipped_as_a_snapshot_commit_and_the_ref_is_removed(tmp_path):
    b = Box(tmp_path)
    b.env.pop("SP2_HEAVY_HERE")
    (b.repo / "wip.py").write_text("x = 1\n")  # untracked
    r = b.run("-m", "0.5", "2", "true")
    assert r.returncode == 0, r.stderr
    ref = next(a for a in b.stub_args() if a.startswith("ARG:") and len(a) == 44)[4:]  # the 40-hex snapshot sha, not HEAD
    out = lambda *a: subprocess.run(["git", *a], cwd=b.repo, env=b.env, capture_output=True, text=True).stdout  # noqa: E731
    assert ref != out("rev-parse", "HEAD").strip()
    assert out("show", f"{ref}:wip.py") == "x = 1\n"
    assert out("for-each-ref", "refs/sp2") == ""  # deleted with the run
